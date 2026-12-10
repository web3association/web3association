#!/usr/bin/perl
# Check Mintlify .mdx pages against the shared resource style rules
# (the same rules as the gitbook-style and gitbook-spacing skills).
#
#   perl mintlify_check.pl [--warn] <file.mdx|dir> ...
#
# Errors make the exit status 1. --warn also prints advisory warnings.
# With a directory, every .mdx file under it is checked (images, node_modules
# and dot-folders are skipped).
use strict;
use warnings;
use utf8;
use File::Find;
binmode STDOUT, ':encoding(UTF-8)';

my $show_warn = 0;
my @targets;
for (@ARGV) { if ($_ eq '--warn') { $show_warn = 1 } else { push @targets, $_ } }
@targets = ('.') unless @targets;

my @files;
for my $t (@targets) {
  if (-d $t) {
    find({ no_chdir => 1, wanted => sub {
      if (-d $_ && m{/(?:\.[^/]+|node_modules|images)$}) { $File::Find::prune = 1; return }
      push @files, $_ if /\.mdx$/;
    } }, $t);
  } else { push @files, $t }
}

my %no_desc = map { $_ => 1 } ('Overview', 'Foreword and disclaimers',
  'Connections to related resources', 'Glossary', 'Sources and further reading');
my $bad_hosts = qr{(?:^|[/.])(?:treasuries\.io|contributors\.org|web3economy\.io)(?:[/:)\s]|$)|app\.gitbook\.com/};
my $ok_hosts = qr{^https?://(?:[a-z0-9-]+\.)*(?:economy2\.org|politics2\.org|web3treasuries\.org)(?:[/:?#]|$)|^https?://docs\.(?:nationalism\.io|contributionism\.io)(?:[/:?#]|$)};
my $family = qr{economy2|politics2|web3treasuries|treasuries\.io|nationalism\.io|contributionism\.io|contributors\.org|web3economy|gitbook};

my ($errors, $warnings) = (0, 0);
for my $f (sort @files) {
  open my $fh, '<:encoding(UTF-8)', $f or do { print "$f: cannot read\n"; $errors++; next };
  local $/; my $text = <$fh>; close $fh;
  my @out;
  my $err  = sub { push @out, "  ERROR line $_[0]: $_[1]"; $errors++ };
  my $warn = sub { return unless $show_warn; push @out, "  warn  line $_[0]: $_[1]"; $warnings++ };

  my ($title, $desc, $body_start) = ('', undef, 0);
  if ($text =~ /\A---\n(.*?)\n---\n/s) {
    my $fm = $1; $body_start = ($fm =~ tr/\n//) + 3;
    ($title) = $fm =~ /^title:\s*"?(.*?)"?\s*$/m; $title //= '';
    ($desc) = $fm =~ /^description:\s*"?(.*?)"?\s*$/m;
    $err->(1, 'frontmatter has no title') unless length $title;
  } else { $err->(1, 'no frontmatter (title and description belong in it)') }

  my $is_link = $text =~ /\A---\n.*?^url:\s*\S.*?\n---\n/ms;
  if ($is_link) {
    # navigation link stub: no body, no description needed
  } elsif ($no_desc{$title}) {
    $err->(2, "\"$title\" is a structural page and takes no description") if defined $desc && length $desc;
  } elsif (length $title) {
    if (!defined $desc || !length $desc) { $err->(2, 'missing description') }
    elsif ($desc !~ /\.$/) { $err->(2, 'description must end with a full stop') }
  }

  my @l = split /\n/, $text, -1;
  pop @l if @l && $l[-1] eq '';
  my ($in_code, $is_connections) = (0, $title eq 'Connections to related resources');
  $err->(scalar @l, 'page ends with an empty line') if @l && $l[-1] =~ /^\s*$/;
  $err->($body_start + 2, "body starts with more than one empty line")
    if $body_start && defined $l[$body_start + 1] && $l[$body_start + 1] =~ /^$/;
  for my $i ($body_start .. $#l) {
    my $s = $l[$i]; my $n = $i + 1;
    if ($s =~ /^\s*(```|~~~)/) { $in_code = !$in_code; next }
    next if $in_code;
    $err->($n, 'blank line holds spaces or tabs') if $s =~ /^[ \t]+$/;
    $err->($n, 'spacer entity or character (&nbsp; &#x20; zero-width) instead of a truly empty line')
      if $s =~ /&nbsp;|&#x20;|&#160;|\x{200B}|\x{200C}|\x{FEFF}|\x{00A0}/
      || $s =~ /^\s*\x{200D}+\s*$/;
    $err->($n, '<br> used as a spacer') if $s =~ /^\s*<br\s*\/?>\s*$/i;
    $err->($n, 'H1 in the body; the page title belongs in frontmatter') if $s =~ /^# /;
    $err->($n, 'bold H2 heading') if $s =~ /^##\s+\*\*/;
    my $is_label = $s =~ /^\*\*[^*].*\*\*:?\s*$/ && $s !~ /^\*\*[^*]*\*\*[^*\s]/;
    if (($s =~ /^## / || $is_label) && $i > $body_start) {
      my $prev = $l[$i - 1];
      $err->($n, ($is_label ? 'bold label' : 'H2') . ' needs an empty line before it')
        if defined $prev && $prev !~ /^$/;
    }
    (my $prose = $s) =~ s/`[^`]*`//g;
    $prose =~ s/\]\([^)]*\)/]()/g;
    $prose =~ s/<[^>]*>//g;
    $err->($n, 'curly quote or apostrophe; use straight \' and "') if $prose =~ /[\x{2018}\x{2019}\x{201C}\x{201D}]/;
    $warn->($n, 'spaced hyphen used as a dash; use a comma, colon or unspaced em-dash') if $prose =~ /\S - \S/;
    $warn->($n, 'spaced em-dash; use an unspaced em-dash') if $prose =~ / \x{2014} |\S \x{2014}\S|\S\x{2014} \S/;
    $warn->($n, '"this resource" / "the resource": write about the subject directly') if $prose =~ /\b(?:this|the) resource\b/i;
    $err->($n, 'Politics2/Economy2 named outside "Connections to related resources"')
      if !$is_connections && $prose =~ /\b(?:Politics2|Economy2)\b/;
    while ($s =~ /\]\((https?:\/\/[^)\s]+)\)|href="(https?:\/\/[^"]+)"/g) {
      my $u = $1 // $2;
      if ($u =~ $bad_hosts) { $err->($n, "link to a retired or unpublished host: $u") }
      elsif ($u =~ $family && $u !~ $ok_hosts) { $err->($n, "link outside the approved resource domains: $u") }
    }
    $err->($n, 'GitBook syntax left in an MDX page') if $s =~ /\{%|\.gitbook\/assets/;
    $err->($n, 'relative .md link; use a root-relative route such as /group/page')
      if $s =~ /\]\((?!https?:)[^)]*\.mdx?(?:#[^)]*)?\)/;
  }
  if (@out) { print "$f\n", join("\n", @out), "\n" }
}
printf "%d file(s) checked: %d error(s)%s\n", scalar @files, $errors, $show_warn ? ", $warnings warning(s)" : '';
exit($errors ? 1 : 0);

#!/usr/bin/env python3
"""Deterministically sync GitBook Markdown in ./web-3-association/ to Mintlify MDX at repo root.

Usage:
  python3 scripts/sync_to_mintlify.py          # write synced MDX, images, and docs.json
  python3 scripts/sync_to_mintlify.py --check  # exit 1 if any Mintlify file is out of sync
"""

from __future__ import annotations

import argparse
import difflib
import json
import posixpath
import re
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
GITBOOK_DIR = REPO_ROOT / "web-3-association"
ASSETS_SRC = GITBOOK_DIR / ".gitbook" / "assets"
IMAGES_DST = REPO_ROOT / "images"
DOCS_JSON = REPO_ROOT / "docs.json"

IMG_STYLE = (
    'style={{ display: "block", maxWidth: "100%", height: "auto", '
    'marginInlineStart: "auto", marginInlineEnd: "auto" }}'
)

HINT_MAP = {
    "info": "Info",
    "warning": "Warning",
    "danger": "Warning",
    "success": "Tip",
    "tip": "Tip",
}

# Rewrite legacy GitBook/retired domains to approved live hosts in MDX output
BODY_URL_REWRITES = (
    ("https://docs.treasuries.io", "https://docs.web3treasuries.org"),
)

# Convert GitBook Markdown emoji shortcodes to Unicode emoji for Mintlify MDX
EMOJI_SHORTCODES = {
    ":family:": "👨‍👩‍👧‍👦",
    ":bird:": "🐦",
    ":briefcase:": "💼",
    r":man\_technologist:": "👨‍💻",
    ":man_technologist:": "👨‍💻",
    ":computer:": "💻",
    ":e-mail:": "📧",
    r":heavy\_multiplication\_x:": "✖️",
    ":heavy_multiplication_x:": "✖️",
    r":video\_camera:": "📹",
    ":video_camera:": "📹",
}

# Preserve live-site URL overrides on external link stubs
EXTERNAL_URL_OVERRIDES = {
    "https://web3economy.io/": "https://economy2.org/",
    "https://web3economy.io": "https://economy2.org/",
    "https://treasuries.io": "https://web3treasuries.org/",
    "https://treasuries.io/": "https://web3treasuries.org/",
}


def strip_leading_emoji(text: str) -> str:
    """Strip leading Unicode emoji, variation selectors, ZWJ, or :shortcode: prefixes."""
    s = text.strip()
    # Strip :shortcode: prefixes like :family:
    s = re.sub(r"^(?::[a-z0-9_+-]+:\s*)+", "", s)
    # Strip leading emoji/symbol characters (non-ASCII symbols + variation selectors + ZWJ)
    while s:
        cp = ord(s[0])
        if (
            cp > 0x2000
            and not (0x2010 <= cp <= 0x2027)  # keep dashes/quotes
            and not s[0].isalnum()
        ) or cp in (0xFE0F, 0xFE0E, 0x200D):
            s = s[1:].lstrip()
        else:
            break
    return s.strip()


def slugify(text: str) -> str:
    s = strip_leading_emoji(text).lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s


def md_rel_to_mdx_rel(md_rel: str) -> str:
    """Map a path relative to web-3-association/ to its Mintlify .mdx path at repo root."""
    norm = posixpath.normpath(md_rel)
    if norm == "README.md":
        return "about/readme.mdx"
    if norm.endswith("/README.md"):
        return norm[: -len("/README.md")] + ".mdx"
    if norm.endswith(".md"):
        return norm[:-3] + ".mdx"
    raise ValueError(f"Unexpected markdown path: {md_rel}")


def mdx_rel_to_route(mdx_rel: str) -> str:
    return "/" + mdx_rel[:-4]


def parse_gitbook_frontmatter(raw: str) -> tuple[dict[str, str], str]:
    """Parse minimal GitBook YAML frontmatter (single-line or folded >- values)."""
    if not raw.startswith("---\n"):
        return {}, raw
    end = raw.find("\n---\n", 4)
    if end == -1:
        return {}, raw
    fm_block = raw[4:end]
    body = raw[end + 5 :]

    meta: dict[str, str] = {}
    lines = fm_block.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        m = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if not m:
            i += 1
            continue
        key, val = m.group(1), m.group(2).strip()
        if val in (">-", ">", "|-", "|"):
            parts: list[str] = []
            i += 1
            while i < len(lines) and (lines[i].startswith("  ") or lines[i] == ""):
                parts.append(lines[i].strip())
                i += 1
            joined = " ".join(p for p in parts if p)
            meta[key] = joined
            continue
        if (val.startswith('"') and val.endswith('"')) or (
            val.startswith("'") and val.endswith("'")
        ):
            val = val[1:-1]
        meta[key] = val
        i += 1
    return meta, body


def normalize_shortcodes(text: str) -> str:
    for code, emoji in EMOJI_SHORTCODES.items():
        text = text.replace(code, emoji)
    return text


def extract_title_and_body(
    md_text: str, summary_title: str | None, fallback_title: str
) -> tuple[str, str, str]:
    """Return (title, description, body_without_h1)."""
    meta, body = parse_gitbook_frontmatter(md_text)
    description = meta.get("description", "").strip()

    body = body.lstrip("\n")
    h1_title = None
    m = re.match(r"^#\s+(.+?)\n+", body)
    if m:
        h1_title = normalize_shortcodes(m.group(1).strip())
        body = body[m.end() :]
    title = normalize_shortcodes((summary_title or h1_title or fallback_title).strip())
    return title, description, body


def resolve_internal_href(current_md_rel: str, target: str) -> str | None:
    """Resolve a relative markdown link target to a Mintlify root-relative route."""
    if not target or target.startswith(("#", "http://", "https://", "mailto:", "/")):
        return None
    target_path, sep, anchor = target.partition("#")
    target_path = target_path.strip()
    if not target_path:
        return None

    base_dir = posixpath.dirname(current_md_rel)
    joined = posixpath.normpath(posixpath.join(base_dir, target_path))

    # Candidate resolution against files in web-3-association/
    candidates = [
        joined,
        joined.rstrip("/") + "/README.md",
        joined.rstrip("/") + ".md",
    ]
    for cand in candidates:
        cand_norm = posixpath.normpath(cand)
        if cand_norm.endswith(".md") and (GITBOOK_DIR / cand_norm).is_file():
            route = mdx_rel_to_route(md_rel_to_mdx_rel(cand_norm))
            return f"{route}#{anchor}" if sep else route
    return None


def convert_markdown_to_mdx(
    md_rel: str,
    md_text: str,
    title_by_route: dict[str, str],
    summary_title: str | None,
    fallback_title: str,
) -> str:
    title, description, body = extract_title_and_body(
        md_text, summary_title, fallback_title
    )

    # 1. Convert GitBook {% hint style="..." %} ... {% endhint %}
    def repl_hint(match: re.Match[str]) -> str:
        style = match.group(1).lower()
        comp = HINT_MAP.get(style, "Note")
        inner = match.group(2).strip("\n")
        return f"<{comp}>\n\n{inner}\n\n</{comp}>"

    body = re.sub(
        r'\{%\s*hint\s+style="([^"]+)"\s*%\}\n?(.*?)\n?\{%\s*endhint\s*%\}',
        repl_hint,
        body,
        flags=re.S,
    )

    # 2. Convert GitBook {% content-ref url="..." %} ... {% endcontent-ref %}
    def repl_content_ref(match: re.Match[str]) -> str:
        url = match.group(1).strip()
        route = resolve_internal_href(md_rel, url)
        if route:
            card_title = title_by_route.get(route.split("#")[0], url)
            return f'<Card title="{yaml_escape(card_title)}" href="{route}" />'
        return f'<Card title="{yaml_escape(url)}" href="{url}" />'

    body = re.sub(
        r'\{%\s*content-ref\s+url="([^"]+)"\s*%\}.*?\{%\s*endcontent-ref\s*%\}',
        repl_content_ref,
        body,
        flags=re.S,
    )

    # 3. Convert GitBook {% embed url="..." %}
    body = re.sub(
        r'\{%\s*embed\s+url="([^"]+)"\s*%\}',
        lambda m: f'[{m.group(1)}]({m.group(1)})',
        body,
    )

    # 4. Convert GitBook <figure><img src=".../.gitbook/assets/..." alt="..."><figcaption>...</figcaption></figure>
    def repl_figure(match: re.Match[str]) -> str:
        src = match.group(1).strip()
        alt = match.group(2).strip()
        caption = match.group(3).strip()
        asset_name = posixpath.basename(src)
        img_tag = f'<img src="/images/{asset_name}" alt="{alt}" {IMG_STYLE} />'
        if caption:
            return f"{img_tag}\n\n*{caption}*"
        return img_tag

    body = re.sub(
        r'<figure><img\s+src="([^"]*\.gitbook/assets/[^"]+)"\s+alt="([^"]*)"\s*/?><figcaption>(.*?)</figcaption></figure>',
        repl_figure,
        body,
        flags=re.S,
    )

    # 5. Normalize <br> to <br /> and GitBook emoji shortcodes to Unicode for MDX
    body = re.sub(r"<br\s*>", "<br />", body, flags=re.I)
    body = normalize_shortcodes(body)

    # 6. Rewrite relative internal markdown links to root-relative Mintlify routes
    def repl_md_link(match: re.Match[str]) -> str:
        prefix, label, target = match.group(1), match.group(2), match.group(3)
        if prefix == "!":
            return match.group(0)
        clean_target = target.strip()
        if clean_target.startswith("<") and clean_target.endswith(">"):
            clean_target = clean_target[1:-1]
        for old_prefix, new_prefix in BODY_URL_REWRITES:
            if clean_target.startswith(old_prefix):
                return f"[{label}]({new_prefix}{clean_target[len(old_prefix):]})"
        route = resolve_internal_href(md_rel, clean_target)
        if route:
            return f"[{label}]({route})"
        return match.group(0)

    body = re.sub(r"(!?)\[([^\]]+)\]\(([^)]+)\)", repl_md_link, body)

    # 7. Build YAML frontmatter
    fm_lines = ["---", f'title: "{yaml_escape(title)}"']
    if description:
        fm_lines.append(f'description: "{yaml_escape(description)}"')
    fm_lines.append("---")

    result = "\n".join(fm_lines) + "\n\n" + body.lstrip("\n")
    if not result.endswith("\n"):
        result += "\n"
    return result


def yaml_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def parse_summary(summary_text: str) -> tuple[list[dict], list[tuple[str, str, str]]]:
    """Parse SUMMARY.md into Mintlify navigation.groups and external link stubs.

    Returns:
      groups: list of Mintlify navigation group dicts
      external_stubs: list of (mdx_rel_path, title, url)
    """
    groups: list[dict] = []
    external_stubs: list[tuple[str, str, str]] = []

    current_group_name: str | None = None
    current_items: list[tuple[int, str, str]] = []

    def flush_group() -> None:
        nonlocal current_group_name, current_items
        if current_group_name is None:
            return
        group_slug = slugify(current_group_name)
        pages = build_nav_tree(current_items, group_slug, external_stubs)
        groups.append({"group": current_group_name, "pages": pages})
        current_group_name = None
        current_items = []

    for line in summary_text.splitlines():
        h2 = re.match(r"^##\s+(.+?)\s*$", line)
        if h2:
            flush_group()
            current_group_name = h2.group(1).strip()
            continue
        item = re.match(r"^(\s*)\*\s+\[([^\]]+)\]\(([^)]+)\)\s*$", line)
        if item and current_group_name is not None:
            indent = len(item.group(1))
            label = normalize_shortcodes(item.group(2).strip())
            target = item.group(3).strip()
            if target.startswith("<") and target.endswith(">"):
                target = target[1:-1]
            current_items.append((indent, label, target))

    flush_group()
    return groups, external_stubs


def build_nav_tree(
    items: list[tuple[int, str, str]],
    group_slug: str,
    external_stubs: list[tuple[str, str, str]],
) -> list:
    """Convert flat (indent, label, target) list into Mintlify nested navigation."""

    def resolve_nav_id(label: str, target: str) -> str:
        if target.startswith(("http://", "https://")):
            stub_rel = f"{group_slug}/{slugify(label)}.mdx"
            url = EXTERNAL_URL_OVERRIDES.get(target, target)
            external_stubs.append((stub_rel, label, url))
            return stub_rel[:-4]
        return md_rel_to_mdx_rel(target)[:-4]

    def parse_level(idx: int, min_indent: int) -> tuple[list, int]:
        nodes: list = []
        while idx < len(items):
            indent, label, target = items[idx]
            if indent < min_indent:
                break
            nav_id = resolve_nav_id(label, target)
            if idx + 1 < len(items) and items[idx + 1][0] > indent:
                children, idx = parse_level(idx + 1, items[idx + 1][0])
                nodes.append({"group": label, "root": nav_id, "pages": children})
            else:
                nodes.append(nav_id)
                idx += 1
        return nodes, idx

    if not items:
        return []
    tree, _ = parse_level(0, items[0][0])
    return tree


def build_desired_outputs() -> tuple[dict[str, str], dict[str, bytes]]:
    """Compute all desired text files and binary asset files for Mintlify."""
    summary_path = GITBOOK_DIR / "SUMMARY.md"
    summary_text = summary_path.read_text(encoding="utf-8")

    # Collect titles from SUMMARY.md as fallback and from H1 in each .md file
    title_by_route: dict[str, str] = {}
    fallback_by_md: dict[str, str] = {}
    for line in summary_text.splitlines():
        m = re.match(r"^\s*\*\s+\[([^\]]+)\]\(([^)]+)\)\s*$", line)
        if not m:
            continue
        label = normalize_shortcodes(m.group(1).strip())
        target = m.group(2).strip()
        if target.startswith("<") and target.endswith(">"):
            target = target[1:-1]
        if target.startswith(("http://", "https://")):
            continue
        norm = posixpath.normpath(target)
        fallback_by_md[norm] = label

    md_files = sorted(
        p.relative_to(GITBOOK_DIR).as_posix()
        for p in GITBOOK_DIR.rglob("*.md")
        if p.name != "SUMMARY.md"
    )

    for md_rel in md_files:
        raw = (GITBOOK_DIR / md_rel).read_text(encoding="utf-8")
        title, _, _ = extract_title_and_body(
            raw, fallback_by_md.get(md_rel), md_rel
        )
        route = mdx_rel_to_route(md_rel_to_mdx_rel(md_rel))
        title_by_route[route] = title

    text_outputs: dict[str, str] = {}
    for md_rel in md_files:
        raw = (GITBOOK_DIR / md_rel).read_text(encoding="utf-8")
        mdx_rel = md_rel_to_mdx_rel(md_rel)
        text_outputs[mdx_rel] = convert_markdown_to_mdx(
            md_rel, raw, title_by_route, fallback_by_md.get(md_rel), md_rel
        )

    groups, external_stubs = parse_summary(summary_text)
    for stub_rel, label, url in external_stubs:
        text_outputs[stub_rel] = f'---\ntitle: "{yaml_escape(label)}"\nurl: {url}\n---\n'

    # Update docs.json navigation while preserving theme, colors, redirects, etc.
    docs_cfg = json.loads(DOCS_JSON.read_text(encoding="utf-8"))
    docs_cfg["navigation"] = {"groups": groups}
    text_outputs["docs.json"] = json.dumps(docs_cfg, indent=2, ensure_ascii=False) + "\n"

    # Binary image assets
    binary_outputs: dict[str, bytes] = {}
    if ASSETS_SRC.is_dir():
        for asset in sorted(ASSETS_SRC.iterdir()):
            if asset.is_file():
                binary_outputs[f"images/{asset.name}"] = asset.read_bytes()

    return text_outputs, binary_outputs


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify Mintlify files match web-3-association without writing.",
    )
    args = parser.parse_args()

    text_outputs, binary_outputs = build_desired_outputs()
    diffs: list[str] = []

    for rel, desired in sorted(text_outputs.items()):
        target = REPO_ROOT / rel
        current = target.read_text(encoding="utf-8") if target.exists() else None
        if current != desired:
            if args.check:
                diff = "".join(
                    difflib.unified_diff(
                        (current or "").splitlines(keepends=True),
                        desired.splitlines(keepends=True),
                        fromfile=f"a/{rel}",
                        tofile=f"b/{rel}",
                        n=2,
                    )
                )
                diffs.append(diff or f"Changed: {rel}\n")
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(desired, encoding="utf-8")
                print(f"updated {rel}")

    for rel, desired_bytes in sorted(binary_outputs.items()):
        target = REPO_ROOT / rel
        current_bytes = target.read_bytes() if target.exists() else None
        if current_bytes != desired_bytes:
            if args.check:
                diffs.append(f"Binary differs or missing: {rel}\n")
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(desired_bytes)
                print(f"updated {rel}")

    # Remove stale generated .mdx files under managed content roots if deleted from web-3-association
    managed_roots = ("about", "services", "educational-resources")
    for root_name in managed_roots:
        root_dir = REPO_ROOT / root_name
        if not root_dir.is_dir():
            continue
        for existing in sorted(root_dir.rglob("*.mdx")):
            rel = existing.relative_to(REPO_ROOT).as_posix()
            if rel not in text_outputs:
                if args.check:
                    diffs.append(f"Stale file should be removed: {rel}\n")
                else:
                    existing.unlink()
                    print(f"removed {rel}")

    if args.check:
        if diffs:
            print("Mintlify files are out of sync with web-3-association/:\n")
            for d in diffs:
                print(d)
            print("Run `python3 scripts/sync_to_mintlify.py` to update them.")
            return 1
        print(
            f"OK: {len(text_outputs)} text file(s) and {len(binary_outputs)} image(s) "
            "are in sync with web-3-association/."
        )
        return 0

    print(
        f"Sync complete: {len(text_outputs)} text file(s) and {len(binary_outputs)} image(s)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

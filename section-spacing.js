(() => {
  function isStandaloneBoldParagraph(paragraph) {
    if (!paragraph.querySelector('strong')) return false;

    let hasBoldText = false;
    const nonBoldTexts = [];
    const walker = document.createTreeWalker(paragraph, NodeFilter.SHOW_TEXT);

    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const parent = node.parentElement;
      if (parent && parent.closest('svg')) continue;
      const text = node.textContent.trim();
      if (!text) continue;
      if (parent && parent.closest('strong')) {
        hasBoldText = true;
      } else {
        nonBoldTexts.push(text);
      }
    }

    if (!hasBoldText) return false;
    if (nonBoldTexts.length === 0) return true;
    return nonBoldTexts.length === 1 && nonBoldTexts[0] === ':' &&
      paragraph.textContent.trim().endsWith(':');
  }

  function markStandaloneBoldHeadings() {
    const paragraphs = document.querySelectorAll(
      '#content.mdx-content > :is(p, [data-as="p"])'
    );

    for (const paragraph of paragraphs) {
      paragraph.classList.toggle(
        'standalone-bold-heading',
        isStandaloneBoldParagraph(paragraph)
      );
    }
  }

  markStandaloneBoldHeadings();
  window.addEventListener('mintlify:navigate', () => {
    requestAnimationFrame(markStandaloneBoldHeadings);
  }, true);
})();

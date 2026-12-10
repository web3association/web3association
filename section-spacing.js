(() => {
  function markStandaloneBoldHeadings() {
    const paragraphs = document.querySelectorAll(
      '#content.mdx-content > :is(p, [data-as="p"]):has(> strong:only-child)'
    );

    for (const paragraph of paragraphs) {
      const bold = paragraph.firstElementChild;
      const standalone = Boolean(bold.textContent.trim()) &&
        Array.from(paragraph.childNodes).every(node =>
          node === bold || (node.nodeType === Node.TEXT_NODE && !node.textContent.trim())
        );
      paragraph.classList.toggle('standalone-bold-heading', standalone);
    }
  }

  markStandaloneBoldHeadings();
  window.addEventListener('mintlify:navigate', () => {
    requestAnimationFrame(markStandaloneBoldHeadings);
  }, true);
})();

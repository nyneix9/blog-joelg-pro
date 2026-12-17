(function () {
  // 1. Theme toggle synced with joelg.pro via localStorage("joelg-theme")
  const root = document.documentElement;
  const saved = localStorage.getItem('joelg-theme');
  if (saved === 'light' || saved === 'dark') {
    root.setAttribute('data-theme', saved);
  }
  const toggleBtn = document.getElementById('theme-toggle');
  if (toggleBtn) {
    toggleBtn.addEventListener('click', () => {
      const next = root.getAttribute('data-theme') === 'light' ? 'dark' : 'light';
      root.setAttribute('data-theme', next);
      localStorage.setItem('joelg-theme', next);
    });
  }

  // 2. Copy button for every code block
  document.querySelectorAll('.copy-btn').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const code = btn.closest('.code-block')?.querySelector('pre code')?.textContent || '';
      try {
        await navigator.clipboard.writeText(code);
        const orig = btn.textContent;
        btn.textContent = 'Copied!';
        setTimeout(() => (btn.textContent = orig), 1500);
      } catch {
        btn.textContent = 'Copy failed';
      }
    });
  });

  // 3. Tag + Search filtering on the index page
  const cards = Array.from(document.querySelectorAll('.post-card'));
  const filterBtns = Array.from(document.querySelectorAll('.filter-btn'));
  const searchInput = document.getElementById('search-input');
  const emptyState = document.getElementById('empty-state');

  if (cards.length && (filterBtns.length || searchInput)) {
    let activeTag = 'all';

    const applyFilters = () => {
      const q = (searchInput?.value || '').trim().toLowerCase();
      let visible = 0;
      cards.forEach((card) => {
        const tags = (card.dataset.tags || '').toLowerCase().split(',');
        const hay = (card.dataset.search || '').toLowerCase();
        const tagMatch = activeTag === 'all' || tags.includes(activeTag);
        const textMatch = !q || hay.includes(q);
        const show = tagMatch && textMatch;
        card.style.display = show ? '' : 'none';
        if (show) visible += 1;
      });
      if (emptyState) emptyState.style.display = visible === 0 ? '' : 'none';
    };

    filterBtns.forEach((btn) => {
      btn.addEventListener('click', () => {
        filterBtns.forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        activeTag = btn.dataset.tag || 'all';
        applyFilters();
      });
    });

    if (searchInput) {
      searchInput.addEventListener('input', applyFilters);
    }
  }
})();

(() => {
  const focusTarget = () => {
    if (!/^#review-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(location.hash)) return;
    const target = document.getElementById(location.hash.slice(1));
    if (target && target.classList.contains('review')) {
      target.focus({preventScroll: true});
      target.scrollIntoView({block: 'start', behavior: 'instant'});
    } else {
      const notice = document.getElementById('review-unavailable');
      if (notice) {
        notice.hidden = false;
        notice.focus();
      }
    }
  };
  focusTarget();
  window.addEventListener('hashchange', focusTarget);

  document.querySelectorAll('[data-review-filter] input[type="radio"]').forEach((input) => {
    input.addEventListener('change', () => input.form.requestSubmit());
  });
})();

// Only a display preference persists. No cart, message, location or mutation queue.
(() => {
  const root = document.documentElement;
  const toggle = document.querySelector('[data-lite]');
  const limited = navigator.connection?.saveData || /^(slow-)?2g$/.test(navigator.connection?.effectiveType);
  function mode(on) {
    root.classList.toggle('md-lite', on);
    toggle?.setAttribute('aria-pressed', String(on));
    if (toggle) toggle.textContent = on ? 'Data saver on' : 'Save data';
    if (on) document.dispatchEvent(new Event('md-lite'));
  }
  mode(Boolean(limited || document.cookie.split('; ').includes('md_lite=1')));
  if (toggle) {
    toggle.hidden = false;
    toggle.addEventListener('click', () => {
      const on = !root.classList.contains('md-lite');
      document.cookie = 'md_lite=1; Path=/; SameSite=Lax; Max-Age=' + (on ? 2592000 : 0)
        + (location.protocol === 'https:' ? '; Secure' : '');
      mode(on);
    });
  }

  const parked = document.querySelector('[data-parked]');
  if (parked) {
    const fields = parked.form.querySelector('.md-handoff');
    const sync = () => { fields.disabled = !parked.checked; };
    const reset = () => { parked.checked = false; sync(); };
    parked.addEventListener('change', sync);
    window.addEventListener('pageshow', reset);
    document.addEventListener('visibilitychange', () => { if (document.hidden) reset(); });
    reset();
  }

  // Keep the native form and its CSRF, action and revision fields intact.
  const message = document.querySelector('[data-review-message]');
  if (message) {
    const form = message.form;
    const submit = form.querySelector('button[type=submit]');
    const review = document.createElement('p');
    review.className = 'md-hint';
    review.setAttribute('role', 'status');
    form.insertBefore(review, submit);
    let reviewed;
    const reset = () => {
      reviewed = null;
      submit.textContent = 'Review reply';
      review.textContent = '';
    };
    reset();
    form.addEventListener('input', reset);
    form.addEventListener('submit', event => {
      const action = form.elements.action;
      const current = [action.value, message.value];
      if (reviewed && reviewed.every((value, i) => value === current[i])) return;
      event.preventDefault();
      reviewed = current;
      review.textContent = 'Draft only. Check your message before submitting.';
      submit.textContent = action.selectedOptions[0].textContent;
      submit.focus();
    });
  }
})();

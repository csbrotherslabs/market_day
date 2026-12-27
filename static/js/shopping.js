/* Progressive enhancement: the server owns every quantity, price and total. */
(() => {
  const root = document.getElementById('cart-content');
  const feedback = document.getElementById('cart-feedback');
  let pending = false;
  const activate = () => root?.querySelectorAll('[data-step]').forEach(button => { button.hidden = false; });
  activate();
  root?.addEventListener('click', event => {
    const button = event.target.closest('[data-step]');
    if (!button || pending) return;
    if (!navigator.onLine) { feedback.textContent = "You are offline. Quantity unchanged."; feedback.focus(); return; }
    const form = button.closest('form');
    const input = form.elements.qty;
    try {
      if (button.dataset.step === '1') input.stepUp();
      else input.stepDown();
      form.requestSubmit();
    } catch (_) { input.focus(); }
  });
  root?.addEventListener('submit', async event => {
    const form = event.target.closest('[data-cart-form]');
    if (!form) return;
    event.preventDefault();
    if (pending) return;
    pending = true;
    const data = new FormData(form);
    const action = form.getAttribute('action');
    const focused = document.activeElement;
    const step = focused?.dataset?.step;
    const controls = Array.from(root.querySelectorAll('button,input'));
    const states = controls.map(control => control.disabled);
    controls.forEach(control => { control.disabled = true; });
    root.setAttribute('aria-busy', 'true');
    feedback.textContent = 'Updating cart…';
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 15000);
    try {
      const response = await fetch(form.action, {signal: controller.signal, method: 'POST', body: data,
        credentials: 'same-origin', headers: {'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json'}});
      if (response.redirected || !response.headers.get('content-type')?.includes('application/json')) throw Error();
      const result = await response.json();
      if (typeof result.html !== 'string' || (!response.ok && ![400, 409].includes(response.status))) throw Error();
      root.innerHTML = result.html;
      activate();
      const badge = document.getElementById('navbarCartCount');
      if (badge) { badge.textContent = result.cart_count; badge.classList.toggle('hidden', !result.cart_count); }
      feedback.textContent = result.ok ? 'Cart updated.' : result.error;
      const next = Array.from(root.querySelectorAll('form[data-cart-form]')).find(candidate => candidate.getAttribute('action') === action);
      const nextFocus = step && next ? Array.from(next.querySelectorAll('[data-step]')).find(button => button.dataset.step === step && !button.disabled) : next?.querySelector('button[type=submit]');
      (nextFocus || feedback).focus({preventScroll:true});
    } catch (_) {
      feedback.textContent = 'Unable to confirm the update. Reload the cart to check its current state before trying again.';
      feedback.focus({preventScroll:true});
    } finally {
      clearTimeout(timeout);
      controls.forEach((control, index) => { control.disabled = states[index]; });
      root.removeAttribute('aria-busy');
      pending = false;
    }
  });
  const area = document.querySelector('[data-use-area]');
  if (area) {
    area.hidden = false;
    area.addEventListener('click', () => {
      const input = document.getElementById('id_delivery_area');
      input.value = area.dataset.area;
      input.focus();
    });
  }
  const checkout = document.getElementById('checkout-form');
  checkout?.addEventListener('submit', event => {
    if (event.submitter?.name === 'action') return;
    const button = checkout.querySelector('[data-place-order]');
    if (button.disabled) { event.preventDefault(); return; }
    button.dataset.original = button.textContent.trim();
    button.disabled = true;
    button.textContent = 'Placing order…';
  });
  window.addEventListener('pageshow', () => {
    const button = checkout?.querySelector('[data-place-order]');
    if (button?.disabled && !button.hasAttribute('data-coverage-blocked')) { button.disabled = false; if (button.dataset.original) button.textContent = button.dataset.original; }
  });
})();

// Keep unsuccessful submissions in the current document only.
const quote = document.querySelector('[data-quote]');
if (quote && window.fetch && window.AbortSignal?.timeout) {
  quote.addEventListener('submit', async event => {
    event.preventDefault();
    const button = quote.querySelector('button');
    const alert = quote.querySelector('[role=alert]');
    if (button.disabled) return;
    button.disabled = true;
    alert.hidden = false;
    alert.textContent = 'Saving…';
    try {
      const response = await fetch(location.pathname, {
        method: 'POST', body: new FormData(quote), cache: 'no-store',
        mode: 'same-origin', signal: AbortSignal.timeout(15000),
        headers: {'X-Quote-Request': '1'}
      });
      if (response.status === 204) {
        location.replace(location.pathname + '?saved=' + quote.elements.task.value);
        return;
      }
      alert.textContent = response.status === 422
        ? 'Check the Ghana time, quantity and exact unit price. A previous submission cannot be replaced.'
        : 'Check your staff session and assignment before retrying.';
    } catch {
      alert.textContent = 'Save unconfirmed. Keep this page open and retry the same quote when connected.';
    }
    button.disabled = false;
  });
}

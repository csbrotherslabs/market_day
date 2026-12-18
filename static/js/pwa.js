(() => {
  const notice = document.createElement('div');
  notice.className = 'md-status';
  notice.setAttribute('role', 'status');
  notice.hidden = true;
  const main = document.getElementById('mainContent');
  if (main) main.prepend(notice);
  function update() {
    notice.hidden = navigator.onLine;
    notice.textContent = navigator.onLine ? '' : 'You are offline. Reconnect before submitting changes.';
  }
  window.addEventListener('online', update);
  window.addEventListener('offline', update);
  update();
  if ('serviceWorker' in navigator && window.isSecureContext) {
    window.addEventListener('load', () => {
      navigator.serviceWorker.register('/sw.js', {scope: '/'}).catch(() => {});
    });
  }
})();

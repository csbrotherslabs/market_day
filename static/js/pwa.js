(() => {
  const main = document.getElementById('mainContent') || document.getElementById('lumiMain');
  if (!main) return;
  const tools = document.createElement('div');
  tools.className = 'md-pwa-tools';
  tools.hidden = true;
  const notice = document.createElement('div');
  notice.className = 'md-status';
  notice.setAttribute('role', 'status');
  notice.hidden = true;
  const install = document.createElement('button');
  install.className = 'btn btn-secondary';
  install.type = 'button';
  install.textContent = 'Install Market Day';
  install.hidden = true;
  tools.append(notice, install);
  main.prepend(tools);
  let deferredPrompt;
  function sync() { tools.hidden = notice.hidden && install.hidden; }
  function announce(message) {
    notice.textContent = message;
    notice.hidden = !message;
    sync();
  }
  function update() {
    announce(navigator.onLine ? '' : 'You are offline. Reconnect before submitting changes.');
  }
  window.addEventListener('online', () => announce('Connection restored. Review your changes before submitting again.'));
  window.addEventListener('offline', update);
  // Never queue or silently replay purchases or operational actions.
  document.addEventListener('submit', event => {
    const form = event.target;
    const method = event.submitter?.getAttribute('formmethod') || form.getAttribute('method') || 'get';
    if (!navigator.onLine && method.toLowerCase() !== 'get') {
      event.preventDefault();
      event.stopImmediatePropagation();
      announce('You are offline. Nothing was submitted. Reconnect and review before trying again.');
    }
  }, true);
  window.addEventListener('beforeinstallprompt', event => {
    event.preventDefault();
    deferredPrompt = event;
    install.hidden = false;
    sync();
  });
  install.addEventListener('click', async () => {
    const prompt = deferredPrompt;
    deferredPrompt = undefined;
    install.hidden = true;
    sync();
    if (!prompt) return;
    try {
      await prompt.prompt();
      await prompt.userChoice;
    } catch (_) {
      announce('Installation is unavailable right now. You can continue in your browser.');
    }
  });
  window.addEventListener('appinstalled', () => {
    deferredPrompt = undefined;
    install.hidden = true;
    announce('Market Day is installed.');
  });
  update();
  if ('serviceWorker' in navigator && window.isSecureContext) {
    window.addEventListener('load', () => {
      navigator.serviceWorker.register('/sw.js', {scope: '/'}).catch(() => {});
    });
  }
})();

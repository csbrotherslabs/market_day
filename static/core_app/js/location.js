(() => {
  const location = document.getElementById('locationDisplay');
  const modal = document.getElementById('locationModal');
  if (!location || !modal) return;
  const label = document.getElementById('locationLabel');
  const help = document.getElementById('locationHelpText');
  const opener = document.getElementById('openLocationModal');
  const closer = document.getElementById('closeLocationModal');
  const form = document.getElementById('manualLocationForm');
  const csrf = form?.querySelector('[name=csrfmiddlewaretoken]')?.value;
  let busy = false;
  let previousFocus;
  const explain = message => { if (help) help.textContent = message; };
  function setLabel(city) {
    if (label) label.textContent = city || 'Set location';
    location.dataset.currentCity = city || '';
  }
  function showModal() {
    previousFocus = document.activeElement;
    modal.classList.remove('hidden');
    if (!navigator.onLine) explain('You are offline. Reconnect before saving your location.');
    closer?.focus();
  }
  function hideModal() {
    modal.classList.add('hidden');
    // The mobile sidebar may have closed when opening the location dialog.
    const target = previousFocus?.closest('[inert]') ? document.getElementById('collapseBtn') : previousFocus;
    (target || opener)?.focus();
  }
  async function postForm(url, data) {
    if (!navigator.onLine) throw new Error('offline');
    const response = await fetch(url, {method:'POST', headers:{'X-CSRFToken':csrf,'Content-Type':'application/x-www-form-urlencoded'}, body:new URLSearchParams(data)});
    if (!response.ok) throw new Error('request failed');
    return response.json();
  }
  // Only public marketplace browsing may prompt automatically. Private workspaces
  // require an explicit click, avoiding GPS prompts while confirming a destination.
  function refreshMarketplace() {
    if (location.dataset.refreshMarketplace === 'true') window.location.reload();
  }
  function detect(explicit) {
    if (!navigator.geolocation || !navigator.onLine || busy || !window.isSecureContext) {
      if (explicit) explain('Device location unavailable. Enter your city manually.');
      return;
    }
    busy = true;
    navigator.geolocation.getCurrentPosition(async position => {
      try {
        if (!explicit && (location.dataset.currentCity || !modal.classList.contains('hidden'))) return;
        const data = await postForm('/location/update/', {latitude:position.coords.latitude,longitude:position.coords.longitude});
        setLabel(data.city);
        explain('Shopping area updated.');
        if (explicit) hideModal();
        refreshMarketplace();
      } catch (_) { explain('No local market reference found. Enter your city manually.'); }
      finally {busy = false;}
    }, () => {busy = false;explain('Location permission unavailable. Enter your city manually.');},
       {enableHighAccuracy:false,timeout:10000,maximumAge:60000});
  }
  if (location.dataset.refreshMarketplace === 'true' && !location.dataset.currentCity) detect(false);
  document.getElementById('useShoppingGPS')?.addEventListener('click', () => detect(true));
  window.addEventListener('offline', () => explain('You are offline. Reconnect before saving your location.'));
  opener?.addEventListener('click', showModal);
  closer?.addEventListener('click', hideModal);
  modal.addEventListener('keydown', event => {
    if (event.key === 'Escape') { event.preventDefault(); hideModal(); }
    if (event.key !== 'Tab') return;
    const items = [...modal.querySelectorAll('button:not([disabled]), input:not([disabled])')];
    if (!items.length) return;
    const first = items[0], last = items[items.length - 1];
    if ((event.shiftKey && document.activeElement === first) || (!event.shiftKey && document.activeElement === last)) {
      event.preventDefault(); (event.shiftKey ? last : first).focus();
    }
  });
  form?.addEventListener('submit', async event => {
    event.preventDefault();
    if (busy) return;
    busy = true;
    const submit = form.querySelector('[type=submit]');
    if (submit) submit.disabled = true;
    try {
      const data = await postForm('/location/manual-update/', Object.fromEntries(new FormData(form)));
      setLabel(data.city);
      explain('');
      hideModal();
      refreshMarketplace();
    } catch (_) {
      explain('Location was not saved. Reconnect and try again.');
    } finally {
      busy = false;
      if (submit) submit.disabled = false;
    }
  });
})();

(() => {
  "use strict";
  const root = document.getElementById("driver-tracking");
  if (!root) return;
  const start = document.getElementById("tracking-start"), stop = document.getElementById("tracking-stop"),
    consent = document.getElementById("tracking-consent"), opsConsent = document.getElementById("tracking-ops-consent"), status = document.getElementById("tracking-status");
  const csrf = root.querySelector("[name=csrfmiddlewaretoken]").value;
  let session = null, watch = null, sequence = 0, sentAt = 0, busy = false, generation = 0, timeout = null;
  const post = async (url, data, keepalive = false) => {
    const controller = new AbortController(), deadline = setTimeout(() => controller.abort(), 8000);
    try {
      const response = await fetch(url, {method: "POST", headers: {"Content-Type": "application/json", "X-CSRFToken": csrf},
        credentials: "same-origin", cache: "no-store", body: JSON.stringify(data), keepalive, redirect: "error", signal: controller.signal});
      if (!response.ok) throw new Error("Tracking unavailable");
      return await response.json();
    } finally { clearTimeout(deadline); }
  };
  function end(message) {
    generation += 1;
    if (watch !== null) navigator.geolocation.clearWatch(watch);
    if (timeout !== null) clearTimeout(timeout);
    watch = null; timeout = null;
    const previous = session; session = null;
    start.disabled = false; stop.disabled = true; consent.checked = false; opsConsent.checked = false;
    status.textContent = message;
    if (previous) post(root.dataset.stop, {session: previous}, true).catch(() => {});
  }
  start.addEventListener("click", async () => {
    if (!consent.checked || !navigator.geolocation || document.hidden) {
      status.textContent = "Consent and foreground location permission are required."; return;
    }
    const attempt = ++generation;
    start.disabled = true; status.textContent = "Requesting permission…";
    try {
      const data = await post(root.dataset.start, {consent: true, ops_consent: opsConsent.checked});
      if (attempt !== generation || document.hidden) {
        post(root.dataset.stop, {session: data.session}, true).catch(() => {}); return;
      }
      session = data.session; sequence = 0; sentAt = 0; stop.disabled = false;
      timeout = setTimeout(() => end("Sharing expired. Start again if needed."), data.expires_in * 1000);
      watch = navigator.geolocation.watchPosition(async position => {
        if (attempt !== generation || !session || busy || document.hidden || Date.now() - sentAt < 11000) return;
        const nonce = session;
        sentAt = Date.now(); busy = true;
        try {
          const result = await post(root.dataset.update, {session: nonce, seq: ++sequence,
            latitude: position.coords.latitude, longitude: position.coords.longitude,
            accuracy: position.coords.accuracy, observed_at: Math.round(position.timestamp)});
          if (attempt !== generation) return;
          status.textContent = result.state === "LOW_ACCURACY" ? "GPS accuracy too low. Improve reception." :
            result.state === "NEARBY" ? "Near destination. Verify the actual handoff." :
            "Sharing · approximately " + result.distance_m + " m straight-line to destination." + (result.compass ? " Compass direction " + result.compass + " (not road guidance)." : "");
        } catch (_) {
          if (attempt === generation) end("Sharing interrupted. Reconnect and start again; no fixes were queued.");
        } finally { busy = false; }
      }, () => end("Location unavailable or permission denied. Use manual navigation."),
      {enableHighAccuracy: true, maximumAge: 0, timeout: 25000});
    } catch (_) { if (attempt === generation) end("Sharing unavailable. Try again when connected."); }
  });
  stop.addEventListener("click", () => end("Sharing stopped."));
  document.addEventListener("visibilitychange", () => { if (document.hidden) end("Sharing paused. Start again when visible."); });
  window.addEventListener("pagehide", () => end("Sharing stopped."));
  window.addEventListener("offline", () => end("Offline. No location updates queued."));
})();

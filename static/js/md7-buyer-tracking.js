(() => {
  "use strict";
  const root = document.getElementById("buyer-live-tracking");
  if (!root) return;
  const status = document.getElementById("buyer-tracking-status"), estimate = document.getElementById("buyer-tracking-estimate");
  let socket = null, timer = null, expiry = null, epoch = 0;
  const labels = {NOT_SHARING: "Driver is not sharing for this stop.", WAITING: "Waiting for a GPS update.",
    STALE: "Last position is stale. Waiting for a fresh update.", LOW_ACCURACY: "GPS signal is inaccurate.",
    NEARBY: "Driver may be near your destination.", LIVE: "Live driver update received."};
  function show(data) {
    clearTimeout(expiry);
    window.md7BuyerMap?.update(data);
    status.textContent = labels[data.state] || "Live tracking unavailable.";
    if (Array.isArray(data.coarse_position) && data.state === "LIVE") status.textContent += " Driver reported in your area.";
    if (Number.isInteger(data.age_seconds)) status.textContent += " Updated " + data.age_seconds + " seconds ago.";
    estimate.textContent = Array.isArray(data.eta_minutes) ? "Approximate closing-rate projection: " +
      data.eta_minutes.join("–") + " minutes. Not a road ETA." : "No reliable arrival estimate available.";
    if (["NEARBY", "LIVE"].includes(data.state)) expiry = setTimeout(() => {
      status.textContent = "Last update is no longer fresh."; estimate.textContent = ""; window.md7BuyerMap?.update(null);
    }, Math.max(1000, (35 - (data.age_seconds || 0)) * 1000));
  }
  function cleanup() {
    epoch++; clearTimeout(timer); clearTimeout(expiry); window.md7BuyerMap?.update(null);
    if (socket) {socket.onclose = null; socket.close(); socket = null;}
  }
  async function poll(id) {
    if (document.hidden || epoch !== id) return;
    const controller = new AbortController(), deadline = setTimeout(() => controller.abort(), 8000);
    try {
      const response = await fetch(root.dataset.status, {cache: "no-store", credentials: "same-origin", redirect: "error", signal: controller.signal});
      if (epoch !== id) return;
      if (response.status === 403 || response.status === 401) {
        status.textContent = "Tracking is no longer available for this order."; estimate.textContent = ""; window.md7BuyerMap?.update(null); return;
      }
      if (!response.ok) throw new Error();
      const data = await response.json(); if(epoch === id) show(data);
    } catch (_) {
      if (epoch !== id) return;
      status.textContent = "Connection interrupted. Retrying…"; estimate.textContent = ""; window.md7BuyerMap?.update(null);
    } finally {clearTimeout(deadline);}
    if (epoch === id) timer = setTimeout(() => poll(id), 12000);
  }
  function connect() {
    cleanup();
    if (document.hidden) return;
    const id = epoch;
    if (!window.WebSocket) {poll(id); return;}
    try {
      socket = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + root.dataset.socket);
      socket.onmessage = event => { if (id === epoch) { try {show(JSON.parse(event.data));} catch (_) {} } };
      socket.onclose = () => {if (id === epoch) poll(id);};
      timer = setTimeout(() => {if (socket && socket.readyState === WebSocket.CONNECTING) socket.close();}, 5000);
    } catch (_) {poll(id);}
  }
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {cleanup(); estimate.textContent = ""; status.textContent = "Updates paused.";}
    else connect();
  });
  window.addEventListener("pagehide", cleanup);
  window.addEventListener("online", connect);
  window.addEventListener("offline", () => {cleanup(); status.textContent = "Offline. Last update unavailable."; estimate.textContent = "";});
  connect();
})();

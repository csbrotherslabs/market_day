(() => {
  'use strict';
  const form = document.getElementById('geo-form');
  if (!form) return;
  const $ = id => document.getElementById(id);
  const lat = $('id_latitude'), lon = $('id_longitude'), source = $('id_source');
  const accuracy = $('id_accuracy_m'), confirm = $('id_confirmed'), map = $('geo-map');
  const status = $('geo-status'), results = $('geo-results'), scale = $('geo-scale');
  let step = .0001, zoom = 14, drag = null, generation = 0, tileFrame = 0, pendingPaint = 0;
  const tiles = $('geo-tiles'), caption = $('geo-map-caption');
  // URL is fixed to explicitly configured same-origin static assets.
  const tilePath = map.dataset.localTiles;
  const localTiles = !!tilePath && tilePath.startsWith('/') && !tilePath.startsWith('//') &&
    !tilePath.includes('\\') && new URL(tilePath, location.origin).origin === location.origin;
  const mercator = () => localTiles && valid() && Math.abs(Number(lat.value)) <= 85;
  function projected() {
    const size = 256 * 2 ** zoom;
    const rad = Number(lat.value) * Math.PI / 180;
    return {size, x:(Number(lon.value)+180)/360*size,
      y:(1-Math.asinh(Math.tan(rad))/Math.PI)/2*size};
  }
  function paintTiles() {
    const frame = ++tileFrame;
    tiles.replaceChildren();
    caption.textContent = 'Coordinate grid · street map unavailable';
    if (!mercator()) return;
    const {x,y} = projected(), count = 2 ** zoom;
    const w = map.clientWidth, h = map.clientHeight;
    const left = x-w/2, top = y-h/2;
    let loaded = 0;
    for(let tx=Math.floor(left/256);tx<=Math.floor((left+w)/256);tx++){
      for(let ty=Math.floor(top/256);ty<=Math.floor((top+h)/256);ty++){
        if(ty<0 || ty>=count) continue;
        const image = document.createElement('img');
        image.alt=''; image.draggable=false; image.referrerPolicy='no-referrer';
        image.style.left=(tx*256-left)+'px';image.style.top=(ty*256-top)+'px';
        image.onload=()=>{if(frame===tileFrame){loaded++;caption.textContent=map.dataset.attribution+' · local tiles; missing tiles show grid';}};
        image.onerror=()=>{image.remove();if(!loaded && frame===tileFrame) caption.textContent='Coordinate grid · local map tiles unavailable';};
        image.src=tilePath+zoom+'/'+((tx%count+count)%count)+'/'+ty+'.png';
        tiles.append(image);
      }
    }
  }
  const say = message => { status.textContent = message; };
  const valid = () => lat.value.trim() !== '' && lon.value.trim() !== '' &&
    Number.isFinite(Number(lat.value)) && Math.abs(Number(lat.value)) <= 90 &&
    Number.isFinite(Number(lon.value)) && Math.abs(Number(lon.value)) <= 180;
  const wrap = n => ((n + 180) % 360 + 360) % 360 - 180;
  function draw() {
    scale.textContent = ((mercator() ? 360/(256*2**zoom) * Math.cos(Number(lat.value)*Math.PI/180) : step) * 100 * 111.2).toFixed(2) + ' km latitude / 100 px';
    map.style.backgroundPosition = valid() ? ((Number(lon.value)/step)%32) + 'px ' + ((-Number(lat.value)/step)%32) + 'px' : '0 0';
    map.classList.toggle('geo-selected', valid());
    cancelAnimationFrame(pendingPaint);
    pendingPaint = requestAnimationFrame(paintTiles);
  }
  function choose(a, b, method, acc = '') {
    generation++;
    lat.value = Math.max(-90, Math.min(90, a)).toFixed(6);
    lon.value = wrap(b).toFixed(6);
    source.value = method;
    accuracy.value = acc;
    confirm.checked = false;
    draw();
    say(method === 'GPS' ? 'Device point selected. Reported accuracy: ' + acc + ' m. Confirm or adjust the point.' :
      'Point selected. Review the coordinates and confirm the address.');
  }
  function adjust(dx, dy) {
    if (!valid()) { say('Select a search result, use current location, or enter coordinates before moving the pin.'); return; }
    if (mercator()) {
      const {x,y,size} = projected();
      const nextY = Math.max(0, Math.min(size,y-dy));
      choose(Math.atan(Math.sinh(Math.PI*(1-2*nextY/size)))*180/Math.PI,
        (x+dx)/size*360-180, 'PIN');
    } else choose(Number(lat.value) + dy * step, Number(lon.value) + dx * step, 'PIN');
  }
  [lat, lon].forEach(input => input.addEventListener('input', () => {
    generation++; source.value = 'PIN'; accuracy.value = ''; confirm.checked = false; draw();
  }));
  $('id_country_code').addEventListener('change', () => { generation++; results.replaceChildren(); confirm.checked = false; });
  for (const input of form.querySelectorAll('input:not([type="hidden"]),select,textarea')) {
    if (input !== confirm) input.addEventListener('change', () => { confirm.checked = false; });
  }
  $('geo-gps').addEventListener('click', () => {
    if (!navigator.geolocation || !window.isSecureContext) { say('Device location unavailable. Search or enter coordinates instead.'); return; }
    const request = ++generation;
    say('Waiting for device location permission…');
    navigator.geolocation.getCurrentPosition(pos => {
      if (request !== generation) return;
      if (!Number.isFinite(pos.coords.latitude) || !Number.isFinite(pos.coords.longitude) ||
          !Number.isFinite(pos.coords.accuracy) || pos.coords.accuracy < 0 || pos.coords.accuracy > 99999999) {
        say('Device returned an invalid observation. Choose manually.'); return;
      }
      choose(pos.coords.latitude, pos.coords.longitude, 'GPS', pos.coords.accuracy.toFixed(2));
    }, () => { if (request === generation) say('Location permission denied or unavailable. Search or enter coordinates instead.'); },
    {enableHighAccuracy:true, maximumAge:0, timeout:12000});
  });
  map.addEventListener('pointerdown', event => {
    if (!valid() || event.button !== 0) return;
    drag = {x:event.clientX, y:event.clientY}; map.setPointerCapture(event.pointerId);
  });
  map.addEventListener('pointermove', event => {
    if (!drag || !map.hasPointerCapture(event.pointerId)) return;
    adjust(drag.x - event.clientX, event.clientY - drag.y);
    drag = {x:event.clientX, y:event.clientY};
  });
  for (const name of ['pointerup','pointercancel','lostpointercapture']) map.addEventListener(name, () => {drag = null;});
  map.addEventListener('keydown', event => {
    const moves = {ArrowUp:[0,10], ArrowDown:[0,-10], ArrowLeft:[-10,0], ArrowRight:[10,0]};
    if (moves[event.key]) { event.preventDefault(); adjust(...moves[event.key]); }
  });
  $('geo-zoom-in').addEventListener('click', () => {step = Math.max(.000001, step/2); zoom = Math.min(18,zoom+1); draw();});
  $('geo-zoom-out').addEventListener('click', () => {step = Math.min(.05, step*2); zoom = Math.max(5,zoom-1); draw();});
  async function lookup(mode) {
    if (mode === 'reverse' && !valid()) {say('Select a point first.'); return;}
    const request = ++generation;
    results.replaceChildren();
    say('Looking up local market references…');
    const body = new URLSearchParams({csrfmiddlewaretoken:form.elements.csrfmiddlewaretoken.value,
      country:$('id_country_code').value, mode});
    if (mode === 'reverse') {body.set('latitude',lat.value);body.set('longitude',lon.value);}
    else body.set('query',$('geo-search').value);
    try {
      const response = await fetch(form.dataset.lookup,{method:'POST',body,credentials:'same-origin',cache:'no-store',referrerPolicy:'no-referrer'});
      if (request !== generation) return;
      if (!response.ok) throw new Error('lookup');
      const data = await response.json();
      if (request !== generation) return;
      say(data.results.length ? 'Local market references, not verified street addresses.' : 'No local reference found. Choose coordinates and enter the address manually.');
      for (const row of data.results) {
        const button = document.createElement('button');
        button.type = 'button'; button.className = 'geo-result';
        button.textContent = (mode === 'reverse' ? 'Use place details only: ' : 'Select reference point: ') + row.label;
        button.addEventListener('click', () => {
          if (request !== generation) return;
          if (mode === 'search') choose(Number(row.latitude),Number(row.longitude),'SEARCH');
          $('id_city').value = row.city; $('id_region').value = row.region;
          confirm.checked = false; results.replaceChildren();
          if (mode === 'reverse') say('Place details selected. Your pin has not moved.');
        });
        results.append(button);
      }
    } catch (_) { if (request === generation) say('Lookup unavailable. You can enter the address manually.'); }
  }
  $('geo-find').addEventListener('click', () => lookup('search'));
  $('geo-search').addEventListener('keydown', event => {if(event.key === 'Enter'){event.preventDefault();lookup('search');}});
  $('geo-reverse').addEventListener('click', () => lookup('reverse'));
  if (window.ResizeObserver) new ResizeObserver(draw).observe(map);
  draw();
})();

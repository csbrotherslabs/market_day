/* Provider-neutral coordinate preview. All input is already scope-filtered.
   No network, external tiles, SDK or precise driver position. */
(() => {
  "use strict";
  const valid = point => Array.isArray(point) && point.length === 2 && point.every(Number.isFinite) &&
    Math.abs(point[0]) <= 90 && Math.abs(point[1]) <= 180;
  function json(id, fallback) {
    try {return JSON.parse(document.getElementById(id).textContent);} catch (_) {return fallback;}
  }
  function grid(root, fixed) {
    let areas = [], factor = 1;
    function draw() {
      root.replaceChildren();
      const points = fixed.concat(areas).filter(item => valid(item.point));
      if (!points.length) return;
      const lat = points.map(p=>p.point[0]), lng=points.map(p=>p.point[1]);
      const center = [(Math.min(...lat)+Math.max(...lat))/2,(Math.min(...lng)+Math.max(...lng))/2];
      const w = root.clientWidth || 300, h = root.clientHeight || 240;
      const cos = Math.max(.1, Math.cos(center[0]*Math.PI/180));
      const scale = Math.min(w/Math.max(.04,(Math.max(...lng)-Math.min(...lng))*cos*1.5),
                             h/Math.max(.04,(Math.max(...lat)-Math.min(...lat))*1.5)) * factor;
      for (const item of points) {
        const x=w/2+(item.point[1]-center[1])*cos*scale, y=h/2-(item.point[0]-center[0])*scale;
        if(x<0||x>w||y<0||y>h) continue;
        const marker=document.createElement("div");
        marker.className=item.area?"md7-map-area":"md7-map-marker";
        marker.style.left=x+"px"; marker.style.top=y+"px";
        if(item.area){marker.style.width=Math.min(w,.01*cos*scale)+"px";marker.style.height=Math.min(h,.01*scale)+"px";}
        const label=document.createElement("span");label.textContent=item.label;marker.append(label);root.append(marker);
      }
      const output=root.parentElement.querySelector("[data-map-scale]");
      if(output) output.textContent=(100/scale*111.2).toFixed(1)+" km / 100 px (approx.)";
    }
    const controls=root.parentElement.querySelectorAll("[data-map-action]");
    controls.forEach(button=>button.addEventListener("click",()=>{
      const action=button.dataset.mapAction;
      factor=action==="reset"?1:Math.min(4,Math.max(.5,factor*(action==="in"?1.5:1/1.5)));draw();
    }));
    if(window.ResizeObserver)new ResizeObserver(draw).observe(root);
    draw();
    return {setAreas(items){areas=items.filter(item=>valid(item.point)).slice(0,20);draw();}};
  }
  const buyer=document.getElementById("md7-buyer-map"), dest=json("md7-destination",null);
  const fleet=document.getElementById("md7-fleet-map"), zones=json("md7-zones",[]);
  if(buyer&&valid(dest)) {
    const map=grid(buyer,[{point:dest,label:"Destination"}]);
    window.md7BuyerMap={update(data){map.setAreas(data&&["LIVE","NEARBY"].includes(data.state)&&valid(data.coarse_position)?
      [{point:data.coarse_position,label:"Driver area",area:true}]:[]);}};
  }
  const driver = document.getElementById("md13-driver-map"), points = json("md13-points", {});
  if (driver && valid(points.destination)) {
    const markers = [{point:points.destination, label:"Delivery"}];
    if (valid(points.market)) markers.push({point:points.market, label:"Market"});
    grid(driver, markers);
  }
  if(fleet) {
    const map=grid(fleet,zones.slice(0,50).map(zone=>({point:[zone.latitude,zone.longitude],label:zone.label})));
    window.md7FleetMap={update(rows){map.setAreas(rows.filter(row=>["LIVE","NEARBY"].includes(row.state)&&valid(row.coarse_position))
      .map(row=>({point:row.coarse_position,label:"Order #"+row.order_id,area:true})));}};
  }
})();

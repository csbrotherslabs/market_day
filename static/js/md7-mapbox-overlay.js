/* Mapbox GL JS overlay adapter; injected approved/loaded map instance only.
   No token handling, map constructor, remote style or tiles. */
(function (root) {
  "use strict";
  const empty=()=>({type:"FeatureCollection",features:[]});
  function point(value) {
    if(!Array.isArray(value)||value.length!==2||!value.every(Number.isFinite)||
       Math.abs(value[0])>90||Math.abs(value[1])>180)return null;
    return [value[1],value[0]];
  }
  function collection(fixed,areas) {
    const result=empty();
    fixed.slice(0,50).forEach(entry=>{
      const coords=point(entry.point);
      if(coords)result.features.push({type:"Feature",properties:{kind:"reference",label:String(entry.label).slice(0,100)},geometry:{type:"Point",coordinates:coords}});
    });
    areas.slice(0,20).forEach(entry=>{
      const coords=point(entry.point);
      if(!coords||Math.abs(coords[0])>179.99||Math.abs(coords[1])>89.99)return;
      // Area (not a precise driver pin), same grid resolution as server.
      const [x,y]=coords, d=.005;
      result.features.push({type:"Feature",properties:{kind:"coarse-area",label:String(entry.label).slice(0,100)},
        geometry:{type:"Polygon",coordinates:[[[x-d,y-d],[x+d,y-d],[x+d,y+d],[x-d,y+d],[x-d,y-d]]]}});
    });
    return result;
  }
  function adapter(map) {
    // Caller owns lifecycle and licensing. Only invoke on an already loaded, approved map.
    const id="md7-private-overlay";
    if(!map.getSource(id)) {
      map.addSource(id,{type:"geojson",data:empty()});
      map.addLayer({id:id+"-area",type:"fill",source:id,filter:["==",["get","kind"],"coarse-area"],paint:{"fill-color":"#198754","fill-opacity":.22}});
      map.addLayer({id:id+"-point",type:"circle",source:id,filter:["==",["get","kind"],"reference"],paint:{"circle-radius":7,"circle-color":"#198754","circle-stroke-width":2,"circle-stroke-color":"#ffffff"}});
    }
    return {update(fixed,areas){map.getSource(id).setData(collection(fixed,areas));},clear(){map.getSource(id).setData(empty());}};
  }
  const api={collection,adapter};
  if(typeof module!=="undefined"&&module.exports)module.exports=api;
  else root.md7MapboxOverlay=api;
})(typeof window==="undefined"?globalThis:window);

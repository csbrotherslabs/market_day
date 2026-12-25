(() => {
  "use strict";
  const root=document.getElementById("md7-fleet");if(!root)return;
  const list=document.getElementById("md7-fleet-rows"),state=document.getElementById("md7-fleet-state"),refresh=document.getElementById("md7-fleet-refresh");
  const labels={LIVE:"Live sharing",NEARBY:"Near destination",WAITING:"Awaiting GPS",STALE:"Stale",LOW_ACCURACY:"Low accuracy",NOT_SHARING:"Not sharing with operations",UNAVAILABLE:"Unavailable"};
  let epoch=0,timer=null,expiry=null,controller=null;
  function clear(message){list.replaceChildren();window.md7FleetMap?.update([]);state.textContent=message;}
  function stop(message){epoch++;clearTimeout(timer);clearTimeout(expiry);controller?.abort();controller=null;clear(message);}
  async function load(){
    epoch++; clearTimeout(timer); controller?.abort();
    if(document.hidden){stop("Updates paused.");return;}
    const id=epoch;const requestController=new AbortController();controller=requestController;
    const deadline=setTimeout(()=>requestController.abort(),8000);
    try{
      const response=await fetch(root.dataset.url,{credentials:"same-origin",cache:"no-store",redirect:"error",signal:requestController.signal});
      if(id!==epoch)return;
      if(response.status===403||response.status===401){clear("Access is no longer available.");return;}
      if(!response.ok)throw new Error();
      const data=await response.json();if(id!==epoch)return;
      const rows=Array.isArray(data.rows)?data.rows.slice(0,20):[];
      clearTimeout(expiry);list.replaceChildren();
      rows.forEach(row=>{
        const li=document.createElement("li"),details=document.createElement("div"),title=document.createElement("strong"),text=document.createElement("span");
        title.textContent="Order #"+row.order_id+(row.driver_id?" · Driver #"+row.driver_id:"");
        text.textContent=(labels[row.state]||"Unavailable")+(Number.isInteger(row.age_seconds)?" · "+row.age_seconds+"s ago":"");
        details.append(title,text);li.append(details);list.append(li);
      });
      window.md7FleetMap?.update(rows);
      state.textContent=rows.length?rows.length+" active delivery rows":"No active deliveries.";
      // Clear any map area before the oldest fresh sample expires, even if refresh hangs.
      const ages=rows.filter(r=>["LIVE","NEARBY"].includes(r.state)).map(r=>Number(r.age_seconds)||0);
      if(ages.length)expiry=setTimeout(()=>clear("Fleet updates are stale. Refreshing…"),Math.max(1000,(35-Math.max(...ages))*1000));
    }catch(_){if(id!==epoch)return;clear("Fleet connection unavailable. Retrying…");}
    finally{clearTimeout(deadline);}
    if(id===epoch)timer=setTimeout(load,15000);
  }
  refresh.addEventListener("click",load);
  document.addEventListener("visibilitychange",()=>document.hidden?stop("Updates paused."):load());
  window.addEventListener("pagehide",()=>stop("Updates paused."));
  window.addEventListener("offline",()=>stop("Offline. Fleet location unavailable."));
  window.addEventListener("online",load);
  load();
})();

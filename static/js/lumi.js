(() => {
 const dock=document.querySelector('#lumiDock'),entry=document.querySelector('#askLumi');
 const root=()=>document.querySelector('#lumi');
 let night=matchMedia('(prefers-color-scheme: dark)').matches,lite=!!navigator.connection?.saveData,timer,job;
 try{night=(localStorage.getItem('marketflow-theme')|| (night?'dark':'light'))==='dark'}catch{}
 function size(){root()?.classList.toggle('compact',!!dock||innerWidth<1000)}
 function clear(){
   job?.abort();clearInterval(timer);
   if(dock){dock.close();dock.replaceChildren();entry.focus()}
   else if(root()){root().replaceChildren();location.replace(root().getAttribute('action'))}
 }
 function paint(){
   const f=root();if(!f)return;
   f.classList.toggle('night',night);size();
   f.querySelector('[data-lite]').textContent=lite?'Show photos':'Text only';
   f.querySelectorAll('img[data-src]').forEach(i=>{i.hidden=lite;if(!lite)i.src=i.dataset.src});
 }
 function ready(){
   const f=root();if(!f)return;
   if(entry?.dataset.market && f.querySelector('[name=market]')){
    f.querySelector('[name=market]').value=entry.dataset.market;
    f.querySelector('[name=resource]').value=entry.dataset.resource;
    if(!f.querySelector('[name=chat]').value){
      const btn=document.createElement('button');btn.name='action';btn.value='bind';btn.textContent='Review this record';f.querySelector('.chips')?.prepend(btn)
    }
   }
   paint();const area=f.querySelector('section');area.scrollTop=area.scrollHeight;
   if(dock)area.focus();
   const time=f.querySelector('time'),end=Math.min(Date.now()+120000,Date.parse(f.dataset.expiry)||Infinity);
   clearInterval(timer);
   timer=setInterval(()=>{
    if(f.dataset.expiry && Date.parse(f.dataset.expiry)<=Date.now()){clear();return}
    if(time){const s=Math.max(0,Math.ceil((end-Date.now())/1000));time.textContent=Math.floor(s/60)+':'+String(s%60).padStart(2,'0');if(!s)f.querySelector('[value=confirm]').disabled=true}
   },1000);
   network();
 }
 function network(){const out=root()?.querySelector('[data-status]');if(out)out.textContent=navigator.onLine?'':'Offline. Nothing is queued. Reconnect to retry.'}
 async function load(url,body){
   const old=root(),status=old?.querySelector('[data-status]');
   if(status)status.textContent='Loading…';
   job?.abort();const ctl=job=new AbortController();
   try{
    const res=await fetch(url,{method:body?'POST':'GET',body,cache:'no-store',signal:ctl.signal,redirect:'manual'});
    if(!res.ok){if([0,403,404].includes(res.status)){clear();return}throw Error()}
    const doc=new DOMParser().parseFromString(await res.text(),'text/html'),next=doc.querySelector('#lumi');
    if(!next||ctl.signal.aborted)throw Error();
    if(old && (old.dataset.role!==next.dataset.role || old.querySelector('[name=guard]').value!==next.querySelector('[name=guard]').value)){clear();return}
    if(dock){dock.replaceChildren(next);if(!dock.open)dock.showModal()}
    else{old.replaceWith(next);history.replaceState(null,'',next.querySelector('.expand').href)}
    ready();
    if(body)root().querySelector('section').focus();
   }catch(e){
    if(ctl.signal.aborted)return;
    if(!old){location.assign(url);return}
    if(old.querySelector('[name=ticket]')){clear();return}
    status.textContent='Unable to refresh. Check your history before resending. ';
    const retry=document.createElement('button');retry.type='button';retry.textContent='Reload chat';
    retry.onclick=()=>load(old.querySelector('.expand').href);status.append(retry);
   }
 }
 entry?.addEventListener('click',e=>{e.preventDefault();load(entry.href)});
 dock?.addEventListener('cancel',e=>{e.preventDefault();clear()});
 document.addEventListener('click',e=>{
  const el=e.target.closest('#lumi button,#lumi a');if(!el)return;
  const f=root(),d=el.dataset;
  if(el.hasAttribute('data-close')&&dock){e.preventDefault();clear()}
  if(el.hasAttribute('data-chat')){e.preventDefault();load(f.getAttribute('action')+el.search)}
  if(d.toggle){const name='show-'+d.toggle,open=!f.classList.contains(name);f.classList.remove('show-nav','show-aside');if(open){f.classList.add(name);f.querySelector(d.toggle+' button')?.focus()}}
  if(el.hasAttribute('data-theme-switch')){night=!night;paint()}
  if(el.hasAttribute('data-lite')){lite=!lite;paint()}
 });
 document.addEventListener('input',e=>{
  if(e.target.matches('#lumi input[type=search]'))root().querySelectorAll('[data-chat]').forEach(a=>a.hidden=!(a.textContent+' '+a.dataset.chat).toLowerCase().includes(e.target.value.toLowerCase()))
 });
 document.addEventListener('submit',e=>{
  const f=root();if(e.target!==f)return;
  e.preventDefault();if(!navigator.onLine){network();return}
  const b=e.submitter,action=b?.value||'ask',data=new FormData(f);
  data.set('action',action);data.set('topic',b?.dataset.topic||'');
  if(action!=='ask')data.delete('prompt');
  else if(!data.get('prompt').trim()){f.querySelector('[name=prompt]').focus();return}
  if(action==='forget'&&!confirm('Delete this private chat?'))return;
  load(f.getAttribute('action'),data)
 });
 document.addEventListener('keydown',e=>{
  const f=root();if(e.key==='Escape' && f?.matches('.show-nav,.show-aside')){
   e.preventDefault();const tab=f.classList.contains('show-nav')?'nav':'aside';
   f.classList.remove('show-nav','show-aside');f.querySelector('[data-toggle='+tab+']').focus()
  }
 });
 addEventListener('resize',size);addEventListener('offline',network);addEventListener('online',network);
 addEventListener('pagehide',()=>{if(root())root().replaceChildren()});
 addEventListener('pageshow',e=>{if(e.persisted&&root())clear()});
 ready();
})();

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
   paint();const area=f.querySelector('section');area.scrollTop=f.querySelector('[data-panel]')?0:area.scrollHeight;
   const review=f.querySelector('[data-deadline]');
   const expiry=Date.parse(review?.dataset.deadline);
   function tick(){
     if(!review)return;
     const left=Math.max(0,Math.ceil((expiry-Date.now())/1000));
     review.querySelector('[data-clock]').textContent=left?Math.floor(left/60)+':'+String(left%60).padStart(2,'0'):'Expired · Request a new review';
     review.querySelectorAll('button').forEach(b=>b.disabled=!left||!navigator.onLine);
   }
   tick();
   if(dock)area.focus();
   const time=f.querySelector('time'),end=Math.min(Date.now()+120000,Date.parse(f.dataset.expiry)||Infinity);
   clearInterval(timer);
   timer=setInterval(()=>{
    tick();
    if(f.dataset.expiry && Date.parse(f.dataset.expiry)<=Date.now()){clear();return}
    if(time){const s=Math.max(0,Math.ceil((end-Date.now())/1000));time.textContent=Math.floor(s/60)+':'+String(s%60).padStart(2,'0');if(!s)f.querySelector('[value=confirm]').disabled=true}
   },1000);
   network();
 }
 function network(){const out=root()?.querySelector('[data-status]');if(out)out.textContent=navigator.onLine?'':'Offline. Nothing is queued. Reconnect to retry.'}
 async function load(url,body){
   const old=root(),status=old?.querySelector('[data-status]');
   if(status)status.textContent='Loading…';
   old?.setAttribute('aria-busy','true');
   job?.abort();const ctl=job=new AbortController();
   let timeout=false;
   const deadline=setTimeout(()=>{timeout=true;ctl.abort()},20000);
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
    if(ctl.signal.aborted && !timeout)return;
    if(!old){location.assign(url);return}
    old.removeAttribute('aria-busy');
    if(old.querySelector('[name=ticket],[data-deadline]')){clear();return}
    status.textContent='Unable to refresh. Check your history before resending. ';
    const retry=document.createElement('button');retry.type='button';retry.textContent='Reload chat';
    retry.onclick=()=>load(old.querySelector('.expand').href);status.append(retry);
   }finally{clearTimeout(deadline)}
 }
 entry?.addEventListener('click',e=>{e.preventDefault();load(entry.href)});
 dock?.addEventListener('cancel',e=>{e.preventDefault();clear()});
 document.addEventListener('click',e=>{
  const el=e.target.closest('#lumi button,#lumi a');if(!el)return;
  const f=root(),d=el.dataset;
  if(el.hasAttribute('data-close')&&dock){e.preventDefault();clear()}
  if(el.hasAttribute('data-chat')){e.preventDefault();load(f.getAttribute('action')+el.search)}
  if(d.adjust && !f.hasAttribute('aria-busy')){
    if(!navigator.onLine){network();return}
    const row=el.closest('[data-line]').dataset;
    const qty=Math.max(Number(row.min),Number(row.qty)+Number(row.step)*Number(d.adjust));
    if(qty===Number(row.qty))return;
    f.elements.list.value=Array.from(f.querySelectorAll('[data-line]'),l=>[l.dataset===row?String(qty):l.dataset.qty,l.dataset.unit,l.dataset.line].join(' ')).join(', ');
    f.requestSubmit(f.querySelector('[value="panel.plan"]'));
  }
  if(d.jump)f.querySelector('#'+d.jump)?.focus();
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
  if(f.hasAttribute('aria-busy'))return;
  const b=e.submitter,data=new FormData(f);
  let action=b?.value||'ask';
  if(action==='ask' && f.elements.list && /^(?:i need |buy |please buy |add |budget |ghs|gh₵|[0-9])/i.test(data.get('prompt')?.trim()||'')){
    action='panel.plan';data.set('list',data.get('prompt').trim());data.delete('budget')
  }
  if(b?.dataset.choice)data.set('choice',b.dataset.choice);
  if(b?.dataset.amount)data.set('amount',b.dataset.amount);
  if(!['panel.approve','panel.reject'].includes(action))data.delete('proof');
  if(!['panel.continue','panel.withdraw'].includes(action))for(const k of [...data.keys()])if(k==='secret'||k==='transfer'||k.startsWith('wa_'))data.delete(k);
  if(action!=='panel.plan'){data.delete('list');data.delete('budget')}
  data.set('action',action);data.set('topic',b?.dataset.topic||'');
  if(action!=='ask')data.delete('prompt');
  else if(!data.get('prompt')?.trim()){f.querySelector('[name=prompt]')?.focus();return}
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

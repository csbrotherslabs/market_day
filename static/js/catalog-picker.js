(() => {
 const search=document.getElementById('catalogSearch'), select=document.getElementById('catalogSelect');
 if(!search || !select) return;
 const options=Array.from(select.options), preview=document.getElementById('catalogPreview'), unit=document.getElementById('catalogUnit');
 search.addEventListener('input',()=>{
   const q=search.value.trim().toLowerCase(), selected=select.value;
   select.replaceChildren(...options.filter(o=>!o.value || o.value===selected || (o.textContent+' '+(o.dataset.aliases||'')).toLowerCase().includes(q)));
   select.value=selected;
 });
 select.addEventListener('change',()=>{
   const o=select.selectedOptions[0];
   preview.hidden=!o?.dataset.image;
   if(o?.dataset.image) preview.src=o.dataset.image; else preview.removeAttribute('src');
   const stock=document.querySelector('[name=available_qty]');
   if(stock) stock.step=['kg','litre'].includes(o?.dataset.unit)?'0.001':'1';
   unit.textContent=o?.dataset.unit?'Price and available stock per '+o.dataset.unit:'Select a catalog product.';
 });
})();


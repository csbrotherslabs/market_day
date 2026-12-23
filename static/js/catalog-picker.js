(() => {
 const search = document.getElementById('catalogSearch'), select = document.getElementById('catalogSelect');
 if (!search || !select) return;
 const options = Array.from(select.options), preview = document.getElementById('catalogPreview');
 const unit = document.getElementById('catalogUnit'), name = document.getElementById('catalogName');
 const placeholder = document.getElementById('catalogPlaceholder'), rule = document.getElementById('catalogRule');
 const matches = document.getElementById('catalogMatches'), stock = document.querySelector('[name=available_qty]');
 function renderSelection() {
   const o = select.selectedOptions[0], chosen = !!o?.value;
   preview.hidden = !o?.dataset.image;
   placeholder.hidden = !preview.hidden;
   if (o?.dataset.image) preview.src = o.dataset.image;
   else preview.removeAttribute('src');
   name.textContent = chosen ? o.textContent : 'Select a catalog product';
   unit.textContent = chosen ? o.dataset.category + ' · ' + o.dataset.code :
     'Product identity, measurement and representative image are managed by Market Day.';
   rule.textContent = chosen ? 'Minimum purchase: ' + o.dataset.minimum + ' ' + o.dataset.unit +
     ' · Purchase increment: ' + o.dataset.increment + ' ' + o.dataset.unit : '';
   if (stock) stock.step = ['kg','litre'].includes(o?.dataset.unit) ? '0.001' : chosen ? '1' : '0.001';
 }
 search.addEventListener('input', () => {
   const tokens = search.value.trim().toLowerCase().split(/\s+/).filter(Boolean), selected = select.value;
   const results = options.filter(o => o.value && tokens.every(token =>
     [o.textContent, o.dataset.aliases, o.dataset.code, o.dataset.category].join(' ').toLowerCase().includes(token)));
   select.replaceChildren(options[0], ...options.filter(o => o.value && (o.value === selected || results.includes(o))));
   select.value = selected;
   matches.textContent = results.length + ' matching catalog product' + (results.length === 1 ? '' : 's');
   renderSelection();
 });
 select.addEventListener('change', renderSelection);
 renderSelection();
})();

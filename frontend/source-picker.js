/* Shared library browser for account and Perps assignments. */
(() => {
  const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const normalize=v=>String(v??'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
  function filter(items,query='',folder=''){
    const words=normalize(query).trim().split(/\s+/).filter(Boolean);
    return items.filter(s=>(!folder||(s.folder||'General')===folder)&&words.every(w=>normalize([s.name,s.id,s.symbol,s.timeframe,s.folder].join(' ')).includes(w)));
  }
  function mount(root,items,options={}){
    const value=options.value|| (s=>s.id),name=options.name||'source_id';
    let lastNotified;
    let folder='',query='',selected=options.selected||value(items[0]||{});
    root.classList.add('stx-library-picker');
    root.innerHTML=`<input type="search" class="tn-input" aria-label="Buscar algoritmo o portafolio" placeholder="Buscar por nombre, ID, símbolo o temporalidad…"><div class="stx-library-layout"><nav aria-label="Carpetas de la biblioteca"></nav><div><p class="stx-library-count" role="status"></p><div class="stx-library-results"></div></div></div>`;
    function notify(){if(lastNotified!==selected){lastNotified=selected;options.onSelection?.(items.find(s=>value(s)===selected)||null);}}
    function draw(){
      const found=filter(items,query,folder);
      if(!found.some(s=>value(s)===selected))selected='';
      const folders=[...new Set(items.map(s=>s.folder||'General'))].sort((a,b)=>a.localeCompare(b));
      root.querySelector('nav').innerHTML=[['','Todas las carpetas',items.length],...folders.map(f=>[f,f,items.filter(s=>(s.folder||'General')===f).length])].map(([key,title,count])=>`<button type="button" data-folder="${esc(key)}" aria-pressed="${folder===key}"><span>${esc(title)}</span><small>${count}</small></button>`).join('');
      root.querySelector('.stx-library-count').textContent=`${found.length} ${found.length===1?'resultado':'resultados'}`;
      root.querySelector('.stx-library-results').innerHTML=found.map(s=>`<label><input type="radio" name="${esc(name)}" value="${esc(value(s))}" ${selected===value(s)?'checked':''} required><span><strong>${esc(s.name)}</strong><small>${esc([s.symbol,s.timeframe,s.folder||'General'].filter(Boolean).join(' · '))}</small></span></label>`).join('')||'<p class="stx-sub">No hay resultados. Prueba otro nombre o carpeta.</p>';
      root.querySelectorAll('[data-folder]').forEach(b=>b.onclick=()=>{folder=b.dataset.folder;draw();});
      root.querySelectorAll('input[type=radio]').forEach(r=>r.onchange=()=>{selected=r.value;notify();});
      notify();
    }
    root.querySelector('input[type=search]').oninput=e=>{query=e.target.value;draw();};
    draw();return {selected:()=>items.find(s=>value(s)===selected)||null};
  }
  window.StratixSourcePicker={filter,mount};
})();

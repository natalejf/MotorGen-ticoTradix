/* Library presentation preferences do not modify saved strategies. */
document.addEventListener('DOMContentLoaded', () => {
  const grids = {
    'candidates-grid': null,
    'saved-folders-grid': 'strategy',
    'saved-strategies-grid': null,
    'saved-portfolio-folders-grid': 'portfolio',
    'saved-portfolios-grid': null,
    'port-engine-cards-grid': null,
    'portfolio-strategy-checklist': null,
    'retest-cards-grid': null,
  };
  const read = key => { try { return localStorage.getItem(key); } catch { return null; } };
  const write = (key, value) => { try { localStorage.setItem(key, value); } catch {} };
  Object.entries(grids).forEach(([id, kind]) => {
    const grid = document.getElementById(id);
    if (!grid) return;
    const toolbar = document.createElement('div');
    toolbar.className = 'library-layout-toolbar';
    const label = document.createElement('label');
    label.textContent = 'Tarjetas por fila ';
    const columns = document.createElement('select');
    columns.setAttribute('aria-label', 'Tarjetas por fila');
    [3, 4, 5, 6].forEach(n => columns.add(new Option(String(n), String(n))));
    columns.value = ['3','4','5','6'].includes(read(`stratix-columns-${id}`)) ? read(`stratix-columns-${id}`) : '3';
    const applyColumns = () => {
      grid.classList.add('library-layout-grid');
      grid.style.setProperty('--library-columns', columns.value);
      write(`stratix-columns-${id}`, columns.value);
    };
    columns.onchange = applyColumns;
    label.append(columns); toolbar.append(label); grid.before(toolbar); applyColumns();
    if (!kind) return;
    const orderLabel = document.createElement('label');
    orderLabel.textContent = 'Ordenar carpetas ';
    const order = document.createElement('select');
    [['name','Nombre A–Z'], ['reverse','Nombre Z–A'], ['count','Más elementos']].forEach(([value,text]) => order.add(new Option(text,value)));
    order.value = ['name','reverse','count'].includes(read(`stratix-folder-sort-${kind}`)) ? read(`stratix-folder-sort-${kind}`) : 'name';
    orderLabel.append(order); toolbar.append(orderLabel);
    const decorate = () => {
      const cards = [...grid.children].filter(card => card.querySelector('span[title]'));
      const nameOf = card => card.querySelector('span[title]').getAttribute('title');
      cards.forEach(card => {
        if (card.querySelector('[data-edit-folder]')) return;
        const name = nameOf(card);
        const button = document.createElement('button');
        button.type = 'button'; button.className = 'btn-secondary text-[11px] py-1 px-2';
        button.textContent = 'Renombrar'; button.dataset.editFolder = '';
        button.setAttribute('aria-label', `Renombrar carpeta ${name}`);
        button.onclick = async () => {
          const answer = prompt('Nuevo nombre de carpeta:', name);
          if (answer === null || !answer.trim() || answer.trim() === name) return;
          button.disabled = true;
          try {
            const response = await fetch(`/api/library-folder/${kind}/${encodeURIComponent(name)}`, {
              method:'PATCH', headers:{'Content-Type':'application/json'}, body:JSON.stringify({name:answer.trim()})
            });
            const result = await response.json();
            if (!response.ok) throw new Error(result.detail || 'No se pudo renombrar la carpeta.');
            if (kind === 'strategy') {
              if (state.savedBatchFilter === name) state.savedBatchFilter = result.folder;
              await loadStrategyFolders();
            } else {
              if (state.savedPortfolioSelectedFolder === name) state.savedPortfolioSelectedFolder = result.folder;
              await loadPortfolioFolders();
            }
          } catch (error) { alert(error.message); } finally { button.disabled = false; }
        };
        card.lastElementChild.append(button);
      });
      const count = card => Number(card.textContent.match(/(\d+)\s+(algos|portafolios)/)?.[1] || 0);
      const sorted = [...cards].sort((a,b) => {
        const names = nameOf(a).localeCompare(nameOf(b), 'es', {numeric:true,sensitivity:'base'});
        return order.value === 'count' ? count(b)-count(a) || names : order.value === 'reverse' ? -names : names;
      });
      if (sorted.some((card,i) => card !== cards[i])) sorted.forEach(card => grid.append(card));
    };
    order.onchange = () => { write(`stratix-folder-sort-${kind}`, order.value); decorate(); };
    new MutationObserver(decorate).observe(grid, {childList:true}); decorate();
  });
});

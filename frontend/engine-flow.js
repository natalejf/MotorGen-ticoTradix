/* Discovery and independent validation, using Stratix's existing components. */
document.addEventListener('DOMContentLoaded', () => {
  const $ = id => document.getElementById(id);
  const labels = {config:'Mercado y búsqueda',indicators:'Indicadores',orders:'Entradas y salidas',classification:'Filtros',risk:'Riesgo y horarios',results:'Resultados'};
  document.querySelectorAll('#section-engine .tab-btn').forEach(button => {
    if (button.dataset.tab !== 'indicators') button.textContent=labels[button.dataset.tab] || button.textContent;
  });
  const advanced=$('check-island-model')?.closest('.grid');
  if(advanced){
    const details=document.createElement('details');details.className='engine-disclosure';
    const summary=document.createElement('summary');summary.textContent='Ajustes avanzados de evolución';
    advanced.before(details);details.append(summary,advanced);
  }
  const modeling=$('select-modeling-mode')?.closest('.grid');
  if(modeling){
    const details=document.createElement('details');details.className='engine-disclosure';
    const summary=document.createElement('summary');summary.textContent='Modelado, costos y presupuesto aleatorio';
    modeling.before(details);details.append(summary,modeling);
  }
  const tools=document.createElement('details');tools.className='engine-tools';
  const toolsTitle=document.createElement('summary');toolsTitle.textContent='Herramientas';tools.append(toolsTitle);
  const menu=document.createElement('div');tools.append(menu);
  $('btn-update-data')?.before(tools);
  ['btn-update-data','btn-toggle-neural','btn-clear-all-phases'].forEach(id=>{if($(id))menu.append($(id));});
  const validatorBlock=$('check-validate-during')?.closest('.mt-4');
  if(validatorBlock){
    const panel=document.createElement('div');panel.id='panel-validation';panel.className='tab-panel hidden engine-validation';
    panel.innerHTML='<h2>Validación adicional</h2><p>Descubre primero y valida después desde Mis Algoritmos. Estas pruebas están desactivadas por defecto; activarlas añade tiempo de cálculo y no elimina resultados del creador.</p>';
    panel.append(validatorBlock);$('panel-results').before(panel);
    const button=document.createElement('button');button.className='tab-btn';button.dataset.tab='validation';button.textContent='Validación';
    document.querySelector('[data-tab="results"]').before(button);
    button.onclick=()=>{
      state.activeTab='validation';
      document.querySelectorAll('#section-engine .tab-btn').forEach(b=>b.classList.toggle('active',b===button));
      document.querySelectorAll('#section-engine .tab-panel').forEach(p=>p.classList.toggle('hidden',p!==panel));
    };
    const sync=()=>{
      $('validators-box').hidden=!$('check-validate-during').checked;
    };
    $('check-validate-during').addEventListener('change',sync);sync();
  }
  const policy=$('select-dsr-policy');
  if(policy){const sync=()=>{$('input-min-dsr').disabled=policy.value==='off';};policy.addEventListener('change',sync);sync();}
  const controls=document.createElement('div');controls.className='validation-toolbar';
  const label=document.createElement('label');label.textContent='Prueba a ejecutar ';
  const kind=document.createElement('select');kind.id='select-validation-kind';kind.className='tn-select';
  [['monte_carlo','Monte Carlo · 1.000 simulaciones'],['walk_forward','Walk-Forward'],['multiverse','Multiverso · 60 mercados'],['all','Suite completa · cuatro pruebas']].forEach(([value,text])=>kind.add(new Option(text,value)));
  label.append(kind);controls.append(label);
  const separate=document.createElement('button');separate.className='btn-secondary';separate.textContent='Apartar las que no aprobaron';
  separate.onclick=async()=>{
    const folder=$('select-retest-folder').value;
    if(folder==='ALL'){alert('Elige una carpeta concreta.');return;}
    if(!confirm('Mover las estrategias que no aprobaron la última prueba a una carpeta Revisar. Las aprobadas permanecen aquí. No se eliminan algoritmos.'))return;
    separate.disabled=true;
    try{
      const response=await fetch('/api/retest/separate-failed',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({folder})});
      const result=await response.json();if(!response.ok)throw Error(result.detail || 'No se pudo organizar la carpeta.');
      alert(`${result.count} estrategias movidas a ${result.folder}.`);await loadRetestFolderOptions();await loadStrategyFolders();
    }catch(error){alert(error.message);}finally{separate.disabled=false;}
  };
  controls.append(separate);$('select-retest-folder')?.closest('.grid')?.before(controls);
  const library=document.createElement('div');library.className='validation-toolbar';
  const validate=document.createElement('button');validate.className='btn-secondary';validate.textContent='Validar esta carpeta';
  validate.onclick=async()=>{const folder=state.savedBatchFilter || 'ALL';showSection('retest-validation');await loadRetestView();$('select-retest-folder').value=folder;};
  const filter=document.createElement('select');filter.className='tn-select';filter.setAttribute('aria-label','Filtrar por validación');
  [['','Todas las validaciones'],['walk_forward','Walk-Forward aprobado'],['monte_carlo','Monte Carlo aprobado'],['multiverse','Multiverso aprobado'],['all','Suite completa aprobada']].forEach(([value,text])=>filter.add(new Option(text,value)));
  filter.onchange=()=>{state.savedValidationFilter=filter.value;renderSavedStrategiesGrid();};
  library.append(validate,filter);$('saved-strategies-grid')?.before(library);
});

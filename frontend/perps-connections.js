/* Account connections are reusable by the copier and future MFP execution adapters. */
document.addEventListener('DOMContentLoaded', () => {
  const esc=escapeWorkspaceText, section=document.createElement('section');
  section.id='section-perps-connections';section.className='app-section hidden';section.innerHTML='<div class="pp-app perps-app"></div>';
  document.getElementById('section-engine').before(section);
  const panel=section.firstElementChild, nav=document.createElement('button');
  nav.className='sidebar-item';nav.dataset.section='perps-connections';nav.innerHTML='<span class="sidebar-item-icon">◉</span><span class="flex-1">Cuentas Perps</span>';
  nav.onclick=()=>window.openPerpsConnections();document.querySelector('#app-sidebar nav').append(nav);
  const dialog=document.createElement('dialog');dialog.className='stx-dialog pp-dialog perps-connection-dialog';document.body.append(dialog);
  let records=[],busy=false,message='',editing=null;
  async function api(path,body){
    const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),45000);
    try{
      const res=await fetch('/api/perps/'+path,{method:body===undefined?'GET':'POST',headers:{'Content-Type':'application/json','X-Stratix-Perps':'1'},body:body===undefined?undefined:JSON.stringify(body),signal:controller.signal,cache:'no-store'});
      const raw=await res.text();let result;try{result=JSON.parse(raw);}catch{throw Error('Respuesta del servidor inválida ('+res.status+').');}
      if(!res.ok)throw Error(typeof result.detail==='string'?result.detail:JSON.stringify(result.detail));return result;
    }catch(e){throw Error(e.name==='AbortError'?'La verificación agotó su tiempo. Podés reintentar; no se enviaron órdenes.':e.message);}finally{clearTimeout(timeout);}
  }
  function render(){
    panel.innerHTML=`<header class="pp-head"><div class="pp-brand"><span class="pp-mark">◉</span><div><b>Cuentas Perps</b><small>CONEXIONES · STRATIX</small></div></div><button data-cmd="new-mfp" class="pp-primary" ${busy?'disabled':''}>+ Conexión MFP</button><button data-cmd="new-mt5" ${busy?'disabled':''}>+ Conexión MT5</button><button data-cmd="refresh" ${busy?'disabled':''}>Actualizar</button></header>
      <div class="perps-status" role="status"><span>${busy?'Procesando…':'Gestor disponible'}</span><span>Crear o verificar conexiones no enciende algoritmos ni envía órdenes</span></div>
      <div class="pp-layout"><main class="pp-main"><p class="pp-note" role="status">${esc(message)}</p>
      <section class="pp-connection"><h3>Conecta las cuentas una vez</h3><p class="perps-muted">MFP necesita una clave oficial de API; tener la página abierta no reemplaza esa clave. MT5 puede detectarse desde el terminal abierto. Las conexiones se guardan por separado del plan del copiador.</p></section>
      ${records.map(r=>{const v=r.verification||{},ready=v.ready_live,accounts=v.accounts||[];return `<article class="pp-group"><div class="pp-group-head perps-title"><div><h3>${esc(r.name)}</h3><span class="pp-chip">${r.provider==='mfp'?'MYFUNDEDPERPS · '+esc(r.environment):'MT5 · TERMINAL LOCAL'}</span></div><span class="pp-tag ${ready?'green':v.error?'red':''}">${ready?'LISTA':v.connected?'CONECTADA · REVISAR':'SIN VERIFICAR'}</span></div><div class="pp-connection" style="margin:16px"><p>${esc(v.error||'Verificación correcta.')}</p><p class="perps-muted">${r.provider==='mfp'?`Cuenta: ${esc(r.account_id||'sin seleccionar')} · API key ${r.key_configured?'guardada':'pendiente'}`:`Login: ${esc(r.login||'pendiente')} · ${esc(r.server||'servidor pendiente')}`} · Símbolo ${esc(r.symbol)}</p>${accounts.length?`<label>Cuenta MFP detectada<select data-account="${r.id}"><option value="">Seleccionar cuenta</option>${accounts.map(a=>`<option value="${esc(a.id||a.account_id)}" ${(a.id||a.account_id)===r.account_id?'selected':''}>${esc(a.name||a.plan_name||a.id||a.account_id)}</option>`).join('')}</select></label><button data-cmd="account" data-id="${r.id}" ${busy?'disabled':''}>Guardar cuenta seleccionada</button>`:''}<div class="pp-group-actions"><button class="pp-primary" data-cmd="verify" data-id="${r.id}" ${busy?'disabled':''}>Verificar ${r.provider==='mfp'?'API MFP':'terminal MT5'}</button><button data-cmd="edit" data-id="${r.id}" ${busy?'disabled':''}>Editar conexión</button><button data-cmd="use" data-id="${r.id}" ${busy?'disabled':''}>Usar en copiador</button></div><small class="perps-muted">${v.checked_at?'Verificada: '+esc(new Date(v.checked_at).toLocaleString('es-AR')):'Verificación pendiente'}</small></div></article>`;}).join('')||'<div class="pp-empty"><strong>Todavía no hay conexiones.</strong><p>Crea una conexión MFP y detecta tu terminal MT5 para poder configurar el copiador.</p></div>'}
      </main><aside class="pp-aside"><section class="pp-stat"><h4>Dos usos independientes</h4><p><b>Copiador Perps/MT5</b><br>Una cuenta MFP y otra MT5 para cobertura inversa.</p><p><b>Algoritmos sobre MFP</b><br>Abre Algoritmos Perps para asignar estrategias guardadas, evaluar el feed oficial y activar perfiles compatibles sin MT5.</p><p class="perps-muted">PropPass y RocketPass actuales ejecutan su lógica en NinjaTrader. Sus controles de Futuros todavía no ejecutan órdenes MFP. No se presentan como compatibles hasta portar y probar esa lógica.</p></section><section class="pp-stat"><h4>Prueba sin operar</h4><p>Guarda la clave, verifica la API y selecciona la cuenta. Detecta MT5 y guarda el vínculo. Luego usa “Usar en copiador”. El modo de ejecución del plan se conserva.</p><button data-cmd="copier">Abrir copiador</button></section></aside></div>`;
  }
  async function refresh(){records=(await api('connections')).connections;render();}
  window.openPerpsConnections=()=>{showSection('perps-connections');refresh().catch(e=>{message=e.message;render();});};
  window.openPerpsConnectionForm=async(provider='mfp',id)=>{await refresh();const record=id?records.find(r=>r.id===id):null;if(id&&!record)throw Error('Conexión no encontrada.');openForm(provider,record);};
  function openForm(provider,record){
    editing=record?.id||null;const r=record||{provider,name:provider==='mfp'?'MyFundedPerps':'MT5 local',symbol:provider==='mfp'?'NAS100':'USTECm',login:0,server:''};
    dialog.innerHTML=`<form><h2>${record?'Editar':'Crear'} conexión ${provider==='mfp'?'MFP':'MT5'}</h2><p class="perps-muted">Solo configuración y lecturas. No abre operaciones.</p><label>Nombre<input name="name" value="${esc(r.name)}" required maxlength="100"></label>${provider==='mfp'?`${(r.verification?.accounts||[]).length?`<label>Cuenta MFP<select name="account_id"><option value="">Seleccionar cuenta</option>${r.verification.accounts.map(a=>`<option value="${esc(a.id||a.account_id)}" ${(a.id||a.account_id)===r.account_id?'selected':''}>${esc(a.name||a.plan_name||a.id||a.account_id)}</option>`).join('')}</select></label>`:'<p class="perps-muted">Guarda y verifica la API desde Actualizar estado; luego configura la cuenta detectada.</p>'}<label>API key oficial<input type="password" name="api_key" autocomplete="new-password" placeholder="${r.key_configured?'Guardada · vacío conserva la clave':'fp_test_… o fp_live_…'}"></label><p class="perps-muted">Crea tu clave en la configuración de API de MFP. Se protege con Windows y no se devuelve al navegador.</p>`:`<button type="button" data-detect>Detectar terminal abierto</button><label>Login esperado<input type="number" name="login" value="${r.login||0}" min="1" required></label><label>Servidor exacto<input name="server" value="${esc(r.server||'')}" required></label>`}<label>Símbolo exacto<input name="symbol" value="${esc(r.symbol)}" list="perps-detected-symbols" required></label><datalist id="perps-detected-symbols"></datalist><p data-form-note role="status" class="pp-note"></p><div class="pp-group-actions"><button type="button" data-cancel>Cancelar</button><button type="submit" class="pp-primary">Guardar conexión</button></div></form>`;
    dialog.dataset.provider=provider;dialog.showModal();
  }
  function payload(record){return {name:record.name,provider:record.provider,account_id:record.account_id||'',login:record.login||0,server:record.server||'',symbol:record.symbol};}
  panel.addEventListener('click',async e=>{
    const b=e.target.closest('button');if(!b||busy||b.disabled)return;const cmd=b.dataset.cmd,r=records.find(r=>r.id===b.dataset.id);
    if(cmd==='new-mfp'||cmd==='new-mt5'){openForm(cmd==='new-mfp'?'mfp':'mt5');return;}
    if(cmd==='edit'){openForm(r.provider,r);return;}
    if(cmd==='copier'){window.openPerpsCopier();return;}
    let selectedAccount='';if(cmd==='account')selectedAccount=panel.querySelector(`[data-account="${r.id}"]`).value;
    busy=true;message=cmd==='verify'?'Verificando conexión real. Esto puede tardar unos segundos…':'Procesando…';render();
    try{
      if(cmd==='verify'){const checked=await api(`connections/${r.id}/verify`,{});message=checked.verification.error||'Conexión lista.';}
      if(cmd==='account'){if(!selectedAccount)throw Error('Selecciona una cuenta de la lista.');await api(`connections/${r.id}/update`,{...payload(r),account_id:selectedAccount});const checked=await api(`connections/${r.id}/verify`,{});message=checked.verification.error||'Cuenta guardada y verificada.';}
      if(cmd==='use'){await api('connections/select',{[r.provider]:r.id});message='Conexión asignada al copiador. Se conservó su modo de ejecución; no se encendió el controlador.';}
      await refresh();
    }catch(e){message=e.message;}finally{busy=false;render();}
  });
  dialog.addEventListener('click',async e=>{
    if(e.target.closest('[data-cancel]')){dialog.close();return;}
    const b=e.target.closest('[data-detect]');if(!b)return;b.disabled=true;const note=dialog.querySelector('[data-form-note]');note.textContent='Detectando MT5…';
    try{const r=await api('connections/mt5/discover',{});if(!r.connected)throw Error(r.error||'Terminal desconectado.');const f=dialog.querySelector('form');f.elements.login.value=r.login;f.elements.server.value=r.server;dialog.querySelector('datalist').innerHTML=r.symbols.map(s=>`<option value="${esc(s)}"></option>`).join('');note.textContent=`Terminal detectado · ${r.demo?'Demo':'Real'} · ${r.currency} · ${r.hedging?'Hedging':'Netting'} · Algo Trading ${r.algo_trading?'habilitado':'deshabilitado'}. Revisa el símbolo y guarda.`;}catch(e){note.textContent=e.message;}finally{b.disabled=false;}
  });
  dialog.addEventListener('submit',async e=>{
    e.preventDefault();const f=e.target,values=new FormData(f),provider=dialog.dataset.provider,note=dialog.querySelector('[data-form-note]'),submit=f.querySelector('[type=submit]');submit.disabled=true;
    try{const old=records.find(r=>r.id===editing),req={...(old?payload(old):{}),provider,name:values.get('name'),symbol:values.get('symbol'),api_key:String(values.get('api_key')||''),login:Number(values.get('login')||0),server:String(values.get('server')||''),account_id:values.has('account_id')?String(values.get('account_id')||''):(old?.account_id||'')};await api(editing?`connections/${editing}/update`:'connections',req);message='Conexión guardada. Pulsa Verificar para comprobarla.';dialog.close();await refresh();}catch(e){note.textContent=e.message;}finally{submit.disabled=false;}
  });
  render();
});

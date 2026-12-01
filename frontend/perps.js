/* Perps uses the same native Stratix components as PropPass and RocketPass. */
document.addEventListener('DOMContentLoaded', () => {
  const esc = escapeWorkspaceText;
  const section = document.createElement('section');
  section.id = 'section-perps'; section.className = 'app-section hidden';
  section.innerHTML = '<div class="pp-app perps-app"></div>';
  document.getElementById('section-engine').before(section);
  const nav = document.querySelector('#app-sidebar nav');
  const category = document.createElement('div'); category.className = 'sidebar-section-label mt-4'; category.textContent = 'Perps';
  const button = document.createElement('button'); button.className = 'sidebar-item'; button.dataset.section = 'perps';
  button.innerHTML = '<span class="sidebar-item-icon">⇄</span><span class="flex-1">Copiador Perps/MT5</span>';
  button.onclick = () => { showSection('perps'); refresh(); }; nav.append(category, button);
  const panel = section.firstElementChild;
  let data = null, tab = 'panel', busy = false, online = false, message = '', lastSeen = '';
  window.openPerpsCopier = () => {showSection('perps');refresh();};
  const money = v => '$' + Number(v || 0).toLocaleString('es-AR', {maximumFractionDigits: 2});
  const numbers = [
    ['account_size_usd','Capital MFP USD'],['challenge_fee_usd','Costo del examen USD'],['spread_pad_usd','Reserva de costos USD'],
    ['eval_target_pct','Objetivo examen %'],['dd_pct','Pérdida máxima %'],['dll_pct','Pérdida diaria %'],['split_pct','Split %'],
    ['cycle_target_pct','Objetivo del ciclo %'],['secured_eval_usd','Adicional examen USD'],['secured_funded_usd','Adicional fondeada USD'],
    ['secured_from_cycle','Aplicar desde ciclo'],['stop_pts','Distancia SL/TP en precio'],['broker_pt_value','USD por punto y lote MT5'],
    ['broker_bonus_pct','Bonus broker %'],['prop_max_leverage','Apalancamiento máximo MFP'],['max_slippage_pts','Desviación MT5 en puntos'],
    ['mt5_magic','Magic exclusivo MT5'],['ema_period','Período EMA'],['autopilot_cooldown_sec','Espera entre entradas (s)'],
    ['max_quote_age_sec','Antigüedad máxima tick MT5 (s)'],['reset_buffer_minutes','Margen del reset NY (min)']
  ];
  async function api(path, body) {
    const controller = new AbortController();
    const timeout = setTimeout(()=>controller.abort(), 45000);
    let response;
    try {response = await fetch('/api/perps/' + path, {method: body === undefined ? 'GET' : 'POST',
      headers: {'Content-Type':'application/json', 'X-Stratix-Perps':'1'}, body: body === undefined ? undefined : JSON.stringify(body), cache:'no-store', signal:controller.signal});} catch(e){throw Error(e.name==='AbortError'?'La solicitud tardó demasiado. Revisa el estado antes de reintentar una ejecución.':e.message);} finally {clearTimeout(timeout);}
    const text=await response.text();let result;try{result=JSON.parse(text);}catch{throw Error('El servidor no devolvió una respuesta válida ('+response.status+').');}
    if (!response.ok) throw Error(typeof result.detail === 'string' ? result.detail : JSON.stringify(result.detail || result));
    return result;
  }
  const field = (key, label, type='text') => `<label>${label}<input name="${key}" type="${type}" ${type === 'number' ? 'step="any"' : ''} value="${esc(data.config[key])}"></label>`;
  const check = (key, label) => `<label class="perps-check"><input type="checkbox" name="${key}" ${data.config[key] ? 'checked' : ''}> ${label}</label>`;
  function configuration() {
    return `<form data-config><section class="pp-connection"><h3>Conexiones y controlador</h3><button type="button" data-action="manage-connections">Crear y gestionar conexiones</button><p class="perps-muted">MT5 debe ejecutarse en el mismo equipo que Stratix. Crea las conexiones en Cuentas Perps, asígnalas al copiador y guarda el plan. La verificación real no envía órdenes.</p><div class="perps-fields">
      <label>Ejecución<select name="mode"><option value="dry_run" ${data.config.mode==='dry_run'?'selected':''}>Simulador · sin órdenes reales</option><option value="live" ${data.config.mode==='live'?'selected':''}>Live · MFP API + MT5</option></select></label>
      <label>Controlador<select name="operation_mode"><option value="manual_mirror" ${data.config.operation_mode==='manual_mirror'?'selected':''}>Copiar entradas manuales MFP → cobertura MT5</option><option value="auto_ema20" ${data.config.operation_mode==='auto_ema20'?'selected':''}>Balanza automática · señal EMA MT5</option></select></label>
      ${field('account_name','Nombre del plan')}${field('mfp_symbol','Símbolo MFP (ej. NAS100)')}${field('mt5_symbol','Símbolo MT5 exacto (ej. USTECm)')}
      <label>Cuenta MFP<select name="mfp_account_id"><option value="">Selecciona una cuenta explícita</option>${data.connections.mfp_accounts.map(a=>`<option value="${esc(a.id)}" ${a.id===data.config.mfp_account_id?'selected':''}>${esc(a.name || a.id)}</option>`).join('')}${data.config.mfp_account_id&&!data.connections.mfp_accounts.some(a=>a.id===data.config.mfp_account_id)?`<option selected value="${esc(data.config.mfp_account_id)}">${esc(data.config.mfp_account_id)}</option>`:''}</select></label>
      ${field('mt5_login','Login MT5 esperado','number')}${field('mt5_server','Servidor MT5 exacto')}
      <label>API key MFP<input name="mfp_api_key" type="password" autocomplete="new-password" placeholder="${data.safety.key_configured?'Guardada · dejar vacío para conservar':'fp_test_… / fp_live_…'}"></label>
      </div><p class="perps-muted">La clave se guarda protegida en Windows y no se devuelve al navegador. Para cargar las cuentas: guarda la clave y verifica conexiones.</p></section>
      <section class="pp-connection"><h3>Plan de balanza</h3><div class="pp-group-actions">${[[5000,36],[10000,76],[25000,190],[50000,396],[100000,720]].map(([size,fee])=>`<button type="button" data-preset="${size}" data-fee="${fee}">${size===100000?'Sandbox ':''}$${size/1000}K</button>`).join('')}</div><p class="perps-muted">Plantillas del copiador original: verifica costos y reglas actuales en tu cuenta.</p><div class="pp-group-actions">${[['NAS100','USTECm',125],['BTC','BTCUSDm',300],['SP500','US500m',30],['ETH','ETHUSDm',25]].map(([source,target,stop])=>`<button type="button" data-symbol="${source}" data-target="${target}" data-stop="${stop}">${source} / ${target}</button>`).join('')}</div><div class="perps-fields">${numbers.map(([k,l])=>field(k,l,'number')).join('')}</div><div class="perps-fields">${check('has_eval','Incluye examen')}${check('mirror_exact_prices','Usar precios SL/TP espejo exactos')}${check('enforce_news_rule','Bloquear ventanas de noticias configuradas')}${check('enforce_weekend_rule','Bloquear cierre semanal')}</div>
      <label>Noticias NY (HH:MM o YYYY-MM-DD HH:MM; separadas por coma)<input name="news_blackout_times_ny" value="${esc(data.config.news_blackout_times_ny.join(', '))}"></label>
      <label>Temporalidad EMA<select name="ema_timeframe">${['M1','M5','M15'].map(v=>`<option ${data.config.ema_timeframe===v?'selected':''}>${v}</option>`).join('')}</select></label>
      <p class="perps-muted">Las ventanas son configuradas por vos; no hay calendario de noticias en tiempo real. Los importes del roadmap son proyecciones y excluyen diferencias de ejecución y costos no configurados.</p>
      <button type="button" data-action="equalize">Auto igualado fondeada</button> <button class="pp-primary" type="submit" ${busy||data.progress.active_pair||data.config.autopilot_enabled?'disabled':''}>Guardar plan</button></section></form>`;
  }
  function render() {
    if (!data) { panel.innerHTML = `<div class="pp-empty"><strong>Copiador Perps/MT5</strong><p role="alert">${esc(message || 'Cargando controlador…')}</p><button data-action="refresh">Reintentar</button></div>`; return; }
    const {config:c, progress:p, next_shot:n, connections:x, safety:s} = data;
    const pair=p.active_pair, enabled=c.autopilot_enabled, disabled=busy||!online;
    const diagnostics=data.diagnostics||{}, realMfp=diagnostics.mfp, realMt5=diagnostics.mt5;
    const realChecks=realMfp?`<section class="pp-connection"><h3>Verificación real · solo lectura</h3><p>MFP: ${esc(realMfp.error || (realMfp.ready_live?'Cuenta lista':'API conectada'))}</p><p>MT5: ${esc(realMt5.error || (realMt5.ready_live?'Cuenta lista':realMt5.connected?'Terminal detectado':'Desconectado'))}</p><small>${esc(new Date(diagnostics.checked_at).toLocaleString('es-AR'))}</small><p class="perps-muted">Esta verificación es independiente del simulador y no enciende el algoritmo.</p><button data-action="manage-connections">Configurar conexiones</button></section>`:'';
    let content='';
    if(tab==='connections') content=configuration();
    else if(tab==='logs') content=`<section class="pp-connection"><h3>Registro del controlador</h3><pre class="pp-log">${esc(data.events.map(e=>`${e.timestamp} · ${e.level} · ${e.message}`).join('\n')||'Sin eventos.')}</pre>${s.journal&&Object.keys(s.journal).length?`<h3>Ejecución pendiente de reconciliación</h3><pre class="pp-log">${esc(JSON.stringify(s.journal,null,2))}</pre>`:''}</section>`;
    else content=`<div class="pp-connection"><div class="perps-title"><h3>Controlador de cobertura</h3><span class="pp-tag ${enabled?'green':''}">${enabled?'ENCENDIDO':'APAGADO'}</span></div><p class="perps-muted">${c.operation_mode==='manual_mirror'?'Abre en MFP y replica la dirección contraria en MT5 con la proporción del plan. Enciende con el mercado MFP seleccionado sin posición.':'Abre ambas patas desde Stratix usando la señal EMA de MT5.'} Apagar pausa nuevas entradas; el par abierto continúa supervisado.</p>
      <div class="pp-chips"><span class="pp-chip">MODO <strong>${c.mode==='dry_run'?'SIMULADOR':'LIVE'}</strong></span><span class="pp-chip">FASE <strong>${esc(n.phase_label)}</strong></span><span class="pp-chip">DÍA <strong>${p.day_num}</strong></span><span class="pp-chip">RESET <strong>${esc(data.clock.next_reset_countdown)}</strong></span></div>
      <div class="pp-group-actions"><button class="pp-primary" data-action="toggle" ${disabled||(!enabled&&(s.fault||!s.worker_running))?'disabled':''}>${enabled?'Apagar entradas':'Encender controlador'}</button><button data-action="manage-connections">Cuentas Perps</button><button data-action="connections" ${disabled?'disabled':''}>Verificar conexiones</button><button data-action="edit">Configurar plan</button><button class="pp-danger" data-action="close" ${disabled||!pair?'disabled':''}>Cerrar par del copiador</button></div></div>
      ${p.pending_action?`<section class="pp-connection"><h3>${esc(p.pending_action.title)}</h3><p>${esc(p.pending_action.message)}</p><button data-action="confirm" ${disabled?'disabled':''}>Confirmar paso realizado</button></section>`:''}
      <article class="pp-group"><div class="pp-group-head"><h3>Par en seguimiento</h3></div><div class="pp-table-wrap"><table class="pp-table"><thead><tr><th>PATA</th><th>CUENTA / ID</th><th>SÍMBOLO</th><th>DIRECCIÓN</th><th>TAMAÑO</th><th>ENTRADA</th><th>SL</th><th>TP</th></tr></thead><tbody>${pair?`<tr><td>MFP</td><td>${esc(pair.prop_position_id||pair.prop_order_ref)}</td><td>${esc(pair.prop_symbol)}</td><td>${esc(pair.prop_side)}</td><td>${esc(pair.prop_size||'Simulado')}</td><td>${pair.prop_entry_price}</td><td>${pair.prop_sl_price}</td><td>${pair.prop_tp_price}</td></tr><tr><td>MT5</td><td>#${pair.mt5_ticket}</td><td>${esc(pair.mt5_symbol)}</td><td>${esc(pair.mt5_side)}</td><td>${pair.mt5_lots} lotes</td><td>${pair.mt5_entry_price}</td><td>${pair.mt5_sl_price}</td><td>${pair.mt5_tp_price}</td></tr>`:'<tr><td colspan="8">Sin par abierto. Configura y verifica las cuentas para empezar.</td></tr>'}</tbody></table></div></article>
      <section class="pp-connection"><h3>Próximo tiro · proyección</h3><div class="pp-chips"><span class="pp-chip">RIESGO MFP <strong>${money(n.prop_risk_usd)}</strong></span><span class="pp-chip">COBERTURA <strong>${n.mt5_lots} lotes · ${money(n.mt5_risk_usd)}</strong></span></div><p class="perps-muted">${esc(n.blocked_reason||'Plan disponible. La ejecución vuelve a validar ambas conexiones.')}</p><div class="pp-group-actions"><button data-action="buy" ${disabled||!n.can_execute?'disabled':''}>MFP Long ⇄ MT5 Short</button><button data-action="sell" ${disabled||!n.can_execute?'disabled':''}>MFP Short ⇄ MT5 Long</button>${c.mode==='dry_run'&&pair?'<button data-action="win">Simular TP MFP</button><button data-action="loss">Simular SL MFP</button>':''}${c.mode==='dry_run'&&p.lost_today_locked?'<button data-action="next-day">Simular nuevo día</button>':''}<button data-action="reset" ${disabled||pair||enabled?'disabled':''}>Reiniciar roadmap</button></div></section>
      <section class="pp-connection"><h3>Roadmap estimado</h3><div class="perps-roadmap">${data.roadmap.nodes.map(v=>`<div class="pp-current"><small>PASO ${v.num}</small><b>${esc(v.name)}</b><span>${money(v.val)}</span></div>`).join('')}</div><p class="perps-muted">Una proyección no garantiza retiros ni recuperación del capital.</p></section>
      <article class="pp-group"><div class="pp-group-head"><h3>Historial del plan</h3></div><div class="pp-table-wrap"><table class="pp-table"><thead><tr><th>FECHA</th><th>FASE</th><th>RESULTADO</th><th>PNL MFP</th><th>PNL MT5</th></tr></thead><tbody>${p.history.slice(0,50).map(h=>`<tr><td>${esc(new Date(h.timestamp).toLocaleString('es-AR'))}</td><td>${esc(h.phase_label)}</td><td>${esc(h.outcome)}</td><td>${money(h.prop_pnl_usd)}</td><td>${money(h.mt5_pnl_usd)}</td></tr>`).join('')||'<tr><td colspan="5">Sin operaciones cerradas.</td></tr>'}</tbody></table></div></article>`;
    panel.innerHTML=`<header class="pp-head"><div class="pp-brand"><span class="pp-mark">⇄</span><div><b>Copiador Perps/MT5</b><small>PERPS · STRATIX</small></div></div><nav class="pp-tabs">${[['panel','Panel'],['connections','Conexiones y plan'],['logs','Registro']].map(([v,l])=>`<button data-tab="${v}" class="${tab===v?'active':''}">${l}</button>`).join('')}</nav><span class="pp-sim">${c.mode==='dry_run'?'SIMULADOR':'LIVE · MT5 REAL'}</span></header>
      <div class="perps-status" role="status"><span class="${online&&x.mfp_connected?'pp-positive':'pp-negative'}">● MFP ${online?(x.mfp_connected?esc(x.mfp_account):'sin conexión'):'sin verificar'}</span><span class="${online&&x.mt5_connected?'pp-positive':'pp-negative'}">● MT5 ${online?(x.mt5_connected?esc(x.mt5_account):'sin conexión'):'sin verificar'}</span><span>${online?'Web conectada · '+esc(lastSeen):'Web sin conexión · controles bloqueados'}</span></div>
      <div class="pp-layout"><main class="pp-main"><p class="pp-note" role="status">${esc(message)}</p>${s.fault?`<p class="perps-fault" role="alert">${esc(s.fault)}${pair?' Puedes reintentar cerrar el par.':' Revisa el registro y reconcilia las órdenes antes de continuar.'}</p><button data-action="reconcile">Verificar reconciliación</button>`:''}${realChecks}${content}</main><aside class="pp-aside"><section class="pp-stat"><h4>Resumen de balanza</h4><div class="pp-profit"><b>${money(p.total_mt5_pnl_usd)}</b><small>PNL MT5 ${c.mode==='dry_run'?'SIMULADO':'CONFIRMADO'}</small></div><div class="pp-stat-row"><span>Pendiente del plan</span><b>${money(p.pending_debt_usd)}</b></div><div class="pp-stat-row"><span>Retiros confirmados</span><b>${money(p.total_payouts_usd)}</b></div><div class="pp-stat-row"><span>PnL fase MFP</span><b>${money(p.phase_pnl_usd)}</b></div></section><section class="pp-stat"><h4>Conexiones</h4><p>MFP ${esc(x.mfp_error||'Sin errores reportados')}</p><p>MT5 ${esc(x.mt5_error||'Sin errores reportados')}</p><p class="perps-muted">Última verificación: ${esc(s.checked_at?new Date(s.checked_at).toLocaleTimeString('es-AR'):'pendiente')}</p><button data-action="connections" ${disabled?'disabled':''}>Verificar ahora</button></section><section class="pp-stat"><h4>Señal del controlador</h4><div class="pp-stat-row"><span>EMA ${c.ema_period} · ${esc(c.ema_timeframe)}</span><b>${esc(data.ema_info.signal||'—')}</b></div><p class="perps-muted">${esc(data.ema_info.source||'Sin datos')}</p><p>Al cambiar tamaño o dirección de la posición MFP, el controlador se pausa para reconciliar. Las protecciones MT5 continúan en el broker.</p></section></aside></div><footer class="pp-footer"><span>Perps · MyFundedPerps → MT5 · cobertura inversa</span><span>${esc(data.clock.ny_time_str)} · ${enabled?'Entradas activas':'Entradas pausadas'}</span></footer>`;
  }
  async function refresh() {
    if (busy) return;
    try {data=await api('state');online=true;lastSeen=new Date().toLocaleTimeString('es-AR');}
    catch(e){online=false;message=e.message;}
    render();
  }
  async function act(path, body={}) {
    busy=true;message=path==='connections/refresh'?'Verificando MFP y el terminal MT5 reales…':'Procesando solicitud…';render();
    try {data=await api(path,body);online=true;message=path==='connections/refresh'?'Verificación real completada. Revisa el diagnóstico de cada plataforma.':path==='autopilot/toggle'?(data.config.autopilot_enabled?(data.config.operation_mode==='manual_mirror'?'Copiador encendido: esperando una entrada manual. En simulador usa los botones Long/Short.':'Algoritmo encendido. La señal EMA controla las nuevas entradas.'):'Entradas apagadas.'):'Cambios aplicados.';lastSeen=new Date().toLocaleTimeString('es-AR');}
    catch(e){message=e.message;try{data=await api('state');}catch{online=false;}}
    finally {busy=false;render();}
  }
  panel.addEventListener('click', async e => {
    const b=e.target.closest('button');if(!b||busy||b.disabled)return;
    if(b.dataset.tab){tab=b.dataset.tab;render();return;}
    const form=panel.querySelector('[data-config]');
    if(b.dataset.preset&&form){
      for(const [k,v] of Object.entries({account_size_usd:b.dataset.preset,challenge_fee_usd:b.dataset.fee,account_name:'MyFundedPerps $'+Number(b.dataset.preset)/1000+'K',eval_target_pct:10,dd_pct:5,dll_pct:3,split_pct:80,cycle_target_pct:5}))form.elements[k].value=v;
      return;
    }
    if(b.dataset.symbol&&form){for(const [k,v] of Object.entries({mfp_symbol:b.dataset.symbol,mt5_symbol:b.dataset.target,stop_pts:b.dataset.stop}))form.elements[k].value=v;return;}
    const action=b.dataset.action;
    if(action==='equalize'&&form){
      try{const rm=await api('preview',readConfig(form));form.elements.secured_funded_usd.value=rm.auto_funded_val;panel.querySelector('.pp-note').textContent='Auto igualado calculado con este formulario. Guarda para aplicar.';}catch(e){panel.querySelector('.pp-note').textContent=e.message;}return;
    }
    if(action==='manage-connections'){window.openPerpsConnections?.();return;}
    if(action==='edit'){tab='connections';render();return;}
    if(action==='refresh')return refresh();
    if(action==='next-day')return act('next-day');
    if(action==='connections')return act('connections/refresh');
    if(action==='reconcile')return act('reconcile');
    if(action==='toggle'){
      if(!data.config.autopilot_enabled&&data.config.mode==='live'&&!confirm('Encender el controlador puede enviar órdenes reales en MT5. ¿Continuar con las cuentas y el plan configurados?'))return;
      return act('autopilot/toggle',{enabled:!data.config.autopilot_enabled});
    }
    if(action==='buy'||action==='sell'){
      if(data.config.mode==='live'&&!confirm('Se abrirá una operación MFP y su cobertura real MT5. ¿Ejecutar?'))return;
      return act('execute',{prop_side:action==='buy'?'buy':'sell'});
    }
    if(action==='close'&&confirm('Cerrar únicamente las dos posiciones de este par del copiador?'))return act('settle');
    if(action==='reset'&&confirm('Reiniciar el roadmap y su historial local?'))return act('reset');
    if(action==='confirm')return act('confirm-action');
    if(action==='win'||action==='loss')return act('simulate/'+(action==='win'?'prop_win':'prop_loss'));
  });
  function readConfig(f){
    const fd=new FormData(f), cfg={...data.config,autopilot_enabled:false};
    for(const [k,v] of fd)cfg[k]=v;
    for(const [k] of numbers)cfg[k]=Number(fd.get(k));cfg.mt5_login=Number(fd.get('mt5_login'));
    for(const k of ['has_eval','mirror_exact_prices','enforce_news_rule','enforce_weekend_rule'])cfg[k]=f.elements[k].checked;
    cfg.news_blackout_times_ny=String(fd.get('news_blackout_times_ny')).split(',').map(v=>v.trim()).filter(Boolean);
    return cfg;
  }
  panel.addEventListener('submit',e=>{
    if(!e.target.matches('[data-config]'))return;e.preventDefault();if(busy)return;act('config',readConfig(e.target));
  });
  render();
  setInterval(()=>{if(!section.classList.contains('hidden')&&tab!=='connections'&&!busy)refresh();},3000);
});

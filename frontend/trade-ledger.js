/* Full trade history, loaded in pages. Old samples and recalculations stay explicitly labelled. */
(() => {
  const esc=v=>String(v??'—').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  window.TradeLedger={mount(container,{url,csvUrl,replayUrl}){
    const token=Symbol();container._ledgerToken=token;let offset=0,current=null,replay=null;
    container.innerHTML=`<div class="trade-ledger-tools"><strong>Historial de operaciones</strong><span data-count role="status"></span><button class="btn-secondary" data-first>Primera</button><button class="btn-secondary" data-prev>Anterior</button><button class="btn-secondary" data-next>Siguiente</button><button class="btn-secondary" data-last>Última</button><a class="btn-secondary" data-csv>Descargar CSV completo</a><button class="btn-secondary" data-replay hidden>Reconstruir backtest antiguo</button></div><p data-context class="trade-ledger-context"></p><p data-error role="alert"></p><details><summary>Reglas, fuente y costes del cálculo</summary><pre class="trade-ledger-audit" data-audit></pre></details><div class="trade-ledger-scroll"><table class="trade-ledger-table"><thead><tr>${['#','Tipo','Vela señal','Vela entrada','Precio entrada','Vela salida','Precio salida','Lotes (modelo)','PnL USD','Pips','Barras','Motivo salida','Señal verificada'].map(t=>`<th>${t}</th>`).join('')}</tr></thead><tbody></tbody></table></div>`;
    const $=s=>container.querySelector(s);
    async function load(){
      $('[data-error]').textContent='';for(const selector of ['[data-first]','[data-prev]','[data-next]','[data-last]'])$(selector).disabled=true;
      try{
        const response=replay?null:await fetch(`${url}?offset=${offset}&limit=100`,{credentials:'same-origin'});
        if(response&&!response.ok)throw Error('No se pudo cargar el historial completo.');
        const value=replay?{...replay,trades:replay.trades.slice(offset,offset+100)}:await response.json();
        if(container._ledgerToken!==token)return;current=value;
        $('[data-count]').textContent=`${value.total?offset+1:0}–${offset+value.trades.length} de ${value.total} conservadas · ${value.expected??'no registrado'} en este cálculo${value.origin==='recalculated'?` · Original: ${value.original_count??'no registrado'}`:''} · ${value.origin==='recalculated'?'RECALCULADO':value.complete?'Original completo':'MUESTRA INCOMPLETA'}`;
        const a=value.audit||{},d=a.data||{},settings=a.backtest_settings||{};$('[data-audit]').textContent=JSON.stringify({strategy:value.strategy,audit:a},null,2);
        $('[data-context]').textContent=['Backtest principal: no suma simulaciones de Walk Forward, Monte Carlo, Multiverso ni holdout.',(a.execution_model_version||0)<2?'Cálculo anterior a la corrección del simulador: requiere retest; no uses sus métricas como resultado actualizado.':'Métricas diarias sobre equity completo; gráfico resumido con extremos por tramo.',value.warning,value.origin==='recalculated'&&!value.original_settings_known?'Los costes originales no estaban registrados: esta reconstrucción usa valores predeterminados.':'',`Zona horaria: ${d.timezone||'no registrada'}. Se identifica la vela, no el instante exacto de ejecución intravela.`,d.first_bar?`Datos: ${d.source} · ${d.first_bar} → ${d.last_bar} · ${d.bars} velas.`:'Procedencia del backtest antiguo no registrada.',settings.modeling_mode?`Modelo: ${settings.modeling_mode}. Spread: ${settings.custom_spread_pips??'predeterminado de la fuente'}. Comisión/lote: ${settings.commission_per_lot}. Deslizamiento: ${settings.custom_slippage_pips} pips.`:'',a.execution_verified_in_broker===false?'Este historial verifica la simulación; no acredita ejecuciones reales en un bróker.':''].filter(Boolean).join(' ');
        $('tbody').innerHTML=value.trades.map(t=>`<tr>${['trade_num','direction','signal_bar_time','entry_time','entry_price','exit_time','exit_price','size_lots','pnl_usd','pips','bars_held','exit_reason'].map(k=>`<td>${esc(t[k])}</td>`).join('')}<td>${t.entry_signal_verified===true?'Sí':t.entry_signal_verified===false?'NO':'No registrada'}</td></tr>`).join('')||'<tr><td colspan="13">Sin operaciones conservadas.</td></tr>';
        $('[data-first]').disabled=$('[data-prev]').disabled=offset===0;$('[data-last]').disabled=$('[data-next]').disabled=offset+100>=value.total;
        $('[data-replay]').hidden=value.complete||!replayUrl||!!replay;
        $('[data-csv]').hidden=!value.complete;
        $('[data-csv]').textContent=replay?'Descargar CSV recalculado':'Descargar CSV completo';
        $('[data-csv]').href=csvUrl;
      }catch(error){if(container._ledgerToken===token)$('[data-error]').textContent=error.message;}
    }
    $('[data-first]').onclick=()=>{offset=0;load();};
    $('[data-last]').onclick=()=>{offset=Math.max(0,Math.floor((current.total-1)/100)*100);load();};
    $('[data-prev]').onclick=()=>{offset=Math.max(0,offset-100);load();};
    $('[data-next]').onclick=()=>{offset+=100;load();};
    $('[data-replay]').onclick=async()=>{
      $('[data-replay]').disabled=true;$('[data-error]').textContent='';
      try{const response=await fetch(replayUrl,{method:'POST'});const value=await response.json();if(!response.ok)throw Error(value.detail||'No se pudo reconstruir.');if(container._ledgerToken!==token)return;replay=value;offset=0;await load();}
      catch(error){$('[data-error]').textContent=error.message;}finally{$('[data-replay]').disabled=false;}
    };
    $('[data-csv]').onclick=event=>{
      if(!replay)return;event.preventDefault();
      const fields=['trade_num','symbol','direction','signal_bar_time','entry_time','entry_price','exit_time','exit_price','size_lots','pnl_usd','exit_reason','bars_held'];
      const quote=v=>'"'+String(v??'').replace(/"/g,'""')+'"';
      const text='\ufeff'+[fields,...replay.trades.map(t=>fields.map(k=>t[k]))].map(row=>row.map(quote).join(',')).join('\r\n');
      const link=document.createElement('a');link.href=URL.createObjectURL(new Blob([text],{type:'text/csv;charset=utf-8'}));link.download='operaciones-recalculadas.csv';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
    };
    load();
  }};
})();

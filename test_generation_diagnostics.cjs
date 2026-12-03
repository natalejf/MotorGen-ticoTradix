const {test}=require('node:test');
const assert=require('node:assert/strict');
const {JSDOM}=require('jsdom');
const fs=require('node:fs');
test('rejected trial stays separate from approvals and diagnostics clear on reset',()=>{
  const source=fs.readFileSync('frontend/app.js','utf8');
  const fn=source.slice(source.indexOf('function renderCounters('),source.indexOf('function renderActivityLogs('));
  const ids=[...fn.matchAll(/getElementById\('([^']+)'\)/g)].map(m=>m[1]);
  const dom=new JSDOM(ids.map(id=>`<div id="${id}"></div>`).join(''),{runScripts:'outside-only'});
  const w=dom.window;w.eval(fn);
  w.renderCounters({tested_count:511,no_trade_count:95,candidates_count:0,rejection_counts:{Sharpe:511,DSR:511},
    classification:{min_sharpe:.6,min_profit_factor:1.2,min_dsr:.5},
    best_tested_candidate:{name:'<img src=x onerror=alert(1)>',symbol:'EURUSD',timeframe:'4h',metrics:{sharpe_ratio:.5,profit_factor:1.3,dsr:.6,total_trades:90},failed_filters:['Sharpe']}});
  const doc=w.document;
  assert.match(doc.getElementById('engine-search-progress').textContent,/416 con operaciones/);
  assert.equal(doc.getElementById('results-count-badge').textContent,'0 Algoritmos Aprobados');
  assert.match(doc.getElementById('engine-nearest-trial').textContent,/Incumple: Sharpe/);
  assert.equal(doc.getElementById('engine-nearest-trial').querySelector('img'),null);
  assert.equal(doc.getElementById('engine-filter-rejections').children.length,2);
  w.renderCounters({tested_count:0});
  assert.equal(doc.getElementById('engine-nearest-trial').textContent,'');
  assert.equal(doc.getElementById('engine-filter-rejections').children.length,0);
  dom.window.close();
});

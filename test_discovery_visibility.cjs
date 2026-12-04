const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const {JSDOM}=require('jsdom');
test('results show approvals only, including stale sessions and robustness filters',()=>{
  const source=fs.readFileSync('frontend/app.js','utf8');
  const start=source.indexOf('function renderCandidates()');
  const end=source.indexOf('// CANDIDATE DETAIL MODAL',start);
  const dom=new JSDOM('<div id="candidates-grid"></div>',{runScripts:'outside-only'});
  const w=dom.window;
  const workspace=fs.readFileSync('frontend/workspace.js','utf8');
  w.eval(workspace.slice(0,workspace.indexOf('window.explorationConfigError')));
  const make=(id,passed)=>({strategy:{id,name:id,symbol:'NASDAQ',timeframe:'1h',direction:'BOTH',exit_mode:'ATR_CLASSIC',entry_order_type:'MARKET',buy_conditions:[],sell_conditions:[]},
    metrics:{initial_capital:10000,total_return_usd:300,total_return_pct:3,sharpe_ratio:.8,profit_factor:1.4,win_rate_pct:50,max_drawdown_pct:5,total_trades:60,tn_score:40,dsr:passed?.8:.1},
    sparkline:[10000,10100,10300],passed_filters:passed,rules_desc:{},indicators_used:['EMA']});
  w.state={candidates:[make('research',false),make('approved',true)]};
  let opened='';w.openCandidateModal=id=>opened=id;
  w.eval(source.slice(start,end));w.renderCandidates();
  const doc=w.document;
  assert.equal(doc.querySelectorAll('.candidate-card').length,1);
  assert.equal(doc.querySelector('.candidate-card').dataset.id,'approved');
  doc.querySelector('.btn-card-action').click();assert.equal(opened,'approved');
  assert.equal(doc.querySelector('[data-id=research]'),null);
  w.state.filterWfOnly=true;w.renderCandidates();
  assert.equal(doc.querySelectorAll('.candidate-card').length,0);
  assert.equal(w.state.filterWfOnly,true);
  w.state.candidates[1].validation={walk_forward:{passed:true}};w.renderCandidates();
  assert.equal(doc.querySelectorAll('.candidate-card').length,1);
  w.state.filterWfOnly=false;w.state.candidates=[make('research',false)];w.renderCandidates();
  assert.equal(doc.querySelectorAll('.candidate-card').length,0);
  assert.match(doc.getElementById('candidates-grid').textContent,/Diagnóstico de búsqueda y filtros/);
  assert.equal(doc.querySelector('button'),null);
  const fallback=make('exception',true);fallback.dsr_fallback=true;fallback.discovery_status='DSR_FALLBACK';fallback.metrics.dsr=.1;
  w.state.candidates=[fallback];w.renderCandidates();
  assert.equal(doc.querySelectorAll('.candidate-card').length,1);
  assert.match(doc.querySelector('.candidate-card').textContent,/DSR no superado/);
  assert.match(doc.querySelector('.discovery-warning').textContent,/ningún candidato supera DSR/);
  assert.doesNotMatch(doc.querySelector('.candidate-card').textContent,/Clasificación superada/);
  assert.doesNotMatch(fs.readFileSync('frontend/index.html','utf8'),/select-candidate-state/);
  dom.window.close();
});

test('polling requests only the approved API list',async()=>{
  const source=fs.readFileSync('frontend/app.js','utf8');
  const fn=source.slice(source.indexOf('async function fetchCandidates()'),source.indexOf('function changeCandidatesSort'));
  const dom=new JSDOM('',{runScripts:'outside-only'});const w=dom.window;
  let url;let rendered=false;w.state={};w.renderCandidates=()=>rendered=true;
  w.fetch=async request=>{url=request;return {json:async()=>[]};};
  w.eval(fn);await w.fetchCandidates();assert.equal(url,'/api/candidates');assert.equal(rendered,true);
  dom.window.close();
});

const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const {JSDOM}=require('jsdom');
test('real card renderer shows research analysis without enabling approval actions',()=>{
  const source=fs.readFileSync('frontend/app.js','utf8');
  const start=source.indexOf('function renderCandidates()');
  const end=source.indexOf('// CANDIDATE DETAIL MODAL',start);
  const dom=new JSDOM('<input type="checkbox" id="filter-wf"><input type="checkbox" id="filter-mv"><select id="select-candidate-state"><option value="all">Todos</option><option value="approved">Aprobados</option><option value="research">Estudio</option></select><div id="candidates-grid"></div>',{runScripts:'outside-only'});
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
  assert.equal(doc.querySelectorAll('.candidate-card').length,2);
  const research=doc.querySelector('[data-id=research]');
  assert.match(research.textContent,/En estudio · DSR sin superar/);
  assert.equal(research.querySelector('button[disabled]').disabled,true);
  research.querySelector('.btn-card-action').click();assert.equal(opened,'research');
  doc.getElementById('select-candidate-state').value='approved';w.renderCandidates();
  assert.equal(doc.querySelectorAll('.candidate-card').length,1);
  assert.equal(doc.querySelector('.candidate-card').dataset.id,'approved');
  doc.getElementById('select-candidate-state').value='research';w.renderCandidates();
  assert.equal(doc.querySelector('.candidate-card').dataset.id,'research');
  w.state.filterWfOnly=true;doc.getElementById('filter-wf').checked=true;w.renderCandidates();
  assert.equal(doc.querySelectorAll('.candidate-card').length,0);
  w.showResearchCandidates();
  assert.equal(doc.querySelector('.candidate-card').dataset.id,'research');
  assert.equal(doc.getElementById('filter-wf').checked,false);
  dom.window.close();
});

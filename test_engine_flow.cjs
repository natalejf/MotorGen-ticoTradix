const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const {JSDOM}=require('jsdom');

test('actual layout separates discovery and optional validators without losing controls',async()=>{
  const dom=new JSDOM(fs.readFileSync('frontend/index.html','utf8'),{runScripts:'outside-only'});
  const w=dom.window,d=w.document;w.state={};
  w.eval(fs.readFileSync('frontend/engine-flow.js','utf8'));
  await new Promise(resolve=>d.addEventListener('DOMContentLoaded',resolve,{once:true}));
  assert.equal(d.querySelectorAll('#panel-validation').length,1);
  assert.equal(d.getElementById('check-validate-during').checked,false);
  assert.equal(d.getElementById('validators-box').hidden,true);
  assert.equal(d.getElementById('select-dsr-policy').value,'fallback');
  d.getElementById('select-dsr-policy').value='off';
  d.getElementById('select-dsr-policy').dispatchEvent(new w.Event('change'));
  assert.equal(d.getElementById('input-min-dsr').disabled,true);
  assert.equal(d.getElementById('select-validation-kind').value,'monte_carlo');
  assert.equal(d.querySelectorAll('.engine-tools button').length,3);
  d.querySelector('[data-tab=validation]').click();
  assert.equal(w.state.activeTab,'validation');
  assert.equal(d.getElementById('panel-validation').classList.contains('hidden'),false);
  assert.equal(d.getElementById('panel-config').classList.contains('hidden'),true);
  assert.equal(d.querySelectorAll('[id=input-parallel-workers]').length,1);
  assert.equal(d.querySelectorAll('[id=select-modeling-mode]').length,1);
  assert.equal(d.querySelectorAll('[aria-label="Filtrar por validación"]').length,1);
  dom.window.close();
});

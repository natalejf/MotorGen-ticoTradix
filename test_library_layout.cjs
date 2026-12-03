const {test}=require('node:test');
const assert=require('node:assert/strict');
const {JSDOM}=require('jsdom');
const fs=require('node:fs');
test('layout persists density, sorts folders, cancels and renames without saving a strategy',async()=>{
  const dom=new JSDOM(`<div id="candidates-grid"></div><div id="saved-folders-grid">
    <div><span title="Zulu">Zulu</span><span>2 algos</span><footer></footer></div>
    <div><span title="Alpha">Alpha</span><span>5 algos</span><footer></footer></div>
  </div>`,{url:'http://localhost',runScripts:'outside-only'});
  const w=dom.window;
  w.state={savedBatchFilter:'Alpha'};
  let requests=[], refreshed=0;
  w.prompt=()=>null;w.alert=message=>{throw Error(message)};
  w.fetch=async(url,options)=>{requests.push({url,options});return {ok:true,json:async()=>({folder:'Renamed'})}};
  w.loadStrategyFolders=async()=>{refreshed++};
  w.eval(fs.readFileSync('frontend/library-layout.js','utf8'));
  w.document.dispatchEvent(new w.Event('DOMContentLoaded'));
  const grid=w.document.getElementById('candidates-grid');
  const columns=grid.previousElementSibling.querySelector('select');
  columns.value='6';columns.dispatchEvent(new w.Event('change'));
  assert.equal(grid.style.getPropertyValue('--library-columns'),'6');
  assert.equal(w.localStorage.getItem('stratix-columns-candidates-grid'),'6');
  const folders=w.document.getElementById('saved-folders-grid');
  assert.equal(folders.firstElementChild.querySelector('span').title,'Alpha');
  const order=folders.previousElementSibling.querySelectorAll('select')[1];
  order.value='reverse';order.dispatchEvent(new w.Event('change'));
  assert.equal(folders.firstElementChild.querySelector('span').title,'Zulu');
  order.value='count';order.dispatchEvent(new w.Event('change'));
  assert.equal(folders.firstElementChild.querySelector('span').title,'Alpha');
  const rename=folders.firstElementChild.querySelector('[data-edit-folder]');
  await rename.onclick();assert.equal(requests.length,0);
  w.prompt=()=> 'Renamed';await rename.onclick();
  assert.equal(requests.length,1);
  assert.equal(requests[0].url,'/api/library-folder/strategy/Alpha');
  assert.equal(w.state.savedBatchFilter,'Renamed');assert.equal(refreshed,1);
  dom.window.close();
});

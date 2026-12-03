const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
require('./frontend/random-mix.js');
const catalog={};
for(let family=0;family<7;family++)for(let i=0;i<4;i++)catalog[`F${family}_${i}`]={family:String(family)};
let seed=41;
const rng=()=>{seed=(Math.imul(seed,1664525)+1013904223)>>>0;return seed/4294967296;};

test('broad mixes pick one or two indicators from every family and retain every choice',()=>{
  const seen=new Set(),entries=new Set(),exits=new Set(),counts=new Set();
  for(let i=0;i<1000;i++){
    const selected=StratixMix.indicators(catalog,rng),orders=StratixMix.orders(rng);
    assert(selected.length>=7 && selected.length<=14);
    assert.equal(new Set(selected).size,selected.length);
    const byFamily={};selected.forEach(key=>byFamily[catalog[key].family]=(byFamily[catalog[key].family]||0)+1);
    assert.equal(Object.keys(byFamily).length,7);assert(Object.values(byFamily).every(count=>count>=1&&count<=2));
    assert(orders.entries.includes('entry-market'));
    assert(orders.exits.includes('exit-atr') && orders.exits.includes('exit-swing'));
    selected.forEach(key=>seen.add(key));orders.entries.forEach(key=>entries.add(key));orders.exits.forEach(key=>exits.add(key));counts.add(selected.length);
  }
  assert.equal(seen.size,28);assert.equal(entries.size,3);assert.equal(exits.size,9);
  assert(counts.size>1);
});

test('mixing the panel does not overwrite the user per-algorithm limits',()=>{
  const source=fs.readFileSync('frontend/app.js','utf8');
  const fields={'input-min-indicators':{value:'4'},'input-max-indicators':{value:'5'}};
  const state={enabledIndicators:{}};
  const context=vm.createContext({ALL_28_INDICATORS_CONFIG:catalog,StratixMix,state,updateCombinationsCounter(){},document:{getElementById:id=>fields[id]||null}});
  vm.runInContext(source.slice(source.indexOf('function selectRandomIndicators()'),source.indexOf('function applyBalancedClassification()')),context);
  vm.runInContext('selectRandomIndicators()',context);
  assert.equal(fields['input-min-indicators'].value,'4');assert.equal(fields['input-max-indicators'].value,'5');
  assert(Object.values(state.enabledIndicators).filter(Boolean).length>=7);
});

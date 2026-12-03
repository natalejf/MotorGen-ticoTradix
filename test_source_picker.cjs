const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const c={window:{}};vm.createContext(c);vm.runInContext(fs.readFileSync('frontend/source-picker.js','utf8'),c);
const filter=c.window.StratixSourcePicker.filter;
const records=[{id:'gold-1',name:'Tendencia rápida',symbol:'XAUUSD',timeframe:'15m',folder:'Oro'},{id:'eur-2',name:'Reversión',symbol:'EURUSD',timeframe:'4h',folder:'Forex'},{id:'p',name:'Portfolio'}];
test('search combines name, id, instrument and timeframe without accent sensitivity',()=>{
 assert.equal(filter(records,'rapida XAUUSD 15m')[0].id,'gold-1');
 assert.equal(filter(records,'eur-2')[0].id,'eur-2');
 assert.equal(filter(records,'reversion')[0].id,'eur-2');
});
test('folder selection preserves actual library folders including General',()=>{
 assert.equal(filter(records,'','Oro').length,1);
 assert.equal(filter(records,'EURUSD','Oro').length,0);
 assert.equal(filter(records,'','General')[0].id,'p');
});

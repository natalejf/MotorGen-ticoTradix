const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const context=vm.createContext({window:{},document:{addEventListener(){}}});
const declaration=fs.readFileSync('frontend/app.js','utf8').match(/^const TIMEFRAMES = .+;$/m)[0];
vm.runInContext(declaration,context);
vm.runInContext(fs.readFileSync('frontend/workspace.js','utf8'),context);
const valid={symbols:['XAUUSD'],timeframes:['15m'],enabled_indicators:['RSI','EMA'],min_indicators_per_strategy:2,max_indicators_per_strategy:5};

test('the actual start validator accepts every offered timeframe for gold and EURUSD',()=>{
  for(const symbol of ['XAUUSD','EURUSD'])for(const tf of ['15m','30m','1h','4h','1d']){
    assert.equal(context.window.explorationConfigError({...valid,symbols:[symbol],timeframe:tf,timeframes:[tf]}),'');
  }
  assert.equal(context.window.explorationConfigError({...valid,timeframes:['15m','1h']}),'');
});

test('missing or unsupported timeframes are still rejected',()=>{
  for(const timeframes of [[],['5m'],['15m','invalid']]){
    assert.match(context.window.explorationConfigError({...valid,timeframes}),/temporalidad/);
  }
});

test('one indicator type can supply several distinct parameter instances',()=>{
  assert.equal(context.window.explorationConfigError({...valid,enabled_indicators:['ATR'],min_indicators_per_strategy:4,max_indicators_per_strategy:5}),'');
});

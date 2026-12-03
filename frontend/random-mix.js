/* Broad indicator pool; per-algorithm instance limits belong to the generator. */
(function(root){
  function shuffle(values,rng=Math.random){
    const result=[...values];
    for(let i=result.length-1;i>0;i--){const j=Math.floor(rng()*(i+1));[result[i],result[j]]=[result[j],result[i]];}
    return result;
  }
  function indicators(catalog,rng=Math.random){
    const families={};
    for(const [key,meta] of Object.entries(catalog))(families[meta.family]??=[]).push(key);
    return shuffle(Object.values(families),rng).flatMap(keys=>shuffle(keys,rng).slice(0,Math.min(keys.length,1+Math.floor(rng()*2))));
  }
  function orders(rng=Math.random){
    return {entries:['entry-market',...['entry-limit','entry-stop'].filter(()=>rng()<0.5)],
      exits:['exit-atr','exit-swing',...['exit-pips','exit-pct','exit-trailing','exit-breakeven','exit-time','exit-partial','exit-atr-smooth'].filter(()=>rng()<0.5)]};
  }
  root.StratixMix={shuffle,indicators,orders};
})(typeof window==='undefined'?globalThis:window);

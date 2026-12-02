/* Compact random sampling without the bias of Array.sort(Math.random). */
(function(root){
  function shuffle(values,rng=Math.random){
    const result=[...values];
    for(let i=result.length-1;i>0;i--){const j=Math.floor(rng()*(i+1));[result[i],result[j]]=[result[j],result[i]];}
    return result;
  }
  function indicators(catalog,rng=Math.random){
    const families={};
    for(const [key,meta] of Object.entries(catalog))(families[meta.family]??=[]).push(key);
    const groups=shuffle(Object.values(families),rng);
    const count=Math.min(Object.keys(catalog).length,2+Math.floor(rng()*4));
    const selected=groups.slice(0,count).map(keys=>keys[Math.floor(rng()*keys.length)]);
    const remaining=shuffle(Object.keys(catalog).filter(key=>!selected.includes(key)),rng);
    while(selected.length<count)selected.push(remaining.shift());
    return selected;
  }
  function orders(rng=Math.random){
    return {entries:['entry-market',...['entry-limit','entry-stop'].filter(()=>rng()<0.5)],
      exits:['exit-atr','exit-swing',...['exit-pips','exit-pct','exit-trailing','exit-breakeven','exit-time','exit-partial','exit-atr-smooth'].filter(()=>rng()<0.5)]};
  }
  root.StratixMix={shuffle,indicators,orders};
})(typeof window==='undefined'?globalThis:window);

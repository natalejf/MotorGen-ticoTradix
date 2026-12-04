"""Isolated production-engine experiments; never imports API or touches accounts."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import json,random,time,copy
from collections import Counter
import numpy as np
from backend.genetic_engine import GeneticEngine
from backend.exploration_config import ExplorationConfigRequest
from backend.exploration_policy import normalize_config

OUT=Path(__file__).parent/'approval_investigation_2026-12-03'
OUT.mkdir(exist_ok=True)

def run(name,symbols,timeframes,mode,seed,overrides=None):
    random.seed(seed);np.random.seed(seed)
    config=normalize_config(ExplorationConfigRequest(**dict(symbols=symbols,timeframes=timeframes,
        start_date='2016-12-03',end_date='2026-12-02',search_mode=mode,infinite_mode=False,
        generations=35,population_size=48,num_combinations=1680,max_candidates=20,
        enabled_indicators=['EMA','SMA','RSI','MACD','ATR','ADX','BOLLINGER','CCI','STOCHASTIC'],
        validate_during_exploration=False,parallel_workers=0,averaging_config={'enabled':False})).model_dump())
    config.update(overrides or {})
    engine=GeneticEngine();rows={};classify=engine._classify
    def observe(m,cfg,sharpes,returns):
        result=classify(m,cfg,sharpes,returns)
        # Retain final classification of each distinct metric/return signature.
        key=tuple(m.get(k) for k in ('sharpe_ratio','total_trades','total_return_usd','profit_factor','max_drawdown_pct'))
        rows[key]=dict(metrics=copy.deepcopy(m),variance=float(np.var(sharpes)),trials=len(sharpes))
        return result
    engine._classify=observe
    started=time.monotonic();engine.start_exploration(config)
    while engine._thread.is_alive():
        engine._thread.join(20)
        s=engine.get_status()
        print(name,json.dumps({k:s.get(k) for k in ('tested_count','candidates_count','research_count','unique_tested_count')}),flush=True)
    state=engine.get_status();records=list(rows.values())
    failures=Counter(f for row in records for f in row['metrics']['filter_failures'])
    sensitivity={}
    for threshold in (0,.1,.25,.5,.75,.95):
        sensitivity[str(threshold)]=sum(all(f=='DSR' for f in r['metrics']['filter_failures']) and r['metrics']['dsr']>=threshold for r in records)
    result=dict(name=name,seconds=round(time.monotonic()-started,1),config=config,status=state,
        distinct_metric_records=len(records),failure_counts=dict(failures),dsr_threshold_sensitivity=sensitivity,
        sensitivity_scope='observed classifications at their recorded trial budget; not final approvals',
        retained=[{k:c[k] for k in ('strategy','metrics','audit','passed_filters')} for c in engine.get_candidates(True)],
        best=sorted(records,key=lambda r:(-len([f for f in r['metrics']['filter_failures'] if f!='DSR']),r['metrics']['dsr'],r['metrics']['sharpe_ratio']),reverse=True)[:30])
    (OUT/f'{name}.json').write_text(json.dumps(result,indent=2,default=str),encoding='utf-8')
    print('COMPLETE',name,json.dumps(dict(tested=state['tested_count'],approved=state['candidates_count'],failures=dict(failures),sensitivity=sensitivity)),flush=True)

if __name__=='__main__':
    experiments=[('forex_h1',['EURUSD','GBPUSD','USDJPY'],['1h'],'genetic'),
      ('metals_h4',['XAUUSD','XAGUSD'],['4h'],'genetic'),
      ('indices_daily',['NASDAQ','SPXUSD'],['1d'],'genetic'),
      ('forex_m15',['EURUSD','USDJPY'],['15m'],'genetic'),
      ('forex_m30',['EURUSD','GBPUSD'],['30m'],'random'),
      ('mixed_h4',['NASDAQ','USDCAD','XAUUSD'],['4h'],'random')]
    for i,args in enumerate(experiments):run(*args,seed=730+i)

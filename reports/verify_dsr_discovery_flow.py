"""Isolated historical search: no server state, saved libraries or broker routes."""
import json,random,sys,time
from pathlib import Path
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend.genetic_engine import GeneticEngine

root=Path(__file__).parent
config=json.loads((root/'tradingnote_comparison_2026-12-03/observed_filters_experiment.json').read_text())['config']
config.update(min_dsr=.5,dsr_fallback=True,validate_during_exploration=False)
random.seed(751);np.random.seed(751)
engine=GeneticEngine();started=time.perf_counter();engine.start_exploration(config)
while engine.is_running:
    engine._thread.join(1)
status=engine.get_status();rows=engine.get_candidates()
errors=[line for line in engine.log_messages if 'Error en la exploración:' in str(line)]
assert not errors,errors
assert status['tested_count']==6000,status
assert rows,'No discovery results retained'
for row in rows:
    assert row['trades_complete'] and len(row['trades'])==row['metrics']['total_trades']
    if row.get('dsr_fallback'):
        assert set(row['metrics']['filter_failures'])=={'DSR'}
        assert row['metrics']['dsr']<.5 and row['dsr_passed'] is False
    else:assert not row['metrics']['filter_failures']
result=dict(seconds=round(time.perf_counter()-started,2),config=config,
    evaluated=status['tested_count'],unique=status['unique_tested_count'],
    strict=status['strict_candidates_count'],fallback=status['dsr_fallback_count'],
    displayed=len(rows),complete_trade_ledgers=True,
    candidates=[dict(symbol=r['strategy']['symbol'],timeframe=r['strategy']['timeframe'],
        dsr=r['metrics']['dsr'],sharpe=r['metrics']['sharpe_ratio'],trades=r['metrics']['total_trades'],
        fallback=r.get('dsr_fallback',False)) for r in rows])
output=root/'discovery_flow_2026-12-04';output.mkdir(exist_ok=True)
(output/'historical_search.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps({k:v for k,v in result.items() if k not in ('config','candidates')}),flush=True)

"""Finite research run; imports no account bridge and sends no broker orders."""
import json
import random
import time
from pathlib import Path
import numpy as np
from backend.genetic_engine import GeneticEngine
from backend.exploration_config import ExplorationConfigRequest

ROOT = Path(__file__).resolve().parent / 'veracity_2026-12-03'


def main():
    global ROOT
    import sys
    if '--corrected' in sys.argv:ROOT=ROOT/'generation_final'
    ROOT.mkdir(exist_ok=True,parents=True)
    random.seed(20261203)
    np.random.seed(20261203)
    config = ExplorationConfigRequest(symbol='EURUSD', timeframe='1h',
        start_date='2016-12-03', end_date='2026-12-02', infinite_mode=False,
        generations=8, population_size=24, enabled_indicators=['EMA','RSI','ATR'],
        enabled_entry_types=['MARKET'], enabled_exit_modes=['ATR_CLASSIC','PIPS_FIXED'],
        min_dsr=.3, max_candidates=12, sizing_mode='FIXED_LOT', fixed_lot=.1,
        validate_during_exploration=False, parallel_workers=0,
        spread_pips=1.5, slippage_pips=.5, commission_per_lot=5,
        island_model=False).model_dump()
    (ROOT/'config.json').write_text(json.dumps(config,indent=2),encoding='utf-8')
    engine = GeneticEngine()
    engine.start_exploration(config)
    started=time.monotonic()
    while engine.is_running:
        status=engine.get_status()
        (ROOT/'progress.json').write_text(json.dumps(status,default=str,ensure_ascii=False),encoding='utf-8')
        print(json.dumps({k:status.get(k) for k in ('tested_count','accepted_count','current_generation','is_running')},ensure_ascii=True),flush=True)
        if time.monotonic()-started>240:engine.stop_exploration()
        time.sleep(5)
    candidates=engine.get_candidates()
    (ROOT/'candidates.json').write_text(json.dumps(candidates,indent=2,ensure_ascii=False,default=str),encoding='utf-8')
    (ROOT/'progress.json').write_text(json.dumps(engine.get_status(),default=str,ensure_ascii=False),encoding='utf-8')
    print('COMPLETED',len(candidates),'candidates',time.monotonic()-started,flush=True)


if __name__=='__main__':main()

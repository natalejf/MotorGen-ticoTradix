"""Finite production-engine smoke run, isolated from accounts and saved libraries."""
import json
import random
import time
from pathlib import Path
import numpy as np
from backend.exploration_config import ExplorationConfigRequest
from backend.genetic_engine import GeneticEngine


def main():
    root=Path(__file__).resolve().parent/'generation_matrix_2026-12-03';root.mkdir(exist_ok=True)
    random.seed(20261204);np.random.seed(20261204)
    config=ExplorationConfigRequest(symbols=['NASDAQ','XAGUSD','USDCAD'],timeframes=['4h'],
        start_date='2016-12-03',end_date='2026-12-02',infinite_mode=False,generations=8,population_size=48,
        min_dsr=.5,risk_per_trade_pct=.5,max_candidates=12,validate_during_exploration=False,
        enabled_indicators=['EMA','SMA','RSI','MACD','ATR','ADX','BOLLINGER','CCI','STOCHASTIC'],
        averaging_config={'enabled':False},parallel_workers=0).model_dump()
    engine=GeneticEngine();engine.start_exploration(config);start=time.monotonic()
    while engine.is_running:
        status=engine.get_status()
        print(json.dumps({k:status[k] for k in ('tested_count','accepted_count','current_generation')}) ,flush=True)
        if time.monotonic()-start>240:engine.stop_exploration()
        time.sleep(5)
    report=dict(config=config,status=engine.get_status(),accepted=[dict(strategy=c['strategy'],metrics=c['metrics'],audit=c['audit']) for c in engine.get_candidates()])
    (root/'engine_probe.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print('FINISHED',report['status']['tested_count'],report['status']['candidates_count'],flush=True)


if __name__=='__main__':main()

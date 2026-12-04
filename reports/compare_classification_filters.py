"""Compare filters on one fixed historical strategy bank, without rerolling winners."""
import sys,json,copy,random
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import numpy as np
from collections import Counter
from backend.genetic_engine import GeneticEngine
from backend.data_manager import data_manager
from backend.backtester import backtester

def main():
    random.seed(743);np.random.seed(743)
    engine=GeneticEngine();bank=[];sharpes=[];seen=set()
    pairs=[(s,t) for s in ('EURUSD','XAUUSD','NASDAQ') for t in ('15m','30m','1h','4h','1d')]
    frames={pair:data_manager.load_data(*pair,start_date='2016-12-03',end_date='2026-12-02') for pair in pairs}
    for i in range(450):
        symbol,tf=pairs[i%len(pairs)]
        strategy=engine.create_random_strategy(symbol,tf,['EMA','RSI','MACD','ATR','ADX','BOLLINGER','CCI','STOCHASTIC'],['MARKET','LIMIT','STOP'],['ATR_CLASSIC','STRUCTURE_SWING'],risk_per_trade_pct=1,sizing_mode='FIXED_RISK')
        key=engine.hypothesis_key(strategy)
        if key in seen:continue
        seen.add(key)
        result=backtester.run_backtest(strategy,frames[symbol,tf])
        bank.append((strategy,result));sharpes.append(result.metrics['sharpe_ratio'])
        if i%50==0:print('fixed_bank',i,flush=True)
    profiles={'standard':{},'dsr_025':{'min_dsr':.25},'dsr_010':{'min_dsr':.1},
        'dsr_disabled':{'min_dsr':0},'strict_dsr_095':{'min_dsr':.95},
        'win_rate_disabled':{'min_win_rate':0},
        'exploratory_with_dsr':{'min_sharpe':.4,'min_profit_factor':1.1,'min_trades':30,'min_win_rate':25},
        'exploratory_without_dsr':{'min_sharpe':.4,'min_profit_factor':1.1,'min_trades':30,'min_win_rate':25,'min_dsr':0}}
    report=dict(strategies=len(bank),unique_trials=len(sharpes),annual_sharpe_variance=float(np.var(sharpes)),profiles={},records=[])
    for name,cfg in profiles.items():
        failures=Counter();passed=[]
        for strategy,result in bank:
            m=copy.deepcopy(result.metrics)
            accepted,_=engine._classify(m,cfg,sharpes,result.daily_returns)
            failures.update(m['filter_failures'])
            if accepted:passed.append(strategy.id)
            if name=='standard':report['records'].append(dict(id=strategy.id,symbol=strategy.symbol,timeframe=strategy.timeframe,metrics=m))
        report['profiles'][name]=dict(settings=cfg,passed=len(passed),ids=passed,rejections=dict(failures))
    out=Path(__file__).parent/'approval_investigation_2026-12-03'/'fixed_bank_filters.json'
    out.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({k:v['passed'] for k,v in report['profiles'].items()}),flush=True)

if __name__=='__main__':main()

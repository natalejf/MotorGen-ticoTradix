"""Full local symbol/timeframe diagnostics. No account imports or broker orders."""
import argparse
from collections import Counter
import json
from pathlib import Path
import random
import time
import numpy as np
from backend.backtester import backtester
from backend.data_manager import data_manager,SUPPORTED_SYMBOLS,SUPPORTED_TIMEFRAMES
from backend.genetic_engine import GeneticEngine,ALL_28_INDICATORS,ALL_EXIT_MODES
from backend.indicators import indicator_engine
from backend.strategy import Strategy,Condition

ROOT=Path(__file__).resolve().parent/'generation_matrix_2026-12-03'


def controls(symbol,tf):
    for period in (20,50):
        yield Strategy(symbol=symbol,timeframe=tf,
            buy_conditions=[Condition('EMA',{'period':period},'CROSS_ABOVE',target_type='indicator',target_indicator='EMA',target_params={'period':200}),Condition('ATR',{'period':14},'GREATER_THAN',target_value=0)],
            sell_conditions=[Condition('EMA',{'period':period},'CROSS_BELOW',target_type='indicator',target_indicator='EMA',target_params={'period':200}),Condition('ATR',{'period':14},'GREATER_THAN',target_value=0)],
            sizing_mode='FIXED_RISK',risk_per_trade_pct=.5,sl_atr=2,tp_atr=4,
            close_before_weekend=True,max_daily_loss_pct=0,max_account_loss_pct=0)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--name',default='before');parser.add_argument('--random',type=int,default=12)
    parser.add_argument('--parts',type=int,default=1);parser.add_argument('--part',type=int,default=0);parser.add_argument('--skip-completed')
    args=parser.parse_args();ROOT.mkdir(exist_ok=True)
    completed=set()
    if args.skip_completed:
        completed={(r['symbol'],r['timeframe']) for r in json.loads(Path(args.skip_completed).read_text(encoding='utf-8'))['rows']}
    rows=[];started=time.monotonic();engine=GeneticEngine()
    cfg=dict(min_win_rate=35,min_trades=50,max_drawdown=20,min_net_profit_usd=0,min_sharpe=.6,min_profit_factor=1.2,min_dsr=.5)
    pool=[i for i in ('EMA','SMA','RSI','MACD','ATR','ADX','BOLLINGER','STOCHASTIC','CCI','OBV','MFI','CMF') if i in ALL_28_INDICATORS]
    for pair_index,(symbol,tf) in enumerate((s,t) for s in SUPPORTED_SYMBOLS for t in SUPPORTED_TIMEFRAMES):
        if pair_index%args.parts!=args.part or (symbol,tf) in completed:continue
        row=dict(symbol=symbol,timeframe=tf,errors=[],tested=0,positive=0,trading=0,passed=0,passed_without_dsr=0,failures={},best=None)
        try:
            path=Path(data_manager.get_file_path(symbol,tf))
            if not path.exists():raise FileNotFoundError('Dataset local no disponible; no se descarga ni se sustituye.')
            frame=data_manager.load_data(symbol,tf,start_date='2016-12-03',end_date='2026-12-02')
            row.update(bars=len(frame),first=str(frame.index[0]),last=str(frame.index[-1]),source=frame.attrs.get('data_source'))
            population=list(controls(symbol,tf))
            for j in range(args.random):
                population.append(engine.create_random_strategy(symbol,tf,pool,['MARKET','LIMIT','STOP'],ALL_EXIT_MODES,
                    rng=random.Random(230612+pair_index*100+j),sizing_mode='FIXED_RISK',risk_per_trade_pct=.5,
                    risk_rules={'max_consecutive_wins':0,'max_consecutive_losses':0,'max_daily_trades':4,'fixed_rr':0,'reward_risk_ratio':0,'risk_multiplier':1}))
            sharpes=[];failures=Counter()
            for j,s in enumerate(population):
                try:
                    result=backtester.run_backtest(s,frame)
                    m=result.metrics;sharpes.append(m['sharpe_ratio'])
                    returns=getattr(result,'daily_returns',None)
                    if returns is None:returns=np.array([t['pnl_usd'] for t in result.trades])
                    passed,_=engine._classify(m,cfg,sharpes,returns)
                    row['tested']+=1;row['positive']+=int(m['total_return_usd']>0);row['trading']+=int(m['total_trades']>0);row['passed']+=int(passed)
                    row['passed_without_dsr']+=int(not(set(m['filter_failures'])-{'DSR'}));failures.update(m['filter_failures'])
                    if row['best'] is None or m['sharpe_ratio']>row['best']['metrics']['sharpe_ratio']:
                        row['best']=dict(kind='control' if j<2 else 'generated',metrics=dict(m),strategy=s.to_dict())
                except Exception as exc:row['errors'].append(f'{type(exc).__name__}: {str(exc)[:180]}')
            row['failures']=dict(failures)
        except Exception as exc:row['errors'].append(f'{type(exc).__name__}: {str(exc)[:180]}')
        rows.append(row)
        (ROOT/f'{args.name}.json').write_text(json.dumps(dict(config=cfg,random_per_cell=args.random,elapsed=time.monotonic()-started,rows=rows),ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
        print(json.dumps({k:row.get(k) for k in ('symbol','timeframe','bars','tested','trading','positive','passed','passed_without_dsr','errors')},ensure_ascii=True),flush=True)
        data_manager.memory_cache.clear();indicator_engine._cache.clear();backtester._sig_cache.clear();backtester._bar_cache.clear()
    print('FINISHED',len(rows),'cells',round(time.monotonic()-started,1),'seconds',flush=True)


if __name__=='__main__':main()

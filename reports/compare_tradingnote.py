"""Reproduce the observed-filter experiment locally, then replay frozen candidates.

No TradingNote API, quota, saved library or broker/account routes are used.
"""
import sys,json,argparse
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend.data_manager import data_manager
from backend.backtester import backtester
from backend.strategy import Strategy

OUT=Path(__file__).parent/'tradingnote_comparison_2026-12-03'

def generate():
    from reports import investigate_approvals as research
    research.OUT=OUT
    research.run('observed_filters_experiment',['XAUUSD'],['1h','1d'],'random',751,dict(
        start_date='2024-08-10',end_date='2026-08-11',num_combinations=6000,
        min_sharpe=1.2,min_win_rate=50,max_drawdown=15,min_dsr=0,
        enabled_indicators=['EMA','SMA','RSI','BOLLINGER'],enabled_entry_types=['MARKET'],
        enabled_exit_modes=['ATR_CLASSIC','TRAILING_ATR','BREAKEVEN'],max_candidates=30))

def validate():
    experiment=json.loads((OUT/'observed_filters_experiment.json').read_text())
    candidates=experiment['retained']
    rows=[];cache={}
    intervals=dict(discovery=('2024-08-10','2026-08-11'),
        reserved_after_discovery=('2026-08-12','2026-12-02'),
        extended_history=('2016-08-10','2026-08-11'))
    for index,candidate in enumerate(candidates):
        strategy=Strategy.from_dict(candidate['strategy'])
        row=dict(id=strategy.id,symbol=strategy.symbol,timeframe=strategy.timeframe,
            discovery_dsr=candidate['metrics']['dsr'],dsr_trials=candidate['metrics']['dsr_trials'],
            dsr_benchmark_sharpe=candidate['metrics']['dsr_benchmark_sharpe'],tests={})
        for label,(start,end) in intervals.items():
            key=(strategy.symbol,strategy.timeframe,label)
            if key not in cache:cache[key]=data_manager.load_data(strategy.symbol,strategy.timeframe,start_date=start,end_date=end)
            result=backtester.run_backtest(strategy,cache[key],initial_deposit=10000)
            assert len(result.trades)==result.metrics['total_trades']
            if label=='discovery':
                for metric in ('total_trades','sharpe_ratio','profit_factor','total_return_usd','max_drawdown_pct'):
                    assert abs(result.metrics[metric]-candidate['metrics'][metric])<=.02,(strategy.id,metric)
            row['tests'][label]=dict(metrics=result.metrics,audit=result.audit,complete_ledger=True)
            if index==0 and label!='extended_history':
                (OUT/f'example_{label}.json').write_text(json.dumps(dict(strategy=strategy.to_dict(),
                    metrics=result.metrics,audit=result.audit,trades=result.trades,equity_curve=result.equity_curve),indent=2),encoding='utf-8')
        rows.append(row)
        print('replayed',index+1,len(candidates),flush=True)
    summary=dict(evaluations=experiment['status']['tested_count'],
        observed_filter_candidates=len(candidates),
        discovery_dsr_at_least_03=sum(c['discovery_dsr']>=.3 for c in rows),
        discovery_dsr_at_least_05=sum(c['discovery_dsr']>=.5 for c in rows),
        profitable_reserved_period=sum(c['tests']['reserved_after_discovery']['metrics']['total_return_usd']>0 for c in rows),
        profitable_extended_history=sum(c['tests']['extended_history']['metrics']['total_return_usd']>0 for c in rows),
        promoted_for_live=0,profiles_in_production_unchanged=True,
        reserved_period_used_for_this_search_selection=False,
        reserved_period_is_prospective_live_evidence=False,
        extended_history_includes_discovery=True,dsr_markets=experiment['status']['dsr_markets'])
    (OUT/'replay_validation.json').write_text(json.dumps(dict(summary=summary,intervals=intervals,candidates=rows),indent=2),encoding='utf-8')
    print(json.dumps(summary),flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--generate',action='store_true')
    args=parser.parse_args();OUT.mkdir(exist_ok=True)
    if args.generate:generate()
    validate()

"""Independent DSR formula checks and replays; no account routes or threshold changes."""
import sys,json,math
from pathlib import Path
from statistics import NormalDist
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import numpy as np
from backend.validation import ValidationSuite
from backend.strategy import Strategy
from backend.data_manager import data_manager
from backend.backtester import backtester

OUT=Path(__file__).parent/'dsr_comparison_2026-12-04'

def reference(sr,variance,trials,n,skew,kurt,frequency):
    normal=NormalDist();gamma=.5772156649
    periodic=sr/math.sqrt(frequency)
    expected=math.sqrt(variance/frequency)*((1-gamma)*normal.inv_cdf(1-1/trials)+gamma*normal.inv_cdf(1-1/(trials*math.e))) if trials>1 else 0.
    se=math.sqrt((1-skew*periodic+(kurt-1)*periodic**2/4)/(n-1))
    return dict(dsr=normal.cdf((periodic-expected)/se),benchmark_annual=expected*math.sqrt(frequency))

def main():
    OUT.mkdir(exist_ok=True)
    suite=ValidationSuite();examples=[]
    for trials,skew,kurt,expected in [(100,-3,10,.9004),(46,-3,10,.9505),(88,0,3,.9505)]:
        r=reference(2.5,.5,trials,1250,skew,kurt,250)
        with patch('backend.validation.stats.skew',return_value=skew),patch('backend.validation.stats.kurtosis',return_value=kurt):
            production=suite.calculate_dsr(2.5,trials,.5,np.zeros(1250),periods_per_year=250)
        assert abs(r['dsr']-expected)<.0001 and abs(production-r['dsr'])<=.00051
        examples.append(dict(trials=trials,skew=skew,kurtosis=kurt,paper_dsr=expected,reference=r,production_dsr=production))
    experiment=json.loads((Path(__file__).parent/'tradingnote_comparison_2026-12-03/observed_filters_experiment.json').read_text())
    rows=[];frames={}
    for candidate in experiment['retained']:
        strategy=Strategy.from_dict(candidate['strategy']);m=candidate['metrics']
        key=(strategy.symbol,strategy.timeframe)
        if key not in frames:frames[key]=data_manager.load_data(*key,start_date='2024-08-10',end_date='2026-08-11')
        backtest=backtester.run_backtest(strategy,frames[key],initial_deposit=10000)
        for field in ('sharpe_ratio','total_trades','profit_factor','total_return_usd'):
            assert abs(backtest.metrics[field]-m[field])<=.02,(strategy.id,field)
        returns=backtest.daily_returns;centered=returns-returns.mean();v=float(np.mean(centered**2))
        skew=float(np.mean(centered**3)/v**1.5);kurt=float(np.mean(centered**4)/v**2)
        independent=reference(m['sharpe_ratio'],m['dsr_sharpe_variance'],m['dsr_trials'],len(returns),skew,kurt,252)
        production=suite.calculate_dsr(m['sharpe_ratio'],m['dsr_trials'],m['dsr_sharpe_variance'],returns,periods_per_year=252)
        assert abs(production-independent['dsr'])<=.00051
        assert abs(production-m['dsr'])<=.001
        rows.append(dict(id=strategy.id,market=m['dsr_market'],sharpe=m['sharpe_ratio'],
            trials=m['dsr_trials'],variance=m['dsr_sharpe_variance'],observations=len(returns),
            independent=independent,production=production,passes_05=production>=.5))
    summary=dict(paper_examples=examples,real_candidates=len(rows),formula_matches_all=True,
        real_passes_05=sum(r['passes_05'] for r in rows),
        max_rounding_error=max(abs(r['production']-r['independent']['dsr']) for r in rows),
        assumption_limit='Confirms formula with specified inputs, not independence of trials or equivalence with TradingNote.')
    (OUT/'formula_audit.json').write_text(json.dumps(dict(summary=summary,candidates=rows),indent=2),encoding='utf-8')
    print(json.dumps(summary),flush=True)

if __name__=='__main__':main()

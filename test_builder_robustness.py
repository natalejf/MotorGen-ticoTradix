import random
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from backend.genetic_engine import GeneticEngine
from backend.strategy import Strategy
from backend.validation import ValidationSuite
from backend import validation as module
from backend.exploration_policy import normalize_config


def test_builder_supports_five_indicator_instances():
    names=['EMA','RSI','MACD','ATR','ADX']
    strategy=GeneticEngine().create_random_strategy('EURUSD','1h',names,['MARKET'],['ATR_CLASSIC'],
        min_indicators=5,max_indicators=5,rng=random.Random(11))
    assert len(strategy.buy_conditions)==len(strategy.sell_conditions)==5
    assert {c.indicator for c in strategy.buy_conditions}<=set(names)
    assert len({GeneticEngine._instance_key(c) for c in strategy.buy_conditions})==5


def test_builder_rejects_inverted_counts_and_insufficient_selection():
    with pytest.raises(ValueError,match='mínimo'):
        normalize_config({'min_indicators_per_strategy':5,'max_indicators_per_strategy':2})
    assert normalize_config({'enabled_indicators':['EMA']})['enabled_indicators']==['EMA']
    with pytest.raises(ValueError,match='al menos'):
        normalize_config({'enabled_indicators':[]})


def test_walk_forward_cannot_relax_configured_pass_rate(monkeypatch):
    calls=iter(range(8))
    def fake(*args,**kwargs):
        call=next(calls)
        metrics={'final_balance':10000,'total_return_pct':10 if call%2==0 else 6,
                 'sharpe_ratio':1 if call<4 or call%2==0 else .1,'total_trades':30}
        return NS(metrics=metrics,equity_curve=[],trades=[])
    monkeypatch.setattr(module.backtester,'run_backtest',fake)
    frame=pd.DataFrame(index=pd.date_range('2010-01-01',periods=1000,freq='h'))
    result=ValidationSuite().run_walk_forward(Strategy(),frame,n_windows=4,test_ratio=.25)
    assert result['pass_rate_pct']==50
    assert result['passed'] is False


@pytest.mark.parametrize('failed',['walk_forward','monte_carlo','multiverse','plateau','cost'])
def test_full_retest_cannot_hide_failed_layer_behind_high_score(monkeypatch,failed):
    suite=ValidationSuite()
    monkeypatch.setattr(module.backtester,'run_backtest',lambda *a,**kw:NS(trades=[{'pnl_usd':1}]*40))
    monkeypatch.setattr(suite,'run_walk_forward',lambda *a,**kw:dict(passed=failed!='walk_forward',overall_wfe=1,pass_rate_pct=100))
    monkeypatch.setattr(suite,'run_monte_carlo',lambda *a,**kw:dict(passed=failed!='monte_carlo',profitable_pct=100,
        drawdown_p95_pct=1,cost_stress={'passed':failed!='cost'}))
    monkeypatch.setattr(suite,'run_multiverse',lambda *a,**kw:dict(passed=failed!='multiverse',score=100))
    monkeypatch.setattr(suite,'run_parameter_plateau',lambda *a,**kw:dict(passed=failed!='plateau',plateau_score=100))
    result=suite.run_full_retest({'strategy':Strategy().to_dict(),'trades':[{}]*100},df=pd.DataFrame())
    assert result['robustness_score']>90
    assert result['approved_for_portfolio'] is False
    assert result['tested_trades']==40


def test_batch_retest_reports_failures(monkeypatch,tmp_path):
    from backend import api
    monkeypatch.setattr(api.StrategyRecord,'list_all',lambda:[{'strategy':{'id':'broken'}}])
    monkeypatch.setattr(api.validation_suite,'run_full_retest',lambda *a:(_ for _ in ()).throw(ValueError('datos insuficientes')))
    monkeypatch.setattr(api,'RETEST_CACHE_FILE',tmp_path/'retest.json')
    result=api.run_batch_retest(api.BatchRetestRequest())
    assert result['failed_count']==1 and result['tested_count']==0
    assert result['errors'][0]['strategy_id']=='broken'


def test_candidate_filters_require_actual_pass_for_each_selected_validator(monkeypatch):
    from backend import api
    def candidate(key,wf=None,mv=None):
        return {'strategy':{'id':key,'symbol':'EURUSD'},'validation':{
            'walk_forward':{'passed':wf},'multiverse':{'passed':mv}}}
    rows=[candidate('pending'),candidate('failed',False,False),candidate('wf',True,False),
          candidate('mv',False,True),candidate('both',True,True),candidate('string','false','true')]
    monkeypatch.setattr(api.genetic_engine,'get_candidates',lambda:rows)
    assert [r['strategy']['id'] for r in api.get_candidates(wf_only=True)]==['wf','both']
    assert [r['strategy']['id'] for r in api.get_candidates(multiverse_only=True)]==['mv','both']
    assert [r['strategy']['id'] for r in api.get_candidates(wf_only=True,multiverse_only=True)]==['both']


def test_old_retest_is_not_still_approved_after_validation_rules_change(monkeypatch,tmp_path):
    import json
    from backend import api
    path=tmp_path/'results.json'
    path.write_text(json.dumps([{'strategy_id':'old','approved_for_portfolio':True}]))
    monkeypatch.setattr(api,'RETEST_CACHE_FILE',path)
    result=api.get_retest_results()[0]
    assert result['needs_retest'] and not result['approved_for_portfolio']
    with pytest.raises(api.HTTPException):
        api.send_retested_to_portfolio({'strategy_ids':['old']})


def test_retest_mtf_confirmation_is_not_silently_dropped(monkeypatch):
    import numpy as np
    from backend.backtester import Backtester
    from backend.indicator_audit import sample_frame
    from backend.strategy import Condition
    frame=sample_frame()
    engine=Backtester()
    calls=[]
    def signals(df,strategy):
        calls.append(len(df))
        return np.full(len(df),len(df)==len(frame)),np.zeros(len(df),dtype=bool)
    monkeypatch.setattr(engine,'generate_signal_arrays',signals)
    strategy=Strategy(timeframe='1h',mtf_timeframe='4h',buy_conditions=[Condition('RSI',{},'LESS_THAN',target_value=100)])
    result=engine.run_backtest(strategy,frame)
    assert len(calls)==2 and calls[1]<calls[0]
    assert not result.trades

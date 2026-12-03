import random
from types import SimpleNamespace
import numpy as np
import pandas as pd
import pytest
from backend.validation import ValidationSuite
from backend.genetic_engine import GeneticEngine
from backend.backtester import Backtester,BacktestResult
from backend.strategy import Strategy,Condition


def test_dsr_is_invariant_to_consistent_annualization():
    returns=np.random.default_rng(23).normal(.0005,.01,1250)
    validator=ValidationSuite()
    annual=validator.calculate_dsr(1.5,46,.25,returns,periods_per_year=252)
    periodic=validator.calculate_dsr(1.5/np.sqrt(252),46,.25/252,returns)
    assert annual==periodic
    assert 0<annual<1


def test_dsr_penalizes_more_trials_and_rejects_missing_observations():
    returns=np.random.default_rng(2).normal(.001,.01,2000)
    validator=ValidationSuite()
    assert validator.calculate_dsr(2,10,.25,returns,periods_per_year=252)>validator.calculate_dsr(2,10000,.25,returns,periods_per_year=252)
    assert validator.calculate_dsr(2,10,.25,np.array([]),periods_per_year=252)==0
    assert validator.calculate_dsr(2,10,.25,np.full(20,np.nan),periods_per_year=252)==0


@pytest.mark.parametrize('names',[['EMA'],['RSI','MACD','CCI','STOCHASTIC'],['EMA','RSI','ATR','ADX']])
def test_generated_combinations_have_at_most_one_event_per_side(names):
    engine=GeneticEngine()
    for seed in range(30):
        strategy=engine.create_random_strategy('EURUSD','1h',names,['MARKET'],['ATR_CLASSIC'],
            min_indicators=4,max_indicators=4,rng=random.Random(seed))
        for side in (strategy.buy_conditions,strategy.sell_conditions):
            assert len(side)==4
            assert sum(c.operator.startswith('CROSS_') for c in side)<=1


def test_repeated_averages_do_not_create_opposing_comparison_cycles():
    engine=GeneticEngine()
    for seed in range(30):
        s=engine.create_random_strategy('EURUSD','1h',['EMA'],['MARKET'],['ATR_CLASSIC'],
            min_indicators=4,max_indicators=4,rng=random.Random(seed))
        for side,is_buy in ((s.buy_conditions,True),(s.sell_conditions,False)):
            for c in side:
                if c.target_type!='indicator' or c.target_indicator!='EMA' or c.operator=='CROSS_BOTH':continue
                fast=c.params['period']<c.target_params['period']
                assert (c.operator in ('GREATER_THAN','CROSS_ABOVE'))==(fast==is_buy)


def test_returns_survive_worker_transport_and_classification_uses_daily_frequency(monkeypatch):
    import backend.genetic_engine as module
    index=pd.date_range('2024-01-01',periods=800,freq='h',tz='UTC')
    price=1.1+np.sin(np.arange(800)/20)*.003
    df=pd.DataFrame(dict(Open=price,High=price+.0005,Low=price-.0005,Close=price,Volume=1000),index=index)
    strategy=Strategy(buy_conditions=[Condition('PRICE',{},'GREATER_THAN',target_value=1.1)],
        sell_conditions=[],close_before_weekend=False,max_daily_loss_pct=0,max_account_loss_pct=0)
    result=Backtester().run_backtest(strategy,df)
    assert len(result.daily_returns)==len(index.normalize().unique())
    restored=BacktestResult(**result.to_dict())
    np.testing.assert_array_equal(restored.daily_returns,result.daily_returns)
    monkeypatch.setattr(module,'_WORKER_DFS',{'EURUSD_1h':df})
    monkeypatch.setattr(module,'_WORKER_KWARGS',{})
    raw=module._worker_eval((strategy.to_dict(),10000))
    np.testing.assert_array_equal(raw['daily_returns'],result.daily_returns)
    received={}
    def dsr(**kwargs):received.update(kwargs);return .8
    monkeypatch.setattr(module.validation_suite,'calculate_dsr',dsr)
    engine=GeneticEngine();engine._classify(dict(result.metrics),{},[.2,.3],result.daily_returns)
    assert received['periods_per_year']==252
    np.testing.assert_array_equal(received['returns'],result.daily_returns)


def test_nearest_trial_is_bounded_and_never_an_approved_result():
    engine=GeneticEngine();s=Strategy()
    m=dict(total_trades=100,total_return_usd=100,sharpe_ratio=.5,profit_factor=1.3,win_rate_pct=45,max_drawdown_pct=10,dsr=.6,filter_failures=['Sharpe'])
    engine._remember_tested(s,m,False)
    state=engine.get_status()
    assert state['candidates_count']==0
    assert state['best_tested_candidate']['classification_passed'] is False
    assert state['best_tested_candidate']['failed_filters']==['Sharpe']
    assert 'trades' not in state['best_tested_candidate']
    engine.reset_state()
    assert engine.get_status()['best_tested_candidate'] is None


def test_public_defaults_match_the_actual_request_model():
    from backend.api import get_config_defaults
    from backend.exploration_config import ExplorationConfigRequest
    defaults=ExplorationConfigRequest().model_dump()
    for key,value in get_config_defaults()['classification_defaults'].items():
        assert value==defaults[key]


@pytest.mark.parametrize('operators',[['CROSS_ABOVE'],['GREATER_THAN'],['CROSS_ABOVE','GREATER_THAN']])
def test_generation_never_enables_an_operator_explicitly_disabled_by_user(operators):
    engine=GeneticEngine();engine.enabled_operators=operators
    for seed in range(10):
        s=engine.create_random_strategy('EURUSD','1h',['EMA'],['MARKET'],['ATR_CLASSIC'],
            min_indicators=4,max_indicators=4,rng=random.Random(seed))
        assert {c.operator for c in s.buy_conditions+s.sell_conditions}<=set(operators)

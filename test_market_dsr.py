import copy
import numpy as np
from backend.genetic_engine import GeneticEngine
from backend.strategy import Strategy
from test_discovery_visibility import sample


def test_another_market_cannot_change_candidate_dsr():
    engine=GeneticEngine();strategy,result,m=sample();all_sharpes=[]
    engine._register_hypothesis(strategy,m,all_sharpes)
    for i,sr in enumerate([-.1,.2,.5,.8]):
        variant=copy.deepcopy(strategy);variant.sl_atr+=i+1
        engine._register_hypothesis(variant,dict(m,sharpe_ratio=sr),all_sharpes)
    before=copy.deepcopy(m)
    engine._classify_market(strategy,before,{},all_sharpes,result.daily_returns)
    for i in range(300):
        other=Strategy(symbol='NASDAQ',timeframe='1d',sl_atr=i+1)
        engine._register_hypothesis(other,dict(m,sharpe_ratio=(-1)**i*5),all_sharpes)
    after=copy.deepcopy(m)
    engine._classify_market(strategy,after,{},all_sharpes,result.daily_returns)
    assert after['dsr']==before['dsr']
    assert after['dsr_trials']==5
    assert after['dsr_market']=='EURUSD/1h'
    assert after['dsr_scope']=='symbol_timeframe'
    assert engine.get_status()['dsr_markets']['NASDAQ/1d']['unique_trials']==300


def test_timeframes_are_separate_and_elite_repeats_do_not_add_trials():
    engine=GeneticEngine();all_sharpes=[]
    a=Strategy(symbol='XAUUSD',timeframe='1h');b=copy.deepcopy(a);b.timeframe='4h'
    engine._register_hypothesis(a,{'sharpe_ratio':.5},all_sharpes)
    engine._register_hypothesis(b,{'sharpe_ratio':2},all_sharpes)
    engine._register_hypothesis(a,{'sharpe_ratio':.5},all_sharpes)
    assert engine.market_tested_sharpes=={('XAUUSD','1h'):[.5],('XAUUSD','4h'):[2]}
    engine.reset_state()
    assert not engine.market_tested_sharpes


def test_reclassification_uses_the_candidates_market(monkeypatch):
    import backend.genetic_engine as module
    engine=GeneticEngine();strategy,result,m=sample();sharpes=[]
    engine._register_hypothesis(strategy,m,sharpes)
    engine._keep_research_candidate(strategy,result,m,'tn_score',10)
    engine.market_tested_sharpes[('NASDAQ','1d')]=[1,2,3]*100
    received=[]
    def dsr(**kwargs):received.append(kwargs['num_trials']);return .1
    monkeypatch.setattr(module.validation_suite,'calculate_dsr',dsr)
    engine._refresh_discoveries({},sharpes+[1,2,3]*100,'tn_score',10)
    assert received==[2]  # two-trial small-sample floor, not 301 pooled trials
    assert engine.get_candidates(True)[0]['metrics']['dsr_market']=='EURUSD/1h'


def test_single_market_dsr_is_numerically_unchanged():
    engine=GeneticEngine();strategy,result,m=sample();sharpes=[]
    engine._register_hypothesis(strategy,m,sharpes)
    direct=copy.deepcopy(m);market=copy.deepcopy(m)
    assert engine._classify(direct,{},sharpes,result.daily_returns)==engine._classify_market(strategy,market,{},sharpes,result.daily_returns)

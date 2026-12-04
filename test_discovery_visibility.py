import copy
import random
import numpy as np
import pytest
from fastapi.testclient import TestClient
from backend.genetic_engine import GeneticEngine
from backend.backtester import BacktestResult
from backend.strategy import Strategy,Condition


def sample(key='research'):
    s=Strategy(strategy_id=key,buy_conditions=[Condition('EMA',{'period':20},'PRICE_ABOVE')])
    m=dict(initial_capital=10000,total_trades=60,total_return_usd=300,sharpe_ratio=.8,
        profit_factor=1.4,win_rate_pct=50,max_drawdown_pct=5,max_drawdown_usd=500,
        tn_score=40,dsr=.01,filter_failures=['DSR'])
    trades=[dict(trade_num=i+1,pnl_usd=5,balance_after=10000+5*(i+1)) for i in range(60)]
    result=BacktestResult(s.id,m,[dict(time='2024-01-01 00:00:00',equity=10000,balance=10000)],trades,[],
        audit={'complete':True},daily_returns=np.random.default_rng(4).normal(.0005,.01,100))
    return s,result,m


def test_failed_dsr_retains_full_research_evidence_but_is_not_approved():
    e=GeneticEngine();s,r,m=sample()
    e._ingest_result(s,r,m,False,'tn_score',10,1,0,1)
    assert e.get_candidates()==[]
    candidate=e.get_candidates(include_research=True)[0]
    assert candidate['passed_filters'] is False and candidate['discovery_status']=='RESEARCH'
    assert candidate['trades_complete'] and len(candidate['trades'])==60
    assert e.get_status()['research_count']==1 and e.get_status()['candidates_count']==0


def test_bad_basic_filters_and_incomplete_ledgers_are_not_presented_as_discoveries():
    e=GeneticEngine();s,r,m=sample()
    m['filter_failures']=['DSR','Beneficio'];e._ingest_result(s,r,m,False,'tn_score',10,1,0,1)
    assert not e.get_candidates(True)
    m['filter_failures']=['DSR'];r.trades=r.trades[:15]
    e._ingest_result(s,r,m,False,'tn_score',10,1,0,1)
    assert not e.get_candidates(True)


def test_research_pool_is_bounded_and_deduplicates_parameters():
    e=GeneticEngine()
    for i in range(10):
        s,r,m=sample(str(i));s.sl_atr=1+i*.1
        e._ingest_result(s,r,m,False,'tn_score',3,1,i,10)
    assert len(e.get_candidates(True))==3 and len(e.candidate_returns)==3
    candidate=e.get_candidates(True)[0]
    s=Strategy.from_dict(candidate['strategy']);s.id='new-id';s.name='renamed'
    r.strategy_id=s.id
    e._ingest_result(s,r,candidate['metrics'],False,'tn_score',3,1,0,1)
    assert len(e.get_candidates(True))==3


def test_repeated_elites_do_not_count_as_new_statistical_trials():
    e=GeneticEngine();s,r,m=sample();sharpes=[]
    e._register_hypothesis(s,m,sharpes)
    clone=Strategy.from_dict(s.to_dict());clone.id='clone';clone.name='new name';clone.generation=40
    clone.metrics={'dsr':.5};clone.fitness=22
    e._register_hypothesis(clone,m,sharpes)
    assert len(sharpes)==1
    clone.sl_atr+=.1;e._register_hypothesis(clone,m,sharpes)
    assert len(sharpes)==2


def test_reclassification_demotes_and_promotes_without_stale_approval(monkeypatch):
    import backend.genetic_engine as module
    e=GeneticEngine();s,r,m=sample();m.update(dsr=.8,filter_failures=[])
    e._ingest_result(s,r,m,True,'tn_score',10,1,0,1)
    monkeypatch.setattr(module.validation_suite,'calculate_dsr',lambda **kw:.01)
    e._refresh_discoveries({},[.1,.2,.3],'tn_score',10)
    assert not e.get_candidates() and e.get_status()['accepted_count']==0
    assert e.get_candidates(True)[0]['discovery_status']=='RESEARCH'
    monkeypatch.setattr(module.validation_suite,'calculate_dsr',lambda **kw:.9)
    e._refresh_discoveries({},[.1,.2,.3],'tn_score',10)
    assert len(e.get_candidates())==1 and e.get_status()['research_count']==0


@pytest.fixture
def research_api(monkeypatch,tmp_path):
    from backend import api
    import backend.workspace_features as workspace
    e=api.genetic_engine
    monkeypatch.setattr(e,'candidates_passed',[]);monkeypatch.setattr(e,'research_candidates',[])
    monkeypatch.setattr(e,'candidate_returns',{});monkeypatch.setattr(e,'is_running',False)
    monkeypatch.setattr(e,'last_config',{},raising=False)
    monkeypatch.setattr(workspace,'ROOT',tmp_path)
    s,r,m=sample();e._keep_research_candidate(s,r,m,'tn_score',10)
    return TestClient(api.app),e


def test_api_exposes_research_only_by_opt_in_and_detail_has_complete_trades(research_api):
    client,e=research_api
    assert client.get('/api/candidates').json()==[]
    rows=client.get('/api/candidates?include_research=true').json()
    assert len(rows)==1 and 'trades' not in rows[0] and 'equity_curve' not in rows[0]
    detail=client.get('/api/candidate/research').json()
    assert len(detail['trades'])==60 and detail['passed_filters'] is False
    ledger=client.get('/api/candidate/research/trades').json()
    assert ledger['complete'] and ledger['total']==60
    assert client.post('/api/strategy/save',json={'candidate_data':detail}).status_code==409
    batch=client.post('/api/strategy/batch-save',json={'save_all_candidates':True}).json()
    assert batch['count']==0


def test_saved_session_reopens_research_without_approving_it(research_api):
    client,e=research_api
    response=client.post('/api/sessions',json={'name':'Research','config':{},'ui_state':{}})
    assert response.status_code==200,response.text
    key=response.json()['id']
    opened=client.post(f'/api/sessions/{key}/open')
    assert opened.status_code==200
    assert not e.get_candidates() and len(e.get_candidates(True))==1

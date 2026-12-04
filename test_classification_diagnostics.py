from backend.genetic_engine import GeneticEngine
from test_discovery_visibility import sample


def test_filter_percentages_share_evaluation_denominator_and_can_overlap():
    engine=GeneticEngine()
    engine._record_classification({'total_trades':60,'filter_failures':['Sharpe','DSR','DSR']},False)
    engine._record_classification({'total_trades':0,'filter_failures':['Sin operaciones','DSR']},False)
    engine._record_classification({'total_trades':80,'filter_failures':[]},True)
    data=engine.get_status();stats=data['classification_diagnostics']
    assert stats['evaluated']==3 and stats['passed']==1 and stats['rejected']==2
    assert stats['passed_pct']==33.3 and stats['rejected_pct']==66.7
    assert stats['reason_percentages']=={'Sharpe':33.3,'DSR':66.7,'Sin operaciones':33.3}
    assert data['no_trade_count']==1
    engine.clear_candidates()
    assert engine.get_status()['classification_diagnostics']['evaluated']==0
    assert engine.get_status()['rejection_counts']=={}


def test_zero_activity_cannot_be_approved_even_if_quality_thresholds_disabled():
    engine=GeneticEngine();_,result,m=sample();m.update(total_trades=0)
    passed,_=engine._classify(m,dict(min_trades=0,min_sharpe=0,min_win_rate=0,
        min_profit_factor=0,min_dsr=0),[.1,.2],result.daily_returns)
    assert not passed and 'Sin operaciones' in m['filter_failures']


def test_sessions_keep_diagnostic_counts_without_turning_research_into_approvals(monkeypatch,tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from backend import workspace_features
    from backend.exploration_config import ExplorationConfigRequest
    engine=GeneticEngine()
    monkeypatch.setattr(workspace_features,'ROOT',tmp_path)
    engine._record_classification({'total_trades':10,'filter_failures':['Operaciones','DSR']},False)
    strategy,result,metrics=sample()
    engine._keep_research_candidate(strategy,result,metrics,'tn_score',10)
    app=FastAPI();workspace_features.install_routes(app,engine,ExplorationConfigRequest)
    client=TestClient(app)
    response=client.post('/api/sessions',json={'name':'Diagnostics'})
    assert response.status_code==200,response.text
    key=response.json()['id']
    engine.classification_evaluated_count=0
    assert client.post(f'/api/sessions/{key}/open').status_code==200
    stats=engine.get_status()['classification_diagnostics']
    assert stats['evaluated']==1 and stats['rejected']==1
    assert stats['reason_percentages']=={'Operaciones':100.,'DSR':100.}
    assert engine.get_candidates()==[] and len(engine.get_candidates(True))==1

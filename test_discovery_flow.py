import copy
import pytest
from backend.genetic_engine import GeneticEngine
from backend.exploration_config import ExplorationConfigRequest
from backend.validation import ValidationSuite
from backend.strategy import Strategy
from test_discovery_visibility import sample


def test_fallback_preserves_statistical_failure_and_requires_empty_strict_pool():
    engine=GeneticEngine();engine.last_config={'dsr_fallback':True,'min_dsr':.5}
    strategy,result,metrics=sample()
    engine._keep_research_candidate(strategy,result,metrics,'tn_score',10)
    candidate=engine.get_candidates()[0]
    assert candidate['dsr_fallback'] and candidate['passed_filters']
    assert candidate['dsr_passed'] is False and candidate['metrics']['filter_failures']==['DSR']
    assert engine.research_candidates[0]['passed_filters'] is False
    assert engine.get_status()['dsr_fallback_count']==1
    assert engine.get_status()['candidates_count']==1
    approved=copy.deepcopy(candidate);approved['dsr_fallback']=False;approved['strategy']['id']='strict'
    engine.candidates_passed=[approved]
    assert [c['strategy']['id'] for c in engine.get_candidates()]==['strict']
    assert engine.get_status()['dsr_fallback_count']==0


@pytest.mark.parametrize('config',[{'dsr_fallback':False,'min_dsr':.5},{'dsr_fallback':True,'min_dsr':0}])
def test_strict_policy_and_disabled_dsr_do_not_apply_an_exception(config):
    engine=GeneticEngine();engine.last_config=config
    strategy,result,metrics=sample();engine._keep_research_candidate(strategy,result,metrics,'tn_score',10)
    assert engine.get_candidates()==[]


def test_new_request_defaults_and_zero_dsr_are_preserved():
    request=ExplorationConfigRequest(min_dsr=0)
    assert request.min_dsr==0 and request.dsr_fallback
    assert not request.validate_during_exploration
    with pytest.raises(ValueError):ExplorationConfigRequest(min_dsr=2)


@pytest.mark.parametrize('kind',['walk_forward','monte_carlo','multiverse'])
def test_independent_validation_does_not_claim_full_approval(monkeypatch,kind):
    from backend.data_manager import data_manager
    from backend.indicator_audit import sample_frame
    import backend.validation as module
    from types import SimpleNamespace
    monkeypatch.setattr(data_manager,'load_data',lambda *a,**k:sample_frame())
    monkeypatch.setattr(module.backtester,'run_backtest',lambda *a,**k:SimpleNamespace(trades=[{'pnl_usd':1}]*60))
    suite=ValidationSuite();calls=[]
    for name in ('walk_forward','monte_carlo','multiverse'):
        def fake(*a,_name=name,**k):calls.append(_name);return {'passed':True}
        monkeypatch.setattr(suite,'run_'+name,fake)
    result=suite.run_selected_validation({'strategy':Strategy().to_dict()},kind)
    assert calls==[kind] and result['test_passed']
    assert result['approved_for_portfolio'] is False
    assert kind in result and result['validation_kind']==kind


def test_organizing_a_folder_preserves_records_and_skips_changed_algorithms(monkeypatch,tmp_path):
    import backend.api as api
    import backend.portfolio as portfolio
    monkeypatch.setattr(portfolio,'STRATEGY_DIR',tmp_path)
    monkeypatch.setattr(api,'STRATEGY_DIR',tmp_path)
    records=[]
    for name,passed in [('pass',True),('fail',False),('changed',False)]:
        strategy=Strategy(strategy_id=name)
        record=portfolio.StrategyRecord({'strategy':strategy.to_dict(),'trades':[{'pnl_usd':3}]})
        record.save('Original')
        records.append(dict(strategy_id=name,source_folder='Original',test_passed=passed,
            strategy_fingerprint=GeneticEngine.hypothesis_key(strategy)))
    changed=portfolio.StrategyRecord.load('changed');changed.data['strategy']['sl_atr']=9;changed.save('Original')
    monkeypatch.setattr(api,'get_retest_results',lambda:records)
    result=api.separate_failed_validations({'folder':'Original'})
    assert result['moved_ids']==['fail']
    assert portfolio.StrategyRecord.load('fail').data['folder']=='Revisar - Original'
    assert portfolio.StrategyRecord.load('fail').data['trades']==[{'pnl_usd':3}]
    assert portfolio.StrategyRecord.load('pass').data['folder']=='Original'
    assert portfolio.StrategyRecord.load('changed').data['folder']=='Original'


@pytest.mark.parametrize('workers',[0,2])
def test_identical_chromosomes_reuse_backtest_without_inflating_unique_trials(monkeypatch,workers):
    from backend.data_manager import data_manager
    from backend.indicator_audit import sample_frame
    monkeypatch.setattr(data_manager,'load_data',lambda *a,**k:sample_frame())
    engine=GeneticEngine();strategy,result,metrics=sample();calls=[]
    monkeypatch.setattr(engine,'create_random_strategy',lambda *a,**k:copy.deepcopy(strategy))
    def batch(population,*a,**k):calls.extend(population);return [copy.deepcopy(result) for _ in population]
    monkeypatch.setattr(engine,'_evaluate_batch',batch)
    engine.start_exploration(dict(search_mode='random',infinite_mode=False,num_combinations=6,population_size=6,
        parallel_workers=workers,enabled_indicators=['EMA'],enabled_entry_types=['MARKET'],enabled_exit_modes=['ATR_CLASSIC']))
    engine._thread.join(15)
    assert not engine.is_running
    assert engine.tested_count==6 and len(calls)==1 and engine.reused_evaluations==5
    assert len(engine.tested_hypotheses)==1

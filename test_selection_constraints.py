import pytest
from backend.genetic_engine import GeneticEngine, _pareto_rank_and_crowding, _worker_df_for
from backend.strategy import Strategy


def metrics(**overrides):
    return dict(total_trades=100,sharpe_ratio=.8,profit_factor=1.4,win_rate_pct=45,
                total_return_usd=1000,max_drawdown_pct=5,max_daily_loss_pct=1,**overrides)


def test_no_trade_zero_drawdown_does_not_beat_a_feasible_strategy():
    empty=metrics();empty.update(total_trades=0,sharpe_ratio=0,profit_factor=0,win_rate_pct=0,total_return_usd=0,max_drawdown_pct=0)
    # Reproduces the old unconstrained first front including the idle chromosome.
    assert _pareto_rank_and_crowding([(-9999,0,-4),(35,-5,-6)])[0]==[0,0]
    assert GeneticEngine.classification_distance(metrics(),{})==0
    assert GeneticEngine.classification_distance(empty,{})>0


def test_distance_obeys_user_thresholds_without_using_moving_dsr():
    good=metrics();good['dsr']=0
    assert GeneticEngine.classification_distance(good,{})==0
    assert GeneticEngine.classification_distance(good,{'min_trades':200})==.5
    assert GeneticEngine.classification_distance(good,{'min_sharpe':1})==pytest.approx(.2)
    assert GeneticEngine.classification_distance(good,{'prop_firm_filter':True,'prop_firm_daily_loss_pct':.5})>0


def test_missing_pair_never_uses_another_markets_history(monkeypatch):
    import backend.genetic_engine as module
    monkeypatch.setattr(module,'_WORKER_DFS',{'GBPUSD_1h':object()})
    strategy=Strategy(symbol='EURUSD',timeframe='15m')
    with pytest.raises(RuntimeError,match='EURUSD_15m'):_worker_df_for(strategy)
    with pytest.raises(RuntimeError,match='EURUSD_15m'):
        GeneticEngine()._evaluate_batch([strategy],{'GBPUSD_1h':object()},10000,{},0)


def test_dsr_benchmark_increases_with_search_and_can_be_exceeded():
    import numpy as np
    from backend.validation import ValidationSuite
    suite=ValidationSuite()
    assert suite.expected_max_sharpe(1000,.16)>suite.expected_max_sharpe(10,.16)
    # Symmetric observations let us check the sign at the exact benchmark.
    returns=np.tile([-.01,.01],1500)
    benchmark=suite.expected_max_sharpe(1000,.16)
    assert suite.calculate_dsr(benchmark,1000,.16,returns,periods_per_year=252)==.5
    assert suite.calculate_dsr(benchmark+1,1000,.16,returns,periods_per_year=252)>.99
    assert suite.calculate_dsr(.68,1426,.16,returns,periods_per_year=252)<.1


def test_parent_chromosomes_receive_worker_metrics_before_selection(monkeypatch):
    import numpy as np
    import pandas as pd
    from types import SimpleNamespace
    import backend.genetic_engine as module
    frame=pd.DataFrame({'Close':np.ones(100)},index=pd.date_range('2020-01-01',periods=100,freq='h'))
    monkeypatch.setattr(module.data_manager,'load_data',lambda *a,**kw:frame)
    engine=GeneticEngine();seen=[]
    def evaluate(population,*args,**kwargs):
        # Mimic serialized workers: return metrics without mutating chromosomes.
        return [SimpleNamespace(metrics=dict(metrics(),sortino_ratio=1,calmar_ratio=1,tn_score=40),
            daily_returns=np.tile([-.001,.002],50),trades=[],equity_curve=[],audit={}) for s in population]
    monkeypatch.setattr(engine,'_evaluate_batch',evaluate)
    crossover=engine.crossover
    def observe(a,b,generation):
        seen.extend([a.metrics['total_trades'],b.metrics['total_trades']])
        return crossover(a,b,generation)
    monkeypatch.setattr(engine,'crossover',observe)
    engine.start_exploration(dict(symbol='EURUSD',timeframe='1h',infinite_mode=False,
        generations=2,population_size=12,parallel_workers=0,validate_during_exploration=False,
        enabled_indicators=['EMA','RSI'],min_dsr=1))
    engine._thread.join(10)
    assert not engine.is_running
    assert seen and set(seen)=={100}
    assert not any('Error en la exploración' in line for line in engine.log_messages)


def test_backtest_and_admission_can_approve_a_strong_positive_control():
    """Synthetic trend is a plumbing control, never evidence of a market edge."""
    import numpy as np
    import pandas as pd
    from backend.backtester import Backtester
    from backend.strategy import Condition
    n=12000
    close=1.1+np.arange(n)*.00015+np.sin(np.arange(n)/10)*.0002
    frame=pd.DataFrame(dict(Open=close-.00015,High=close+.0002,Low=close-.0003,Close=close,Volume=1000),
        index=pd.date_range('2020-01-01',periods=n,freq='h'))
    strategy=Strategy(symbol='EURUSD',timeframe='1h',direction='LONG_ONLY',
        buy_conditions=[Condition('EMA',{'period':10},'GREATER_THAN',target_type='indicator',target_indicator='EMA',target_params={'period':30}),
                        Condition('RSI',{'period':14},'GREATER_THAN',target_value=50)],
        sell_conditions=[],entry_order_type='MARKET',exit_mode='ATR_CLASSIC',sl_atr=2,tp_atr=3,
        max_daily_loss_pct=0,max_account_loss_pct=0)
    result=Backtester().run_backtest(strategy,frame)
    engine=GeneticEngine()
    passed,_=engine._classify(result.metrics,{},[-.5,0,.5]*100,result.daily_returns)
    assert passed,result.metrics
    engine._ingest_result(strategy,result,result.metrics,passed,'tn_score',10,1,0,1)
    assert len(engine.get_candidates())==1
    assert engine.get_candidates()[0]['passed_filters'] is True


def test_rsi_distinguishes_persistent_gains_losses_and_flat_prices():
    import pandas as pd
    from backend.indicators import IndicatorEngine
    engine=IndicatorEngine()
    assert engine.rsi(pd.Series(range(60),dtype=float),14).iloc[-1]==100
    assert engine.rsi(pd.Series(range(60,0,-1),dtype=float),14).iloc[-1]==0
    assert engine.rsi(pd.Series([10.]*60),14).iloc[-1]==50

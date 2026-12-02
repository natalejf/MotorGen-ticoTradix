import threading
import time

import pytest

from backend.portfolio_engine import PortfolioEngine
from backend.portfolio import StrategyRecord


def wait_until(predicate, timeout=3):
    deadline=time.monotonic()+timeout
    while not predicate() and time.monotonic()<deadline:
        time.sleep(.01)
    assert predicate()


def pool():
    return [dict(strategy=dict(id=str(i),symbol=s,timeframe="1h")) for i,s in enumerate(["EURUSD","GBPUSD","USDJPY"])]


def test_stop_during_evaluation_keeps_truthful_status_and_blocks_restart(monkeypatch):
    engine=PortfolioEngine();entered=threading.Event();release=threading.Event()
    monkeypatch.setattr(StrategyRecord,"list_all",staticmethod(pool))
    def evaluate(*args,**kwargs):
        entered.set();release.wait(6)
        return {"metrics":{"diversification_score":100,"combined_sharpe":2,"tn_score":90}}
    monkeypatch.setattr(engine,"_evaluate_candidate",evaluate)
    engine.start_exploration({})
    try:
        assert entered.wait(2)
        original=engine.worker_thread
        engine.stop_exploration()
        assert engine.get_status()["is_running"]
        assert engine.get_status()["is_stopping"]
        with pytest.raises(RuntimeError):engine.start_exploration({})
        assert engine.worker_thread is original
        release.set();original.join(2)
        assert not original.is_alive()
        assert not engine.get_status()["is_running"]
        assert not engine.get_top_portfolios()  # No late result published after stop.
        engine.start_exploration({});engine.stop_exploration()
        assert not engine.worker_thread.is_alive()
    finally:
        release.set();engine.stop_exploration()


def test_failed_worker_resets_running_status(monkeypatch):
    engine=PortfolioEngine()
    def fail():raise ValueError("fixture")
    monkeypatch.setattr(StrategyRecord,"list_all",staticmethod(fail))
    engine.start_exploration({})
    engine.worker_thread.join(2)
    assert not engine.get_status()["is_running"]
    assert "ValueError" in engine.get_status()["error"]


def test_duplicate_saved_ids_and_minimum_larger_than_pool_do_not_stall(monkeypatch):
    engine=PortfolioEngine()
    items=pool()[:2]
    monkeypatch.setattr(StrategyRecord,"list_all",staticmethod(lambda:items+items))
    def evaluate(strats,**kwargs):
        assert len({s["strategy"]["id"] for s in strats})==2
        return {"metrics":{"diversification_score":100,"combined_sharpe":2,"tn_score":90}}
    monkeypatch.setattr(engine,"_evaluate_candidate",evaluate)
    engine.start_exploration({"min_strategies":5})
    try:
        wait_until(lambda:len(engine.get_top_portfolios())==1)
        engine.stop_exploration()
        assert not engine.worker_thread.is_alive()
        assert not engine.get_status()["error"]
    finally:engine.stop_exploration()

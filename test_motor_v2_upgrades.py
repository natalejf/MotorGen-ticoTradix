import time
import numpy as np
import pandas as pd
import pytest

from backend.strategy import Strategy, Condition
from backend.indicators import IndicatorEngine
from backend.backtester import Backtester
from backend.numba_kernels import NUMBA_AVAILABLE
from backend.genetic_engine import GeneticEngine, _pareto_rank_and_crowding, ALL_EXIT_MODES, ALL_ENTRY_TYPES
from backend.validation import ValidationSuite


def _make_ohlcv(n: int = 800, seed: int = 42) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2024-01-01", periods=n, freq="1h")
    rets = rng.normal(0.00005, 0.0012, size=n)
    close = 1.1000 * np.exp(np.cumsum(rets))
    open_ = np.roll(close, 1)
    open_[0] = 1.1000
    spread_hl = np.abs(rng.normal(0.0008, 0.0003, size=n))
    high = np.maximum(open_, close) + spread_hl
    low = np.minimum(open_, close) - spread_hl
    vol = rng.integers(500, 5000, size=n).astype(float)
    return pd.DataFrame(
        {"Open": open_, "High": high, "Low": low, "Close": close, "Volume": vol},
        index=dates,
    )


def _sample_strategy(exit_mode: str = "ATR_CLASSIC", entry_type: str = "MARKET") -> Strategy:
    s = Strategy(
        name=f"Test_{exit_mode}_{entry_type}",
        symbol="EURUSD",
        timeframe="1h",
        exit_mode=exit_mode,
        entry_order_type=entry_type,
        sl_atr=1.5,
        tp_atr=3.0,
    )
    s.buy_conditions = [Condition("RSI", {"period": 14}, "LESS_THAN", "value", 45.0)]
    s.sell_conditions = [Condition("RSI", {"period": 14}, "GREATER_THAN", "value", 55.0)]
    return s


# =============================================================================
# FASE 1: SPEED, FAST FINGERPRINT & NUMBA PARITY
# =============================================================================

def test_fast_df_fingerprint_detects_inplace_mutation():
    df = _make_ohlcv(200)
    fp1 = IndicatorEngine.df_fingerprint(df)
    fp2 = IndicatorEngine.df_fingerprint(df)
    assert fp1 == fp2
    df.iloc[100, df.columns.get_loc("Close")] += 0.005
    fp3 = IndicatorEngine.df_fingerprint(df)
    assert fp3 != fp1


def test_numba_indicator_kernels_match_reference():
    df = _make_ohlcv(300)
    ie = IndicatorEngine()

    # CCI mean-dev parity
    cci_fast = ie.cci(df, 20)
    tp = (df["High"] + df["Low"] + df["Close"]) / 3.0
    sma_tp = tp.rolling(20).mean()
    md_ref = tp.rolling(20).apply(lambda x: np.mean(np.abs(x - np.mean(x))), raw=True)
    cci_ref = ((tp - sma_tp) / (0.015 * md_ref.replace(0, np.nan))).fillna(0.0)
    np.testing.assert_allclose(cci_fast.values, cci_ref.values, rtol=1e-9, atol=1e-9)

    # Aroon parity
    up_f, dn_f, osc_f = ie.aroon(df, 14)
    up_ref = df["High"].rolling(15).apply(lambda x: float(np.argmax(x)) / 14.0 * 100.0, raw=True).fillna(50.0)
    dn_ref = df["Low"].rolling(15).apply(lambda x: float(np.argmin(x)) / 14.0 * 100.0, raw=True).fillna(50.0)
    np.testing.assert_allclose(up_f.values, up_ref.values, rtol=1e-9, atol=1e-9)
    np.testing.assert_allclose(dn_f.values, dn_ref.values, rtol=1e-9, atol=1e-9)
    np.testing.assert_allclose(osc_f.values, (up_ref - dn_ref).values, rtol=1e-9, atol=1e-9)

    # KAMA, SuperTrend, PSAR finite outputs
    kama_s = ie.kama(df["Close"], 10, 2, 30)
    st_tr, st_ln = ie.supertrend(df, 10, 3.0)
    psar_v, psar_d = ie.psar(df, 0.02, 0.2)
    assert len(kama_s) == len(df) and np.isfinite(kama_s.values).all()
    assert set(np.unique(st_tr.values)).issubset({-1.0, 1.0})
    assert set(np.unique(psar_d.values)).issubset({-1.0, 1.0})
    assert np.isfinite(psar_v.values).all()


@pytest.mark.parametrize("exit_mode", ALL_EXIT_MODES)
def test_backtester_lightweight_matches_full_all_exit_modes(exit_mode):
    df = _make_ohlcv(400)
    bt = Backtester()
    strat = _sample_strategy(exit_mode=exit_mode)
    full = bt.run_backtest(strat, df, initial_deposit=10000.0, lightweight=False)
    lite = bt.run_backtest(strat, df, initial_deposit=10000.0, lightweight=True)
    assert lite.metrics == full.metrics
    assert lite.trades == []
    assert lite.equity_curve == []


@pytest.mark.parametrize("modeling_mode", ["ohlc", "open_prices", "ohlc_m1", "tick"])
@pytest.mark.parametrize("entry_type", ALL_ENTRY_TYPES)
def test_backtester_modeling_and_entry_modes(modeling_mode, entry_type):
    df = _make_ohlcv(300)
    bt = Backtester()
    strat = _sample_strategy(exit_mode="TRAILING_ATR", entry_type=entry_type)
    res = bt.run_backtest(strat, df, initial_deposit=10000.0, modeling_mode=modeling_mode)
    assert "tn_score" in res.metrics
    assert res.metrics["max_drawdown_pct"] >= 0.0


def test_backtester_numba_speed():
    df = _make_ohlcv(1000)
    bt = Backtester()
    strat = _sample_strategy()
    # Warm-up
    bt.run_backtest(strat, df, lightweight=True)
    t0 = time.perf_counter()
    for _ in range(100):
        bt.run_backtest(strat, df, lightweight=True)
    elapsed = time.perf_counter() - t0
    assert NUMBA_AVAILABLE is True
    # 100 backtests over 1,000 bars should finish well under 1.5s when cached + Numba JIT
    assert elapsed < 1.5, f"Expected <1.5s for 100 backtests, got {elapsed:.3f}s"


# =============================================================================
# FASE 2: EVOLUTIONARY BRAIN (PARETO NSGA-II + ISLANDS + ANTI-BLOAT)
# =============================================================================

def test_pareto_non_dominated_sorting():
    # (fitness, -dd, -complexity) — higher is better for all 3
    objs = [
        (80.0, -5.0, -2.0),   # Front 0 (dominates idx 2)
        (60.0, -2.0, -1.0),   # Front 0 (better dd & complexity)
        (50.0, -10.0, -4.0),  # Dominated by idx 0 and idx 1
        (70.0, -4.0, -2.0),   # Front 0 (trade-off between 0 and 1)
    ]
    ranks, crowd = _pareto_rank_and_crowding(objs)
    assert ranks[0] == 0 and ranks[1] == 0 and ranks[3] == 0
    assert ranks[2] > 0
    assert crowd[0] == float("inf") or crowd[1] == float("inf")


def test_anti_bloat_complexity_penalty():
    ge = GeneticEngine()
    m = {"total_trades": 40, "tn_score": 80.0, "sharpe_ratio": 2.0}
    fit_simple = ge.calculate_fitness(m, objective="tn_score", complexity_count=2, complexity_penalty=0.03)
    fit_complex = ge.calculate_fitness(m, objective="tn_score", complexity_count=6, complexity_penalty=0.03)
    assert fit_simple == pytest.approx(80.0)
    assert fit_complex < fit_simple
    assert fit_complex == pytest.approx(80.0 * (1.0 - 0.03 * 4))


def test_genetic_engine_islands_pareto_telemetry(monkeypatch):
    from backend.data_manager import data_manager
    df = _make_ohlcv(400)
    monkeypatch.setattr(data_manager, "load_data", lambda *a, **k: df)

    engine = GeneticEngine()
    engine.start_exploration({
        "search_mode": "genetic",
        "infinite_mode": False,
        "generations": 3,
        "population_size": 18,
        "island_model": True,
        "num_islands": 3,
        "use_pareto": True,
        "complexity_penalty": 0.03,
        "enabled_indicators": ["RSI", "EMA", "MACD"],
        "enabled_entry_types": ["MARKET"],
        "enabled_exit_modes": ["ATR_CLASSIC"],
        "validate_during_exploration": False,
    })
    engine._thread.join(20)
    assert not engine.is_running
    st = engine.get_status()
    assert st["tested_count"] == 54
    assert st["islands_count"] == 3
    assert st["pareto_enabled"] is True
    assert st["pareto_front_size"] >= 1
    assert st["numba_enabled"] is True
    assert st["evals_per_sec"] > 0.0


# =============================================================================
# FASE 3: ROBUSTNESS (PARAMETER PLATEAU + VECTORIZED MONTE CARLO COST STRESS)
# =============================================================================

def test_parameter_plateau_and_cost_stress():
    df = _make_ohlcv(500)
    strat = _sample_strategy()
    vs = ValidationSuite()

    pl = vs.run_parameter_plateau(strat, df, initial_deposit=10000.0)
    assert pl["total_neighbors"] >= 6
    assert 0.0 <= pl["plateau_score"] <= 100.0
    assert pl["verdict"] in ("ROBUSTO", "MODERADO", "FRAGIL")
    assert len(pl["neighbors"]) == pl["total_neighbors"]

    bt = Backtester()
    res = bt.run_backtest(strat, df, initial_deposit=10000.0)
    mc = vs.run_monte_carlo(res.trades, initial_deposit=10000.0, n_simulations=500, strategy=strat, df=df, cost_stress_mult=1.5)
    assert mc["n_simulations"] == 500
    assert "cost_stress" in mc
    assert mc["cost_stress"]["multiplier"] == 1.5

    full = vs.run_full_retest({"strategy": strat.to_dict()}, df=df)
    assert "parameter_plateau" in full
    assert "cost_stress" in full["monte_carlo"]
    assert 0.0 <= full["robustness_score"] <= 100.0

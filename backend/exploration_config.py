from typing import Dict, List, Any, Optional
from pydantic import BaseModel,Field
from backend.genetic_engine import ALL_28_INDICATORS,ALL_ENTRY_TYPES,ALL_EXIT_MODES

class ExplorationConfigRequest(BaseModel):
    symbol: str = "EURUSD"
    timeframe: str = "1h"
    # Multi-symbol / multi-timeframe (fallback to symbol/timeframe if omitted)
    symbols: Optional[List[str]] = None
    timeframes: Optional[List[str]] = None
    # Exploration date range (inclusive; None = full history)
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    # K: % final de datos reservado como "examen sorpresa" (holdout), 0 = off
    holdout_pct: float = 0.0
    # F: modo multi-timeframe — "separate" (un algo por TF) | "combined" (TF bajo + confirmación TF alto)
    mtf_mode: str = "separate"
    # G: Averaging config (TN averagingConfig)
    averaging_config: Optional[Dict[str, Any]] = None
    search_mode: str = "genetic"  # "genetic" | "random"
    initial_deposit: float = 10000.0
    objective: str = "tn_score"
    infinite_mode: bool = True
    generations: int = 0
    population_size: int = 30
    num_combinations: int = 10000  # budget for random mode
    enabled_indicators: List[str] = list(ALL_28_INDICATORS.keys())
    enabled_operators: Optional[List[str]] = None
    enabled_entry_types: List[str] = ALL_ENTRY_TYPES
    enabled_exit_modes: List[str] = ALL_EXIT_MODES
    # User-edited per-parameter sweep ranges {IND: {param: {from, step, to}}}
    indicator_ranges: Optional[Dict[str, Any]] = None
    # User-edited exit/risk sweep ranges {param: {from, step, to}}
    exit_ranges: Optional[Dict[str, Any]] = None
    min_win_rate: float = 35.0
    min_trades: int = 50
    max_drawdown: float = 20.0
    min_net_profit_usd: float = 0.0
    min_sharpe: float = 0.6
    min_profit_factor: float = 1.2
    min_dsr: float = Field(default=0.5,ge=0,le=1)
    dsr_fallback: bool = True
    max_candidates: Optional[int] = None

    # Backtest modeling & costs
    modeling_mode: str = "ohlc"  # "ohlc" | "open_prices" | "ohlc_m1" | "tick"
    spread_pips: Optional[float] = None
    slippage_pips: Optional[float] = None
    commission_per_lot: Optional[float] = None
    swap_long: Optional[float] = None
    swap_short: Optional[float] = None
    parallel_workers: int = 0  # 0 = serial

    # Risk management & Position sizing
    sizing_mode: str = "FIXED_RISK"  # "FIXED_RISK", "FIXED_LOT", "FIXED_CASH", "MARTINGALE", "ANTI_MARTINGALE"
    risk_per_trade_pct: float = 1.0
    fixed_lot: float = 0.01
    fixed_cash_risk: float = 100.0
    martingale_mult: float = 1.5
    risk_multiplier: float = 1.0
    fixed_rr: float = 0.0
    reward_risk_ratio: float = 0.0

    # Full risk rules (0 / defaults = free to vary in generation)
    max_daily_loss_pct: float = 0.0
    max_weekly_loss_pct: float = 0.0
    max_monthly_loss_pct: float = 0.0
    max_account_loss_pct: float = 0.0
    max_daily_gain_pct: float = 0.0
    max_weekly_gain_pct: float = 0.0
    max_monthly_gain_pct: float = 0.0
    max_account_gain_pct: float = 0.0
    max_consecutive_wins: int = 0
    max_consecutive_losses: int = 0
    max_daily_trades: int = 4
    max_open_trades: int = 1

    # Time rules
    no_new_trades_friday: bool = False
    no_monday_open: bool = False
    avoid_rollover: bool = False
    close_before_ny_close: bool = False
    close_before_weekend: bool = True

    # Multi-indicator synergy
    min_indicators_per_strategy: int = Field(default=2,ge=2,le=5)
    max_indicators_per_strategy: int = Field(default=5,ge=2,le=5)

    # Prop Firm Challenge Filter
    prop_firm_filter: bool = False
    prop_firm_daily_loss_pct: float = Field(default=4.0,gt=0,le=100)
    prop_firm_total_dd_pct: float = Field(default=8.0,gt=0,le=100)
    prop_firm_target_pct: float = Field(default=8.0,gt=0,le=100)

    # Challenge simulation during exploration (runs when prop_firm_filter on or objective=pass_rate)
    challenge_capital: float = 10000.0
    challenge_min_trading_days: int = 5
    challenge_simulations: int = 10
    challenge_min_pass_rate: float = 0.0  # 0 = never rejects on pass rate

    # Direction filter (BOTH, LONG_ONLY, SHORT_ONLY)
    direction: str = "BOTH"

    # Additional validators during exploration (TN: "ejecutar validadores adicionales")
    validate_during_exploration: bool = False
    wf_top_n: int = 10            # 1..50: WF sobre los N mejores aceptados
    mv_top_n: int = 5             # 1..10: Multiverso sobre los N mejores aceptados
    wf_mode: str = "validation"   # "validation" | "reoptimization"
    wf_reopt_depth: str = "standard"
    wf_windows: int = 4
    wf_test_ratio: float = 0.25
    wf_min_wfe: float = 0.5
    wf_min_pass_rate: float = 60.0
    wf_min_oos_sharpe: float = 0.5
    mv_universes: int = 25        # ligero para exploración (80 en retest manual)
    mv_preset: str = "balanced"
    mv_regimes: int = 3

    # Evolutionary Brain v2 (Island Model + Pareto NSGA-II + Anti-Bloat)
    island_model: bool = True
    num_islands: int = 3
    migration_interval: int = 5
    use_pareto: bool = True
    complexity_penalty: float = 0.03

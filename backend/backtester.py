"""
High-Speed Vectorized & Event-Driven Backtester for TradingNote Genetic Engine Replica
Simulates strategy trades with realistic broker execution:
- Spread, slippage, commission, swap
- 9 exit modes: ATR, Pips, %, Trailing, Breakeven, Swing, Time, Partial TP, ATR smoothed
- Full risk rules: daily/weekly/monthly loss & gain caps, consecutive limits, R:R min
- Session & time filters: Sydney/Tokyo/London/NY overlaps, Friday/Monday/rollover rules
- Modeling modes: open_prices (fast pre-filter) and ohlc (default)
- Content-fingerprint signal caching for rapid genetic exploration
"""

import math
import numpy as np
import pandas as pd
from typing import Dict, List, Tuple, Any, Optional
from backend.indicators import indicator_engine
from backend.strategy import Strategy, Condition
from backend.data_manager import ALL_SYMBOLS as SUPPORTED_SYMBOLS
from backend.numba_kernels import (
    NUMBA_AVAILABLE,
    EXIT_MODE_MAP,
    ENTRY_TYPE_MAP,
    SIZING_MODE_MAP,
    MODELING_MODE_MAP,
    AVG_MODE_MAP,
    AVG_UNIT_MAP,
    REASON_LABELS,
    simulate_backtest_numba,
)

class BacktestResult:
    def __init__(
        self,
        strategy_id: str,
        metrics: Dict[str, Any],
        equity_curve: List[Dict[str, Any]],
        trades: List[Dict[str, Any]],
        drawdown_curve: List[Dict[str, Any]],
        audit: Optional[Dict[str, Any]] = None,
        daily_returns=None,
    ):
        self.strategy_id = strategy_id
        self.metrics = metrics
        self.equity_curve = equity_curve
        self.trades = trades
        self.drawdown_curve = drawdown_curve
        self.audit = audit or {}
        self.daily_returns = np.asarray(daily_returns if daily_returns is not None else [],dtype=float)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "strategy_id": self.strategy_id,
            "metrics": self.metrics,
            "equity_curve": self.equity_curve,
            "trades": self.trades,
            "drawdown_curve": self.drawdown_curve,
            "audit": self.audit,
            "daily_returns": self.daily_returns.tolist(),
        }


class Backtester:
    def __init__(self, default_initial_deposit: float = 10000.0):
        self.default_initial_deposit = default_initial_deposit
        # Signal array cache: (df_fp, cond_fingerprint) -> bool ndarray
        self._sig_cache: Dict[Tuple, np.ndarray] = {}
        self._sig_max = 16384
        # Pre-extracted contiguous OHLC + calendar arrays cache per DataFrame fingerprint
        self._bar_cache: Dict[Tuple, Dict[str, Any]] = {}
        self._bar_cache_max = 128

    def _get_bar_arrays(self, df: pd.DataFrame) -> Dict[str, Any]:
        fp = indicator_engine.df_fingerprint(df)
        cached = self._bar_cache.get(fp)
        if cached is not None:
            return cached
        idx = df.index
        n = len(df)
        opens = np.ascontiguousarray(df["Open"].to_numpy(dtype=np.float64))
        highs = np.ascontiguousarray(df["High"].to_numpy(dtype=np.float64))
        lows = np.ascontiguousarray(df["Low"].to_numpy(dtype=np.float64))
        closes = np.ascontiguousarray(df["Close"].to_numpy(dtype=np.float64))
        years = idx.year.to_numpy(dtype=np.int64)
        months = idx.month.to_numpy(dtype=np.int64)
        days = idx.day.to_numpy(dtype=np.int64)
        day_ids = np.ascontiguousarray(years * 10000 + months * 100 + days, dtype=np.int64)
        iso = idx.isocalendar()
        week_ids = np.ascontiguousarray(
            iso.year.to_numpy(dtype=np.int64) * 100 + iso.week.to_numpy(dtype=np.int64),
            dtype=np.int64,
        )
        month_ids = np.ascontiguousarray(years * 12 + months, dtype=np.int64)
        weekdays = np.ascontiguousarray(idx.weekday.to_numpy(dtype=np.int8))
        hours = np.ascontiguousarray(idx.hour.to_numpy(dtype=np.int8))
        time_strs = [str(t) for t in idx]
        days_span = max((idx[-1] - idx[0]).days, 1) if n > 1 else 1
        entry = {
            "opens": opens,
            "highs": highs,
            "lows": lows,
            "closes": closes,
            "day_ids": day_ids,
            "week_ids": week_ids,
            "month_ids": month_ids,
            "weekdays": weekdays,
            "hours": hours,
            "time_strs": time_strs,
            "days_span": days_span,
        }
        if len(self._bar_cache) >= self._bar_cache_max:
            for k in list(self._bar_cache.keys())[: max(1, self._bar_cache_max // 4)]:
                del self._bar_cache[k]
        self._bar_cache[fp] = entry
        return entry

    # ------------------------------------------------------------------
    # CONDITION EVALUATION (with signal caching)
    # ------------------------------------------------------------------
    def _cond_key(self, df: pd.DataFrame, cond: Condition) -> Tuple:
        return (
            indicator_engine.df_fingerprint(df),
            cond.indicator,
            tuple(sorted((cond.params or {}).items(), key=lambda x: str(x[0]))),
            cond.operator,
            cond.target_type,
            round(float(cond.target_value), 8) if cond.target_type == "value" else None,
            cond.target_indicator,
            tuple(sorted((cond.target_params or {}).items(), key=lambda x: str(x[0]))),
        )

    def evaluate_condition(self, df: pd.DataFrame, cond: Condition, is_buy: bool) -> np.ndarray:
        """Evaluates a single Condition into a boolean NumPy array (cached)."""
        key = self._cond_key(df, cond)
        hit = self._sig_cache.get(key)
        if hit is not None:
            return hit
        arr = self._evaluate_condition_raw(df, cond, is_buy)
        if len(self._sig_cache) >= self._sig_max:
            for k in list(self._sig_cache.keys())[: max(1, self._sig_max // 4)]:
                del self._sig_cache[k]
        self._sig_cache[key] = arr
        return arr

    def clear_signal_cache(self):
        self._sig_cache.clear()

    def _evaluate_condition_raw(self, df: pd.DataFrame, cond: Condition, is_buy: bool, return_indicator=False) -> np.ndarray:
        ind_name = cond.indicator.upper()
        p = cond.params
        c_series = df["Close"]

        # 1. Resolve Primary Indicator
        if ind_name == "EMA":
            s1 = indicator_engine.ema(c_series, p.get("period", 50))
        elif ind_name == "SMA":
            s1 = indicator_engine.sma(c_series, p.get("period", 50))
        elif ind_name == "DEMA":
            s1 = indicator_engine.dema(c_series, p.get("period", 21))
        elif ind_name == "TEMA":
            s1 = indicator_engine.tema(c_series, p.get("period", 21))
        elif ind_name == "HMA":
            s1 = indicator_engine.hma(c_series, p.get("period", 9))
        elif ind_name == "WMA":
            s1 = indicator_engine.wma(c_series, p.get("period", 20))
        elif ind_name == "KAMA":
            s1 = indicator_engine.kama(c_series, p.get("period", 10),p.get("fast",2),p.get("slow",30))
        elif ind_name == "RSI":
            s1 = indicator_engine.rsi(c_series, p.get("period", 14))
        elif ind_name == "MACD":
            m, s, h = indicator_engine.macd(c_series, p.get("fast", 12), p.get("slow", 26), p.get("signal", 9))
            sub = p.get("sub", "hist")
            s1 = h if sub == "hist" else (m if sub == "macd" else s)
        elif ind_name == "STOCHASTIC":
            k, d = indicator_engine.stochastic(df, p.get("k_period", 14), p.get("d_period", 3))
            s1 = k if p.get("sub", "k") == "k" else d
        elif ind_name == "SUPERTREND":
            trend, line = indicator_engine.supertrend(df, p.get("period", 10), p.get("multiplier", 3.0))
            if cond.operator in ["BULLISH", "BEARISH"]:
                return (trend == 1).values if cond.operator == "BULLISH" else (trend == -1).values
            s1 = c_series - line
        elif ind_name == "BOLLINGER":
            upper, mid, lower, pb = indicator_engine.bollinger_bands(c_series, p.get("period", 20), p.get("std_dev", 2.0))
            sub = p.get("sub", "pct_b")
            s1 = pb if sub == "pct_b" else (upper if sub == "upper" else (lower if sub == "lower" else mid))
        elif ind_name == "KELTNER":
            upper, mid, lower = indicator_engine.keltner_channel(df, p.get("period", 20), p.get("multiplier", 1.5))
            s1 = c_series - mid
        elif ind_name == "DONCHIAN":
            upper, mid, lower = indicator_engine.donchian_channel(df, p.get("period", 20))
            s1 = c_series - mid
        elif ind_name == "STDDEV":
            s1 = indicator_engine.std_dev(c_series, p.get("period", 20))
        elif ind_name == "CCI":
            s1 = indicator_engine.cci(df, p.get("period", 20))
        elif ind_name == "ROC":
            s1 = indicator_engine.roc(c_series, p.get("period", 12))
        elif ind_name == "WILLIAMS_R":
            s1 = indicator_engine.williams_r(df, p.get("period", 14))
        elif ind_name == "RCI":
            s1 = indicator_engine.rci(c_series, p.get("period", 9))
        elif ind_name == "ADX":
            adx, pdi, mdi = indicator_engine.adx(df, p.get("period", 14))
            sub = p.get("sub", "adx")
            s1 = adx if sub == "adx" else (pdi if sub == "pdi" else mdi)
        elif ind_name == "PSAR":
            val, direction = indicator_engine.psar(df, p.get("step", 0.02), p.get("max_step", 0.2))
            if cond.operator in ["BULLISH", "BEARISH"]:
                return (direction == 1).values if cond.operator == "BULLISH" else (direction == -1).values
            s1 = c_series - val
        elif ind_name == "AROON":
            up, down, osc = indicator_engine.aroon(df, p.get("period", 14))
            s1 = osc
        elif ind_name == "ICHIMOKU":
            ichi = indicator_engine.ichimoku(df,p.get("tenkan_p",9),p.get("kijun_p",26),p.get("span_b_p",52))
            sub = p.get("sub", "kijun")
            s1 = c_series - ichi.get(sub, ichi["kijun"])
        elif ind_name == "HIGHEST":
            s1 = indicator_engine.highest(df, p.get("period", 20))
        elif ind_name == "LOWEST":
            s1 = indicator_engine.lowest(df, p.get("period", 20))
        elif ind_name == "PIVOT_POINTS":
            piv = indicator_engine.pivot_points(df)
            sub = p.get("sub", "pp")
            s1 = piv.get(sub, piv["pp"])
        elif ind_name == "VWAP":
            s1 = indicator_engine.vwap(df)
        elif ind_name.startswith("MACRO_"):
            # FRED macro context column aligned anti-lookahead (MACRO_{ID})
            col = f"MACRO_{ind_name[6:]}"
            if col in df.columns:
                s1 = df[col]
            else:
                # Missing macro is unavailable information, never a synthetic zero.
                s1 = pd.Series(np.nan, index=df.index)
        elif ind_name == "VOLUME_SMA":
            s1 = indicator_engine.volume_sma(df, p.get("period", 20))
        elif ind_name == "OBV":
            s1 = indicator_engine.obv(df, p.get("signal", 20))
        elif ind_name == "CMF":
            s1 = indicator_engine.cmf(df, p.get("period", 20))
        elif ind_name == "MFI":
            s1 = indicator_engine.mfi(df, p.get("period", 14))
        elif ind_name == "ATR":
            s1 = indicator_engine.atr(df, p.get("period", 14))
        elif ind_name == "PRICE":
            s1 = c_series
        else:
            raise ValueError(f'Indicador no admitido: {ind_name}')

        if return_indicator:
            return s1

        # 2. Resolve Target / Secondary
        if cond.target_type == "value":
            s2 = cond.target_value
            is_scalar = True
        else:
            t_name = (cond.target_indicator or "EMA").upper()
            tp = cond.target_params
            if t_name == "EMA":
                s2 = indicator_engine.ema(c_series, tp.get("period", 200))
            elif t_name == "SMA":
                s2 = indicator_engine.sma(c_series, tp.get("period", 200))
            elif t_name == "PRICE":
                s2 = c_series
            elif t_name == "VWAP":
                s2 = indicator_engine.vwap(df)
            else:
                target=Condition(t_name,tp,"GREATER_THAN")
                s2=self._evaluate_condition_raw(df,target,is_buy,return_indicator=True)
            is_scalar = False

        v1 = s1.values if isinstance(s1, pd.Series) else np.asarray(s1)
        v2 = s2.values if isinstance(s2, pd.Series) else s2

        op = cond.operator.upper()
        if op == "GREATER_THAN":
            return v1 > v2
        elif op == "LESS_THAN":
            return v1 < v2
        elif op == "EQUAL_TO":
            return np.isclose(v1, v2, rtol=1e-5, atol=1e-8)
        elif op == "CROSS_ABOVE":
            if is_scalar:
                prev_v1 = np.roll(v1, 1)
                prev_v1[0] = v1[0]
                return (prev_v1 <= v2) & (v1 > v2)
            else:
                prev_v1 = np.roll(v1, 1)
                prev_v2 = np.roll(v2, 1)
                prev_v1[0], prev_v2[0] = v1[0], v2[0]
                return (prev_v1 <= prev_v2) & (v1 > v2)
        elif op == "CROSS_BELOW":
            if is_scalar:
                prev_v1 = np.roll(v1, 1)
                prev_v1[0] = v1[0]
                return (prev_v1 >= v2) & (v1 < v2)
            else:
                prev_v1 = np.roll(v1, 1)
                prev_v2 = np.roll(v2, 1)
                prev_v1[0], prev_v2[0] = v1[0], v2[0]
                return (prev_v1 >= prev_v2) & (v1 < v2)
        elif op == "CROSS_BOTH":
            # Cruza en cualquier sentido durante la barra (TN: "cruza ambos")
            if is_scalar:
                prev_v1 = np.roll(v1, 1)
                prev_v1[0] = v1[0]
                return ((prev_v1 <= v2) & (v1 > v2)) | ((prev_v1 >= v2) & (v1 < v2))
            else:
                prev_v1 = np.roll(v1, 1)
                prev_v2 = np.roll(v2, 1)
                prev_v1[0], prev_v2[0] = v1[0], v2[0]
                return ((prev_v1 <= prev_v2) & (v1 > v2)) | ((prev_v1 >= prev_v2) & (v1 < v2))
        elif op in ("PRICE_ABOVE", "PRICE_BELOW"):
            # TN 'price_above'/'price_below': el PRECIO respecto al indicador.
            # Para HIGHEST/LOWEST se compara contra la ventana ANTERIOR (breakout:
            # close > máximo de las N velas previas, sin incluir la barra actual).
            close_arr = c_series.values
            ref = v1
            if ind_name in ("HIGHEST", "LOWEST"):
                ref = np.roll(v1, 1)
                ref[0] = v1[0]
            return close_arr > ref if op == "PRICE_ABOVE" else close_arr < ref
        elif op == "BULLISH":
            return v1 > 0
        elif op == "BEARISH":
            return v1 < 0
        else:
            raise ValueError(f'Operador no admitido: {op}')

    # ------------------------------------------------------------------
    # SIGNAL ARRAYS (sessions, direction, time rules)
    # ------------------------------------------------------------------
    def generate_signal_arrays(self, df: pd.DataFrame, strategy: Strategy) -> Tuple[np.ndarray, np.ndarray]:
        from backend.volume_data import VOLUME_INDICATORS,require_volume
        if VOLUME_INDICATORS.intersection(strategy.get_used_indicators()):require_volume(df)
        n = len(df)
        buy_signals = np.ones(n, dtype=bool) if strategy.buy_conditions else np.zeros(n, dtype=bool)
        for cond in strategy.buy_conditions:
            buy_signals = buy_signals & self.evaluate_condition(df, cond, is_buy=True)

        sell_signals = np.ones(n, dtype=bool) if strategy.sell_conditions else np.zeros(n, dtype=bool)
        for cond in strategy.sell_conditions:
            sell_signals = sell_signals & self.evaluate_condition(df, cond, is_buy=False)

        if strategy.direction == "LONG_ONLY":
            sell_signals[:] = False
        elif strategy.direction == "SHORT_ONLY":
            buy_signals[:] = False

        # Session filter
        if strategy.session_filter != "ALL":
            hours = df.index.hour.values
            if strategy.session_filter == "SYDNEY":
                mask = (hours >= 21) | (hours < 6)
            elif strategy.session_filter == "TOKYO":
                mask = (hours >= 0) & (hours < 9)
            elif strategy.session_filter == "OVERLAP_TOKYO_LDN":
                mask = (hours >= 7) & (hours < 9)
            elif strategy.session_filter == "LONDON":
                mask = (hours >= 7) & (hours < 16)
            elif strategy.session_filter == "NEW_YORK":
                mask = (hours >= 12) & (hours < 21)
            elif strategy.session_filter == "OVERLAP_LDN_NY":
                mask = (hours >= 12) & (hours < 16)
            else:
                mask = np.ones(n, dtype=bool)
            buy_signals = buy_signals & mask
            sell_signals = sell_signals & mask

        # Time rules applied to ENTRIES
        weekdays = df.index.weekday.values  # 0=Mon .. 4=Fri
        hours = df.index.hour.values
        minutes = df.index.minute.values

        if getattr(strategy, "no_new_trades_friday", False):
            fri = weekdays == 4
            buy_signals = buy_signals & ~fri
            sell_signals = sell_signals & ~fri

        if getattr(strategy, "no_monday_open", False):
            # No entries until 01:00 UTC Monday
            mon_early = (weekdays == 0) & (hours < 1)
            buy_signals = buy_signals & ~mon_early
            sell_signals = sell_signals & ~mon_early

        if getattr(strategy, "avoid_rollover", False):
            # 20:55 - 21:10 UTC daily
            rollover = (hours == 20) & (minutes >= 55) | (hours == 21) & (minutes <= 10)
            buy_signals = buy_signals & ~rollover
            sell_signals = sell_signals & ~rollover

        return buy_signals, sell_signals

    # ------------------------------------------------------------------
    # MAIN BACKTEST
    # ------------------------------------------------------------------
    def run_backtest(
        self,
        strategy: Strategy,
        df: pd.DataFrame,
        initial_deposit: Optional[float] = None,
        custom_spread_pips: Optional[float] = None,
        custom_slippage_pips: float = 0.5,
        commission_per_lot: float = 5.0,
        swap_long_per_lot: float = 0.0,
        swap_short_per_lot: float = 0.0,
        modeling_mode: str = "ohlc",  # "ohlc" | "open_prices" | "ohlc_m1" | "tick"
        htf_df: Optional[pd.DataFrame] = None,  # F: df del TF superior (confirmación MTF)
        lightweight: bool = False,
    ) -> BacktestResult:
        """
        Executes simulated backtest bar-by-bar using Numba JIT kernel.
        modeling_mode:
          - ohlc: detect SL/TP touch inside bar via High/Low (default)
          - open_prices: evaluate exits only at bar open (fast pre-filter)
          - ohlc_m1: intra-bar sequential path (O->L->H->C bullish, O->H->L->C bearish)
            with 4 sub-steps per leg; resolves same-bar SL/TP touch order deterministically
          - tick: same intra-bar path with 10 sub-steps per leg (finest resolution)
        Entries keep bar-level fills (open/limit/stop) in all modes.
        When lightweight=True, skips building trade/equity dict lists (metrics remain identical).
        """
        capital = float(initial_deposit or self.default_initial_deposit)
        sym_meta = df.attrs.get('symbol_metadata') or SUPPORTED_SYMBOLS.get(strategy.symbol, {
            "pip_size": 0.0001, "point_value": 100000.0, "default_spread": 0.00015, "digits": 5
        })
        if df.attrs.get('data_source'):
            strategy.data_source = df.attrs['data_source']
        pip_size = float(sym_meta["pip_size"])
        point_val = float(sym_meta["point_value"])
        digits = int(sym_meta.get("digits", 5))
        spread = (float(custom_spread_pips) * pip_size) if custom_spread_pips is not None else float(sym_meta["default_spread"])
        slippage = float(custom_slippage_pips) * pip_size

        exit_mode = getattr(strategy, "exit_mode", "ATR_CLASSIC")
        use_smoothed = (exit_mode == "ATR_SMOOTHED")
        atr_series = np.ascontiguousarray(
            (indicator_engine.atr_smoothed(df, 14, 50) if use_smoothed else indicator_engine.atr(df, 14)).to_numpy(dtype=np.float64)
        )
        bars = self._get_bar_arrays(df)
        opens = bars["opens"]
        highs = bars["highs"]
        lows = bars["lows"]
        closes = bars["closes"]
        day_ids = bars["day_ids"]
        week_ids = bars["week_ids"]
        month_ids = bars["month_ids"]
        weekdays = bars["weekdays"]
        hours = bars["hours"]
        time_strs = bars["time_strs"]
        days_span = bars["days_span"]
        n = len(df)

        # Precompute structural swing levels (rolling min/max of lows/highs)
        has_swing = (exit_mode == "STRUCTURE_SWING")
        if has_swing:
            wb = max(2, int(getattr(strategy, "swing_bars", 15)))
            swing_lo = np.ascontiguousarray(pd.Series(lows).rolling(wb, min_periods=1).min().to_numpy(dtype=np.float64))
            swing_hi = np.ascontiguousarray(pd.Series(highs).rolling(wb, min_periods=1).max().to_numpy(dtype=np.float64))
        else:
            swing_lo = np.empty(0, dtype=np.float64)
            swing_hi = np.empty(0, dtype=np.float64)

        buy_signals, sell_signals = self.generate_signal_arrays(df, strategy)

        # F: Multi-timeframe combinado — la entrada en el TF bajo exige confirmación
        # de la MISMA estrategia en el TF superior, usando solo barras HTF ya CERRADAS
        # (anti-lookahead: se resta la duración de la vela HTF antes de alinear).
        mtf_tf = getattr(strategy, "mtf_timeframe", None)
        if mtf_tf and htf_df is None:
            from backend.execution_contract import TF_SECONDS
            if TF_SECONDS.get(mtf_tf,0)<=TF_SECONDS.get(strategy.timeframe,0):
                raise ValueError('La confirmación MTF requiere una temporalidad superior.')
            htf_df=df.resample(pd.Timedelta(seconds=TF_SECONDS[mtf_tf]),origin='epoch',label='left',closed='left').agg(
                {'Open':'first','High':'max','Low':'min','Close':'last','Volume':'sum'}).dropna()
            htf_df.attrs=dict(df.attrs)
        if mtf_tf and len(htf_df)<2:
            raise ValueError('No hay suficientes velas de confirmación MTF para validar esta ventana.')
        if mtf_tf and htf_df is not None and len(htf_df) >= 2:
            h_buy, h_sell = self.generate_signal_arrays(htf_df, strategy)
            from backend.execution_contract import align_higher_signals
            h_buy_al, h_sell_al = align_higher_signals(df.index, strategy.timeframe,
                htf_df.index, mtf_tf, h_buy, h_sell)
            buy_signals = buy_signals & h_buy_al
            sell_signals = sell_signals & h_sell_al

        buy_arr = np.ascontiguousarray(buy_signals, dtype=np.bool_)
        sell_arr = np.ascontiguousarray(sell_signals, dtype=np.bool_)

        modeling_code = MODELING_MODE_MAP.get(modeling_mode, 0)
        exit_code = EXIT_MODE_MAP.get(exit_mode, 0)
        entry_code = ENTRY_TYPE_MAP.get(getattr(strategy, "entry_order_type", "MARKET"), 0)
        sizing_code = SIZING_MODE_MAP.get(getattr(strategy, "sizing_mode", "FIXED_RISK"), 0)
        avg_mode_code = AVG_MODE_MAP.get(getattr(strategy, "avg_mode", "dca"), 0)
        avg_unit_code = AVG_UNIT_MAP.get(getattr(strategy, "avg_spacing_unit", "atr"), 0)

        (
            balance,
            max_drawdown_usd,
            max_drawdown_pct,
            max_consec_wins,
            max_consec_losses,
            tr_dir,
            tr_entry_idx,
            tr_exit_idx,
            tr_entry_price,
            tr_exit_price,
            tr_size,
            tr_pnl,
            tr_pips,
            tr_bars,
            tr_reason,
            tr_bal_after,
            tr_avg_levels,
            eq_idx,
            eq_vals,
            bal_vals,
            dd_vals,
        ) = simulate_backtest_numba(
            opens, highs, lows, closes,
            atr_series, swing_lo, swing_hi, has_swing,
            buy_arr, sell_arr,
            day_ids, week_ids, month_ids, weekdays, hours,
            capital, pip_size, point_val, spread, slippage,
            float(commission_per_lot), float(swap_long_per_lot), float(swap_short_per_lot),
            modeling_code, exit_code, entry_code, sizing_code,
            float(getattr(strategy, "sl_atr", 1.5)),
            float(getattr(strategy, "tp_atr", 3.0)),
            float(getattr(strategy, "sl_pips", 30.0)),
            float(getattr(strategy, "tp_pips", 60.0)),
            float(getattr(strategy, "sl_pct", 1.0)),
            float(getattr(strategy, "tp_pct", 2.0)),
            float(getattr(strategy, "sl_smooth_mult", 1.5)),
            float(getattr(strategy, "tp_smooth_mult", 3.0)),
            float(getattr(strategy, "trail_atr", 1.5)),
            float(getattr(strategy, "be_atr", 1.0)),
            int(getattr(strategy, "max_bars", 20)),
            float(getattr(strategy, "partial_tp1_atr", 1.5)),
            float(getattr(strategy, "partial_tp2_atr", 3.0)),
            float(getattr(strategy, "partial_pct", 50.0)),
            bool(getattr(strategy, "modifier_trailing", False)),
            bool(getattr(strategy, "modifier_breakeven", False)),
            float(getattr(strategy, "fixed_rr", 0.0) or 0.0),
            float(getattr(strategy, "reward_risk_ratio", 0.0) or 0.0),
            float(getattr(strategy, "fixed_lot", 0.01)),
            float(getattr(strategy, "fixed_cash_risk", 100.0)),
            float(getattr(strategy, "risk_per_trade_pct", 1.0)),
            float(getattr(strategy, "risk_multiplier", 1.0) or 1.0),
            float(getattr(strategy, "martingale_mult", 1.5)),
            bool(getattr(strategy, "close_before_weekend", True)),
            bool(getattr(strategy, "close_before_ny_close", False)),
            float(getattr(strategy, "max_daily_loss_pct", 0.0) or 0.0),
            float(getattr(strategy, "max_daily_gain_pct", 0.0) or 0.0),
            float(getattr(strategy, "max_weekly_loss_pct", 0.0) or 0.0),
            float(getattr(strategy, "max_weekly_gain_pct", 0.0) or 0.0),
            float(getattr(strategy, "max_monthly_loss_pct", 0.0) or 0.0),
            float(getattr(strategy, "max_monthly_gain_pct", 0.0) or 0.0),
            float(getattr(strategy, "max_account_loss_pct", 0.0) or 0.0),
            float(getattr(strategy, "max_account_gain_pct", 0.0) or 0.0),
            int(getattr(strategy, "max_consecutive_wins", 0) or 0),
            int(getattr(strategy, "max_consecutive_losses", 0) or 0),
            int(getattr(strategy, "max_daily_trades", 4) or 4),
            bool(getattr(strategy, "avg_enabled", False)),
            int(getattr(strategy, "avg_max_levels", 0) or 0),
            avg_unit_code,
            float(getattr(strategy, "avg_spacing_value", 1.0) or 1.0),
            avg_mode_code,
            float(getattr(strategy, "avg_size_multiplier", 1.0) or 1.0),
            bool(getattr(strategy, "avg_recompute_stop", False)),
        )

        # Preserve extrema when reducing chart payload. Statistics below use the
        # full numerical curve, independently of presentation sampling.
        chart_indices = {0, len(eq_idx)-1}
        stride = max(1, len(eq_idx)//250)
        for start in range(0,len(eq_idx),stride):
            end=min(len(eq_idx),start+stride)
            chart_indices.update((start,end-1,start+int(np.argmin(eq_vals[start:end])),
                                  start+int(np.argmax(eq_vals[start:end]))))
        # Keep the actual peak/valley pairs responsible for both DD metrics.
        running_peak=np.maximum.accumulate(eq_vals)
        for valley in (int(np.argmin(dd_vals)),int(np.argmax(running_peak-eq_vals))):
            chart_indices.update((valley,int(np.argmax(eq_vals[:valley+1]))))
        chart_indices=sorted(chart_indices)
        # Reconstruct output lists (skipped in lightweight mode for max speed)
        total_trades = len(tr_pnl)
        if lightweight:
            equity_curve: List[Dict[str, Any]] = []
            drawdown_curve: List[Dict[str, Any]] = []
            trades: List[Dict[str, Any]] = []
        else:
            equity_curve = [
                {
                    "time": time_strs[int(eq_idx[k])],
                    "equity": round(float(eq_vals[k]), 2),
                    "balance": round(float(bal_vals[k]), 2),
                }
                for k in chart_indices
            ]
            drawdown_curve = [
                {
                    "time": time_strs[int(eq_idx[k])],
                    "drawdown_pct": round(float(dd_vals[k]), 2),
                }
                for k in chart_indices
            ]
            sym_str = str(strategy.symbol)
            trades = []
            for k in range(total_trades):
                rec = {
                    "trade_num": k + 1,
                    "symbol": sym_str,
                    "direction": "BUY" if tr_dir[k] == 1 else "SELL",
                    "entry_time": time_strs[int(tr_entry_idx[k])],
                    "entry_price": float(round(float(tr_entry_price[k]), digits)),
                    "exit_time": time_strs[int(tr_exit_idx[k])],
                    "exit_price": float(round(float(tr_exit_price[k]), digits)),
                    "size_lots": float(tr_size[k]),
                    "pnl_usd": float(tr_pnl[k]),
                    "pips": float(tr_pips[k]),
                    "bars_held": int(tr_bars[k]),
                    "exit_reason": REASON_LABELS.get(int(tr_reason[k]), "Exit"),
                    "balance_after": float(tr_bal_after[k]),
                    "signal_bar_time": time_strs[int(tr_entry_idx[k])-1],
                    "entry_signal_verified": bool(buy_arr[int(tr_entry_idx[k])-1] if tr_dir[k]==1 else sell_arr[int(tr_entry_idx[k])-1]),
                    "entry_order_type": strategy.entry_order_type,
                    "time_precision": "bar_only",
                }
                if tr_avg_levels[k] > 0:
                    rec["averaged_levels"] = int(tr_avg_levels[k])
                trades.append(rec)

        # --------------------------------------------------------
        # 4. Compute Comprehensive Performance Metrics (vectorized)
        # --------------------------------------------------------
        equity_days=day_ids[eq_idx]
        daily_last=np.r_[np.flatnonzero(equity_days[:-1]!=equity_days[1:]),len(eq_vals)-1]
        daily_equity=eq_vals[daily_last]
        previous=np.r_[capital,daily_equity[:-1]]
        valid=previous>0
        daily_returns=(daily_equity[valid]-previous[valid])/previous[valid]
        if total_trades > 0:
            pnls = tr_pnl
            wins = pnls[pnls > 0]
            losses = pnls[pnls < 0]

            win_rate = (len(wins) / total_trades) * 100.0
            gross_profit = float(np.sum(wins)) if len(wins) > 0 else 0.0
            gross_loss = float(np.abs(np.sum(losses))) if len(losses) > 0 else 0.001
            profit_factor = gross_profit / gross_loss
            expectancy = float(np.mean(pnls))

            years = days_span / 365.25
            total_return_usd = balance - capital
            total_return_pct = (total_return_usd / capital) * 100.0
            cagr = ((balance / capital) ** (1.0 / max(years, 0.1)) - 1.0) * 100.0 if balance > 0 else -100.0

            if len(daily_returns) > 5:
                ret_std = float(np.std(daily_returns, ddof=1))
                if ret_std > 0:
                    ret_mean = float(np.mean(daily_returns))
                    sharpe = float((ret_mean / ret_std) * np.sqrt(252))
                    downside = float(np.sqrt(np.mean(np.minimum(daily_returns,0)**2)))
                    sortino = float(ret_mean/downside*np.sqrt(252)) if downside>0 else 0.0
                else:
                    sharpe = 0.0
                    sortino = 0.0
            else:
                sharpe = 0.0
                sortino = 0.0

            calmar = (cagr / max_drawdown_pct) if max_drawdown_pct > 0 else 0.0
            recovery_factor = (total_return_usd / max_drawdown_usd) if max_drawdown_usd > 0 else 0.0

            sharpe_component = min(max(sharpe / 3.0, 0.0), 1.0) * 30.0
            calmar_component = min(max(calmar / 3.0, 0.0), 1.0) * 25.0
            pf_component = min(max((profit_factor - 1.0) / 1.5, 0.0), 1.0) * 20.0
            wr_component = min(max((win_rate - 35.0) / 35.0, 0.0), 1.0) * 15.0
            trade_count_penalty = min(total_trades / 30.0, 1.0)

            raw_score = (sharpe_component + calmar_component + pf_component + wr_component + (trade_count_penalty * 10.0))
            if max_drawdown_pct > 25.0:
                raw_score *= max(0.0, 1.0 - (max_drawdown_pct - 25.0) / 25.0)
            tn_score = round(min(max(raw_score, 0.0), 100.0), 1)
        else:
            total_return_usd = 0.0
            total_return_pct = 0.0
            cagr = 0.0
            sharpe = 0.0
            sortino = 0.0
            calmar = 0.0
            win_rate = 0.0
            profit_factor = 0.0
            expectancy = 0.0
            recovery_factor = 0.0
            tn_score = 0.0

        # Daily loss metric for prop-firm filters (vectorized over exit day_ids)
        max_daily_loss_seen = 0.0
        if total_trades > 0 and capital > 0:
            exit_days = day_ids[tr_exit_idx]
            uniq_days, inv = np.unique(exit_days, return_inverse=True)
            day_totals = np.zeros(len(uniq_days), dtype=np.float64)
            np.add.at(day_totals, inv, tr_pnl)
            worst_day = float(np.min(day_totals))
            max_daily_loss_seen = abs(min(0.0, worst_day)) / capital * 100.0

        metrics = {
            "initial_capital": float(capital),
            "final_balance": float(round(balance, 2)),
            "total_return_usd": float(round(total_return_usd, 2)),
            "total_return_pct": float(round(total_return_pct, 2)),
            "cagr_pct": float(round(cagr, 2)),
            "sharpe_ratio": float(round(sharpe, 2)),
            "sortino_ratio": float(round(sortino, 2)),
            "calmar_ratio": float(round(calmar, 2)),
            "max_drawdown_usd": float(round(max_drawdown_usd, 2)),
            "max_drawdown_pct": float(round(max_drawdown_pct, 2)),
            "total_trades": int(total_trades),
            "win_rate_pct": float(round(win_rate, 1)),
            "profit_factor": float(round(profit_factor, 2)),
            "expectancy_usd": float(round(expectancy, 2)),
            "recovery_factor": float(round(recovery_factor, 2)),
            "max_consecutive_wins": int(max_consec_wins),
            "max_consecutive_losses": int(max_consec_losses),
            "max_daily_loss_pct": float(round(max_daily_loss_seen, 2)),
            "tn_score": float(tn_score)
        }

        strategy.metrics = metrics
        def scope(frame):
            if frame is None or frame.empty:return None
            dataset=frame.attrs.get('dataset',{})
            return dict(first_bar=str(frame.index[0]),last_bar=str(frame.index[-1]),bars=len(frame),
                source=frame.attrs.get('data_source',strategy.data_source),revision=dataset.get('revision'),
                source_files=dataset.get('timeframes',{}),timezone=str(frame.index.tz) if frame.index.tz is not None else 'unspecified')
        audit=dict(version=2,scope='main_backtest',timing='bar_close_next_open',data=scope(df),higher_timeframe_data=scope(htf_df),
            metrics_method='daily_close_equity_252',execution_model_version=2,
            statistical_returns_basis='daily_equity_returns',statistical_returns_count=len(daily_returns),
            drawdown_basis='bar_close_mark_to_market',execution_fidelity='ohlc_approximation',
            ohlc_dynamic_stops='update_at_open_from_completed_bars',
            chart_sampling='per_bucket_equity_extrema',full_equity_observations=len(eq_vals),chart_observations=len(equity_curve),
            model_limitations=['OHLC does not establish the actual intrabar price path','Synthetic paths are not real ticks',
                               'OHLC trailing and breakeven ordering is approximate; broker execution is not certified'],
            effective_costs=dict(spread_price=float(spread),slippage_price=float(slippage),pip_size=float(pip_size),point_value=float(point_val)),
            backtest_settings=dict(initial_deposit=float(capital),custom_spread_pips=custom_spread_pips,
                custom_slippage_pips=custom_slippage_pips,commission_per_lot=commission_per_lot,
                swap_long_per_lot=swap_long_per_lot,swap_short_per_lot=swap_short_per_lot,modeling_mode=modeling_mode),
            trade_count=int(total_trades),trades_recorded=len(trades),complete=not lightweight,
            timestamp_precision='bar_only',execution_verified_in_broker=False,
            closed_trade_pnl_usd=round(sum(t['pnl_usd'] for t in trades),2) if not lightweight else None,
            balance_change_usd=metrics['total_return_usd'])

        return BacktestResult(
            strategy_id=strategy.id,
            metrics=metrics,
            equity_curve=equity_curve,
            trades=trades,
            drawdown_curve=drawdown_curve,audit=audit,daily_returns=daily_returns,
        )


# Global singleton
backtester = Backtester()

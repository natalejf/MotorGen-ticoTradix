"""
Numba-accelerated numerical kernels for Stratix / TradingNote Genetic Engine.
Provides:
- JIT-compiled indicator loops (KAMA, SuperTrend, PSAR, CCI mean-dev, Aroon)
- JIT-compiled bar-by-bar backtest simulator matching backtester.py semantics
Gracefully degrades to pure Python if numba is not installed.
"""

import math
import numpy as np

try:
    from numba import njit
    NUMBA_AVAILABLE = True
except Exception:  # pragma: no cover - fallback when numba is absent
    NUMBA_AVAILABLE = False

    def njit(*args, **kwargs):
        if args and callable(args[0]) and len(args) == 1 and not kwargs:
            return args[0]

        def _decorator(fn):
            return fn

        return _decorator


# ---------------------------------------------------------------------------
# EXIT / ENTRY / SIZING / MODELING INTEGER CODES
# ---------------------------------------------------------------------------
EXIT_ATR_CLASSIC = 0
EXIT_PIPS_FIXED = 1
EXIT_PCT_EXIT = 2
EXIT_TRAILING_ATR = 3
EXIT_BREAKEVEN = 4
EXIT_STRUCTURE_SWING = 5
EXIT_TIME_EXIT = 6
EXIT_PARTIAL_TP = 7
EXIT_ATR_SMOOTHED = 8

EXIT_MODE_MAP = {
    "ATR_CLASSIC": EXIT_ATR_CLASSIC,
    "PIPS_FIXED": EXIT_PIPS_FIXED,
    "PCT_EXIT": EXIT_PCT_EXIT,
    "TRAILING_ATR": EXIT_TRAILING_ATR,
    "BREAKEVEN": EXIT_BREAKEVEN,
    "STRUCTURE_SWING": EXIT_STRUCTURE_SWING,
    "TIME_EXIT": EXIT_TIME_EXIT,
    "PARTIAL_TP": EXIT_PARTIAL_TP,
    "ATR_SMOOTHED": EXIT_ATR_SMOOTHED,
}

ENTRY_MARKET = 0
ENTRY_LIMIT = 1
ENTRY_STOP = 2

ENTRY_TYPE_MAP = {
    "MARKET": ENTRY_MARKET,
    "LIMIT": ENTRY_LIMIT,
    "STOP": ENTRY_STOP,
}

SIZING_FIXED_RISK = 0
SIZING_FIXED_LOT = 1
SIZING_FIXED_CASH = 2
SIZING_MARTINGALE = 3
SIZING_ANTI_MARTINGALE = 4

SIZING_MODE_MAP = {
    "FIXED_RISK": SIZING_FIXED_RISK,
    "FIXED_LOT": SIZING_FIXED_LOT,
    "FIXED_CASH": SIZING_FIXED_CASH,
    "MARTINGALE": SIZING_MARTINGALE,
    "ANTI_MARTINGALE": SIZING_ANTI_MARTINGALE,
}

MODEL_OHLC = 0
MODEL_OPEN_PRICES = 1
MODEL_OHLC_M1 = 2
MODEL_TICK = 3

MODELING_MODE_MAP = {
    "ohlc": MODEL_OHLC,
    "open_prices": MODEL_OPEN_PRICES,
    "ohlc_m1": MODEL_OHLC_M1,
    "tick": MODEL_TICK,
}

AVG_DCA = 0
AVG_PYRAMIDING = 1
AVG_BOTH = 2

AVG_MODE_MAP = {
    "dca": AVG_DCA,
    "pyramiding": AVG_PYRAMIDING,
    "both": AVG_BOTH,
}

AVG_UNIT_ATR = 0
AVG_UNIT_PERCENT = 1
AVG_UNIT_PIPS = 2

AVG_UNIT_MAP = {
    "atr": AVG_UNIT_ATR,
    "percent": AVG_UNIT_PERCENT,
    "pips": AVG_UNIT_PIPS,
}

REASON_STOP_LOSS = 1
REASON_TAKE_PROFIT = 2
REASON_TIME_EXIT = 3
REASON_WEEKEND_CLOSE = 4
REASON_NY_CLOSE = 5
REASON_PARTIAL_TP1 = 6

REASON_LABELS = {
    REASON_STOP_LOSS: "Stop Loss",
    REASON_TAKE_PROFIT: "Take Profit",
    REASON_TIME_EXIT: "Time Exit",
    REASON_WEEKEND_CLOSE: "Weekend Close",
    REASON_NY_CLOSE: "NY Close",
    REASON_PARTIAL_TP1: "Partial TP1",
}


# ---------------------------------------------------------------------------
# INDICATOR KERNELS
# ---------------------------------------------------------------------------

@njit(cache=True)
def kama_kernel(c_vals: np.ndarray, sc_vals: np.ndarray) -> np.ndarray:
    n = len(c_vals)
    out = np.empty(n, dtype=np.float64)
    if n == 0:
        return out
    out[0] = c_vals[0]
    for i in range(1, n):
        out[i] = out[i - 1] + sc_vals[i] * (c_vals[i] - out[i - 1])
    return out


@njit(cache=True)
def supertrend_kernel(close: np.ndarray, upper_in: np.ndarray, lower_in: np.ndarray):
    n = len(close)
    upper = upper_in.copy()
    lower = lower_in.copy()
    trend = np.ones(n, dtype=np.float64)
    st_line = np.zeros(n, dtype=np.float64)
    for i in range(1, n):
        if close[i - 1] > lower[i - 1]:
            if lower[i - 1] > lower[i]:
                lower[i] = lower[i - 1]
        if close[i - 1] < upper[i - 1]:
            if upper[i - 1] < upper[i]:
                upper[i] = upper[i - 1]

        if close[i] > upper[i - 1]:
            trend[i] = 1.0
        elif close[i] < lower[i - 1]:
            trend[i] = -1.0
        else:
            trend[i] = trend[i - 1]

        st_line[i] = lower[i] if trend[i] == 1.0 else upper[i]
    return trend, st_line


@njit(cache=True)
def psar_kernel(high: np.ndarray, low: np.ndarray, close: np.ndarray, af_step: float, af_max: float):
    n = len(close)
    psar = np.zeros(n, dtype=np.float64)
    direction = np.zeros(n, dtype=np.float64)
    if n == 0:
        return psar, direction

    bull = (close[1] > close[0]) if n > 1 else True
    direction[0] = 1.0 if bull else -1.0
    af = af_step
    ep = high[0] if bull else low[0]
    psar[0] = low[0] if bull else high[0]

    for i in range(1, n):
        prev_psar = psar[i - 1]
        i2 = i - 2 if i >= 2 else 0
        if bull:
            current_psar = prev_psar + af * (ep - prev_psar)
            if low[i - 1] < current_psar:
                current_psar = low[i - 1]
            if low[i2] < current_psar:
                current_psar = low[i2]
            if low[i] < current_psar:
                bull = False
                current_psar = ep
                ep = low[i]
                af = af_step
            else:
                if high[i] > ep:
                    ep = high[i]
                    af = af + af_step
                    if af > af_max:
                        af = af_max
        else:
            current_psar = prev_psar + af * (ep - prev_psar)
            if high[i - 1] > current_psar:
                current_psar = high[i - 1]
            if high[i2] > current_psar:
                current_psar = high[i2]
            if high[i] > current_psar:
                bull = True
                current_psar = ep
                ep = high[i]
                af = af_step
            else:
                if low[i] < ep:
                    ep = low[i]
                    af = af + af_step
                    if af > af_max:
                        af = af_max
        psar[i] = current_psar
        direction[i] = 1.0 if bull else -1.0

    return psar, direction


@njit(cache=True)
def cci_meandev_kernel(tp: np.ndarray, period: int) -> np.ndarray:
    n = len(tp)
    out = np.empty(n, dtype=np.float64)
    out[:] = np.nan
    if period <= 0 or n < period:
        return out
    for i in range(period - 1, n):
        s = 0.0
        has_nan = False
        for j in range(i - period + 1, i + 1):
            v = tp[j]
            if math.isnan(v):
                has_nan = True
                break
            s += v
        if has_nan:
            continue
        mean = s / period
        mad = 0.0
        for j in range(i - period + 1, i + 1):
            mad += abs(tp[j] - mean)
        out[i] = mad / period
    return out


@njit(cache=True)
def aroon_kernel(high: np.ndarray, low: np.ndarray, period: int):
    n = len(high)
    win = period + 1
    up = np.full(n, 50.0, dtype=np.float64)
    down = np.full(n, 50.0, dtype=np.float64)
    if period <= 0 or n < win:
        return up, down, up - down
    inv_p = 100.0 / float(period)
    for i in range(win - 1, n):
        start = i - period
        max_v = high[start]
        max_idx = 0
        min_v = low[start]
        min_idx = 0
        for k in range(1, win):
            hv = high[start + k]
            if hv > max_v:
                max_v = hv
                max_idx = k
            lv = low[start + k]
            if lv < min_v:
                min_v = lv
                min_idx = k
        up[i] = max_idx * inv_p
        down[i] = min_idx * inv_p
    return up, down, up - down


# ---------------------------------------------------------------------------
# BACKTEST SIMULATION KERNEL
# ---------------------------------------------------------------------------

@njit(cache=True)
def _round2(x: float) -> float:
    return math.floor(x * 100.0 + 0.5) / 100.0 if x >= 0.0 else math.ceil(x * 100.0 - 0.5) / 100.0


@njit(cache=True)
def _round1(x: float) -> float:
    return math.floor(x * 10.0 + 0.5) / 10.0 if x >= 0.0 else math.ceil(x * 10.0 - 0.5) / 10.0


@njit(cache=True)
def simulate_backtest_numba(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    atr_series: np.ndarray,
    swing_lo: np.ndarray,
    swing_hi: np.ndarray,
    has_swing: bool,
    buy_signals: np.ndarray,
    sell_signals: np.ndarray,
    day_ids: np.ndarray,
    week_ids: np.ndarray,
    month_ids: np.ndarray,
    weekdays: np.ndarray,
    hours: np.ndarray,
    # Account & instrument parameters
    capital: float,
    pip_size: float,
    point_val: float,
    spread: float,
    slippage: float,
    commission_per_lot: float,
    swap_long_per_lot: float,
    swap_short_per_lot: float,
    # Modes
    modeling_code: int,
    exit_code: int,
    entry_code: int,
    sizing_code: int,
    # Strategy exit / sizing parameters
    sl_atr: float,
    tp_atr: float,
    sl_pips: float,
    tp_pips: float,
    sl_pct: float,
    tp_pct: float,
    sl_smooth_mult: float,
    tp_smooth_mult: float,
    trail_atr: float,
    be_atr: float,
    max_bars: int,
    partial_tp1_atr: float,
    partial_tp2_atr: float,
    partial_pct: float,
    modifier_trailing: bool,
    modifier_breakeven: bool,
    fixed_rr: float,
    reward_risk_ratio: float,
    fixed_lot: float,
    fixed_cash_risk: float,
    risk_per_trade_pct: float,
    risk_multiplier: float,
    martingale_mult: float,
    # Time / close rules
    close_before_weekend: bool,
    close_before_ny_close: bool,
    # Risk caps
    max_daily_loss_pct: float,
    max_daily_gain_pct: float,
    max_weekly_loss_pct: float,
    max_weekly_gain_pct: float,
    max_monthly_loss_pct: float,
    max_monthly_gain_pct: float,
    max_account_loss_pct: float,
    max_account_gain_pct: float,
    max_consecutive_wins: int,
    max_consecutive_losses: int,
    max_daily_trades: int,
    # Averaging
    avg_enabled: bool,
    avg_max_levels: int,
    avg_spacing_unit: int,
    avg_spacing_value: float,
    avg_mode: int,
    avg_size_multiplier: float,
    avg_recompute_stop: bool,
):
    n = len(opens)
    fast_mode = (modeling_code == MODEL_OPEN_PRICES)
    precise_mode = (modeling_code == MODEL_OHLC_M1) or (modeling_code == MODEL_TICK)
    n_sub = 4 if modeling_code == MODEL_OHLC_M1 else (10 if modeling_code == MODEL_TICK else 0)

    base_mode = (
        exit_code == EXIT_ATR_CLASSIC
        or exit_code == EXIT_PIPS_FIXED
        or exit_code == EXIT_PCT_EXIT
        or exit_code == EXIT_ATR_SMOOTHED
    )
    trail_mod = (exit_code == EXIT_TRAILING_ATR) or (base_mode and modifier_trailing)
    be_mod = (exit_code == EXIT_BREAKEVEN) or (base_mode and modifier_breakeven)

    # Pre-allocate trade buffers (upper bound: 2 trades per bar for partial TP + close)
    max_trades = max(16, n * 2)
    tr_dir = np.empty(max_trades, dtype=np.int8)         # 1=BUY, -1=SELL
    tr_entry_idx = np.empty(max_trades, dtype=np.int64)
    tr_exit_idx = np.empty(max_trades, dtype=np.int64)
    tr_entry_price = np.empty(max_trades, dtype=np.float64)
    tr_exit_price = np.empty(max_trades, dtype=np.float64)
    tr_size = np.empty(max_trades, dtype=np.float64)
    tr_pnl = np.empty(max_trades, dtype=np.float64)
    tr_pips = np.empty(max_trades, dtype=np.float64)
    tr_bars = np.empty(max_trades, dtype=np.int64)
    tr_reason = np.empty(max_trades, dtype=np.int8)
    tr_bal_after = np.empty(max_trades, dtype=np.float64)
    tr_avg_levels = np.empty(max_trades, dtype=np.int32)
    n_trades = 0

    # Metrics must use every bar, never the decimated display curve.
    eq_stride = 1
    max_eq = (n // eq_stride) + 4
    eq_idx = np.empty(max_eq, dtype=np.int64)
    eq_vals = np.empty(max_eq, dtype=np.float64)
    bal_vals = np.empty(max_eq, dtype=np.float64)
    dd_vals = np.empty(max_eq, dtype=np.float64)
    eq_idx[0] = 0
    eq_vals[0] = capital
    bal_vals[0] = capital
    dd_vals[0] = 0.0
    n_eq = 1

    balance = capital
    peak_equity = capital
    max_drawdown_usd = 0.0
    max_drawdown_pct = 0.0

    # Active trade scalar state
    in_trade = False
    t_dir = 0
    t_entry_idx = 0
    t_entry_price = 0.0
    t_sl = 0.0
    t_tp = 0.0
    t_tp1 = 0.0
    t_has_tp1 = False
    t_partial_done = False
    t_tp1_hit = False
    t_size = 0.0
    t_init_size = 0.0
    t_init_entry = 0.0
    t_init_sl = 0.0
    t_avg_levels = 0
    t_last_avg_price = 0.0
    t_bars_held = 0
    t_mfe = 0.0
    t_be_activated = False
    t_last_swap_day = day_ids[0] if n > 0 else 0

    consecutive_wins = 0
    consecutive_losses = 0
    max_consec_wins = 0
    max_consec_losses = 0

    current_day = day_ids[0] if n > 0 else 0
    day_start_balance = balance
    day_loss_locked = False
    day_gain_locked = False
    day_trades_count = 0

    current_week = week_ids[0] if n > 0 else 0
    week_start_balance = balance
    week_loss_locked = False
    week_gain_locked = False

    current_month = month_ids[0] if n > 0 else 0
    month_start_balance = balance
    month_loss_locked = False
    month_gain_locked = False

    account_gain_locked = False
    consec_loss_locked = False
    consec_win_locked = False

    min_atr = pip_size * 5.0
    # Pre-allocated intra-bar path buffer (max 3 * 10 + 1 = 31)
    intra_pts = np.empty(32, dtype=np.float64)

    for i in range(1, n):
        d_id = day_ids[i]
        if d_id != current_day:
            current_day = d_id
            day_start_balance = balance
            day_loss_locked = False
            day_gain_locked = False
            day_trades_count = 0
            consec_loss_locked = False
            consec_win_locked = False

        w_id = week_ids[i]
        if w_id != current_week:
            current_week = w_id
            week_start_balance = balance
            week_loss_locked = False
            week_gain_locked = False

        m_id = month_ids[i]
        if m_id != current_month:
            current_month = m_id
            month_start_balance = balance
            month_loss_locked = False
            month_gain_locked = False

        # Decisions at bar open cannot know this bar's eventual high/low/close.
        raw_atr = atr_series[i - 1]
        cur_atr = raw_atr if (not math.isnan(raw_atr) and raw_atr > min_atr) else min_atr

        # ----------------------------------------------------
        # 2. Check for new trade entry if flat
        # ----------------------------------------------------
        entry_blocked = (
            day_loss_locked
            or day_gain_locked
            or week_loss_locked
            or week_gain_locked
            or month_loss_locked
            or month_gain_locked
            or account_gain_locked
            or consec_loss_locked
            or consec_win_locked
            or (day_trades_count >= max_daily_trades)
        )

        if (not in_trade) and (not entry_blocked):
            total_loss_pct = ((capital - balance) / capital) * 100.0
            if max_account_loss_pct <= 0.0 or total_loss_pct < max_account_loss_pct:
                sig_buy = buy_signals[i - 1]
                sig_sell = sell_signals[i - 1]

                if sig_buy or sig_sell:
                    cand_dir = 1 if sig_buy else -1
                    base_open = opens[i]

                    if exit_code == EXIT_PIPS_FIXED:
                        sl_dist = sl_pips * pip_size
                        tp_dist = tp_pips * pip_size
                    elif exit_code == EXIT_PCT_EXIT:
                        sl_dist = base_open * (sl_pct / 100.0)
                        tp_dist = base_open * (tp_pct / 100.0)
                    elif exit_code == EXIT_ATR_SMOOTHED:
                        sl_dist = sl_smooth_mult * cur_atr
                        tp_dist = tp_smooth_mult * cur_atr
                    else:
                        sl_dist = sl_atr * cur_atr
                        tp_dist = tp_atr * cur_atr

                    if fixed_rr > 0.0:
                        tp_dist = sl_dist * fixed_rr

                    if reward_risk_ratio > 0.0:
                        denom = sl_dist if sl_dist > 1e-12 else 1e-12
                        if (tp_dist / denom) < reward_risk_ratio:
                            tp_dist = sl_dist * reward_risk_ratio

                    filled = False
                    ep = base_open
                    if fast_mode:
                        ep = base_open + (spread * 0.5 if cand_dir == 1 else -spread * 0.5)
                        filled = True
                    elif entry_code == ENTRY_LIMIT:
                        offset = 0.2 * cur_atr
                        if cand_dir == 1:
                            limit_p = base_open - offset
                            if lows[i] <= limit_p:
                                ep = limit_p + (spread * 0.5)
                                filled = True
                        else:
                            limit_p = base_open + offset
                            if highs[i] >= limit_p:
                                ep = limit_p - (spread * 0.5)
                                filled = True
                    elif entry_code == ENTRY_STOP:
                        offset = 0.2 * cur_atr
                        if cand_dir == 1:
                            stop_p = base_open + offset
                            if highs[i] >= stop_p:
                                ep = stop_p + (spread * 0.5) + slippage
                                filled = True
                        else:
                            stop_p = base_open - offset
                            if lows[i] <= stop_p:
                                ep = stop_p - (spread * 0.5) - slippage
                                filled = True
                    else:
                        ep = base_open + (spread * 0.5 if cand_dir == 1 else -spread * 0.5)
                        filled = True

                    if filled and ep > 0.0:
                        if cand_dir == 1:
                            sl_p = ep - sl_dist
                            tp_p = ep + tp_dist
                        else:
                            sl_p = ep + sl_dist
                            tp_p = ep - tp_dist

                        if sizing_code == SIZING_FIXED_LOT:
                            lot_size = fixed_lot
                        elif sizing_code == SIZING_FIXED_CASH:
                            cash_risk = fixed_cash_risk * risk_multiplier
                            price_risk = sl_dist if sl_dist > min_atr else min_atr
                            lot_size = _round2(cash_risk / (price_risk * point_val))
                            if lot_size < 0.01:
                                lot_size = 0.01
                            elif lot_size > 50.0:
                                lot_size = 50.0
                        else:
                            risk_usd = balance * (risk_per_trade_pct / 100.0) * risk_multiplier
                            if sizing_code == SIZING_MARTINGALE and consecutive_losses > 0:
                                exp = consecutive_losses if consecutive_losses < 3 else 3
                                risk_usd *= martingale_mult ** exp
                            elif sizing_code == SIZING_ANTI_MARTINGALE and consecutive_wins > 0:
                                exp = consecutive_wins if consecutive_wins < 3 else 3
                                risk_usd *= 1.2 ** exp
                            price_risk = sl_dist if sl_dist > min_atr else min_atr
                            lot_size = _round2(risk_usd / (price_risk * point_val))
                            if lot_size < 0.01:
                                lot_size = 0.01
                            elif lot_size > 50.0:
                                lot_size = 50.0

                        t_has_tp1 = False
                        t_tp1 = 0.0
                        if exit_code == EXIT_PARTIAL_TP:
                            t_has_tp1 = True
                            if cand_dir == 1:
                                t_tp1 = ep + (partial_tp1_atr * cur_atr)
                                if tp_p <= t_tp1:
                                    tp_p = t_tp1 + (partial_tp2_atr - partial_tp1_atr) * cur_atr
                            else:
                                t_tp1 = ep - (partial_tp1_atr * cur_atr)
                                if tp_p >= t_tp1:
                                    tp_p = t_tp1 - (partial_tp2_atr - partial_tp1_atr) * cur_atr

                        in_trade = True
                        t_dir = cand_dir
                        t_entry_idx = i
                        t_entry_price = ep
                        t_sl = sl_p
                        t_tp = tp_p
                        t_partial_done = False
                        t_tp1_hit = False
                        t_size = lot_size
                        t_init_size = lot_size
                        t_init_entry = ep
                        t_init_sl = sl_p
                        t_avg_levels = 0
                        t_last_avg_price = ep
                        t_bars_held = 0
                        t_mfe = ep
                        t_be_activated = False
                        t_last_swap_day = d_id
                        day_trades_count += 1


        # ----------------------------------------------------
        # 1. Manage existing open trade
        # ----------------------------------------------------
        if in_trade:
            stop_at_bar_open = t_sl
            if t_entry_idx < i:
                t_bars_held += 1

            # Overnight swap accrual
            if t_last_swap_day != d_id:
                if swap_long_per_lot != 0.0 or swap_short_per_lot != 0.0:
                    sw = (swap_long_per_lot if t_dir == 1 else swap_short_per_lot) * t_size
                    balance += sw
                t_last_swap_day = d_id

            closed = False
            exit_price = 0.0
            exit_reason = 0

            # Weekend exit rule
            if close_before_weekend and weekdays[i] == 4 and hours[i] >= 20:
                closed = True
                exit_price = opens[i] if fast_mode else closes[i]
                exit_reason = REASON_WEEKEND_CLOSE

            # NY close rule
            if (not closed) and close_before_ny_close and hours[i] >= 20:
                closed = True
                exit_price = opens[i] if fast_mode else closes[i]
                exit_reason = REASON_NY_CLOSE

            if not closed:
                if precise_mode:
                    o_i = opens[i]
                    h_i = highs[i]
                    l_i = lows[i]
                    c_i = closes[i]
                    if c_i >= o_i:
                        a0, a1, a2, a3 = o_i, l_i, h_i, c_i
                    else:
                        a0, a1, a2, a3 = o_i, h_i, l_i, c_i
                    n_pts = 0
                    inv_sub = 1.0 / float(n_sub)
                    for s_idx in range(n_sub):
                        intra_pts[n_pts] = a0 + (a1 - a0) * (s_idx * inv_sub)
                        n_pts += 1
                    for s_idx in range(n_sub):
                        intra_pts[n_pts] = a1 + (a2 - a1) * (s_idx * inv_sub)
                        n_pts += 1
                    for s_idx in range(n_sub):
                        intra_pts[n_pts] = a2 + (a3 - a2) * (s_idx * inv_sub)
                        n_pts += 1
                    intra_pts[n_pts] = a3
                    n_pts += 1
                    ext_hi = o_i
                    ext_lo = o_i
                else:
                    n_pts = 1
                    # An OHLC bar does not reveal whether its high preceded its
                    # low. Update dynamic stops only from information already
                    # known at this open; never move a stop using the future
                    # high and then apply it retrospectively to the same low.
                    ext_hi = max(opens[i], highs[i-1]) if t_entry_idx < i else opens[i]
                    ext_lo = min(opens[i], lows[i-1]) if t_entry_idx < i else opens[i]

                for p_idx in range(n_pts):
                    if precise_mode:
                        sub_p = intra_pts[p_idx]
                        if sub_p > ext_hi:
                            ext_hi = sub_p
                        if sub_p < ext_lo:
                            ext_lo = sub_p
                        chk_hi = sub_p
                        chk_lo = sub_p
                    else:
                        chk_hi = opens[i] if fast_mode else highs[i]
                        chk_lo = opens[i] if fast_mode else lows[i]

                    if t_dir == 1:
                        if trail_mod:
                            if ext_hi > t_mfe:
                                t_mfe = ext_hi
                            new_sl = t_mfe - (trail_atr * cur_atr)
                            if new_sl > t_sl:
                                t_sl = new_sl
                        if be_mod:
                            if (not t_be_activated) and (ext_hi - t_entry_price) >= (be_atr * cur_atr):
                                t_sl = t_entry_price + (spread * 0.5)
                                t_be_activated = True
                        if exit_code == EXIT_STRUCTURE_SWING and has_swing:
                            new_sl = swing_lo[i - 1]
                            if new_sl > t_sl and new_sl < t_entry_price:
                                t_sl = new_sl
                        elif exit_code == EXIT_TIME_EXIT and t_bars_held >= max_bars:
                            closed = True
                            exit_price = closes[i]
                            exit_reason = REASON_TIME_EXIT

                        if not closed:
                            if chk_lo <= t_sl:
                                closed = True
                                exit_price = (min(opens[i],t_sl) if not precise_mode else opens[i] if opens[i] < stop_at_bar_open else t_sl) - slippage
                                exit_reason = REASON_STOP_LOSS
                            elif chk_hi >= t_tp:
                                if exit_code == EXIT_PARTIAL_TP and (not t_partial_done) and (not t_tp1_hit):
                                    tp1_ref = t_tp1 if t_has_tp1 else t_tp
                                    if ext_hi >= tp1_ref and ext_hi < t_tp:
                                        t_tp1_hit = True
                                        closed = False
                                    elif ext_hi >= t_tp:
                                        closed = True
                                        exit_price = t_tp
                                        exit_reason = REASON_TAKE_PROFIT
                                elif exit_code == EXIT_PARTIAL_TP and t_partial_done:
                                    if ext_hi >= t_tp:
                                        closed = True
                                        exit_price = t_tp
                                        exit_reason = REASON_TAKE_PROFIT
                                else:
                                    closed = True
                                    exit_price = t_tp
                                    exit_reason = REASON_TAKE_PROFIT

                            if exit_code == EXIT_PARTIAL_TP and (not t_partial_done) and t_has_tp1:
                                if ext_hi >= t_tp1:
                                    partial_size = _round2(t_size * (partial_pct / 100.0))
                                    if partial_size >= 0.01:
                                        add_pnl = (t_tp1 - t_entry_price) * point_val * partial_size - commission_per_lot * partial_size
                                        balance += add_pnl
                                        t_size = _round2(t_size - partial_size)
                                        t_partial_done = True
                                        tr_dir[n_trades] = 1
                                        tr_entry_idx[n_trades] = t_entry_idx
                                        tr_exit_idx[n_trades] = i
                                        tr_entry_price[n_trades] = t_entry_price
                                        tr_exit_price[n_trades] = t_tp1
                                        tr_size[n_trades] = partial_size
                                        tr_pnl[n_trades] = _round2(add_pnl)
                                        tr_pips[n_trades] = _round1((t_tp1 - t_entry_price) / pip_size)
                                        tr_bars[n_trades] = t_bars_held
                                        tr_reason[n_trades] = REASON_PARTIAL_TP1
                                        tr_bal_after[n_trades] = _round2(balance)
                                        tr_avg_levels[n_trades] = 0
                                        n_trades += 1
                                        t_sl = t_entry_price + (spread * 0.5)
                    else:
                        # SELL
                        if trail_mod:
                            if ext_lo < t_mfe:
                                t_mfe = ext_lo
                            new_sl = t_mfe + (trail_atr * cur_atr)
                            if new_sl < t_sl:
                                t_sl = new_sl
                        if be_mod:
                            if (not t_be_activated) and (t_entry_price - ext_lo) >= (be_atr * cur_atr):
                                t_sl = t_entry_price - (spread * 0.5)
                                t_be_activated = True
                        if exit_code == EXIT_STRUCTURE_SWING and has_swing:
                            new_sl = swing_hi[i - 1]
                            if new_sl < t_sl and new_sl > t_entry_price:
                                t_sl = new_sl
                        elif exit_code == EXIT_TIME_EXIT and t_bars_held >= max_bars:
                            closed = True
                            exit_price = closes[i]
                            exit_reason = REASON_TIME_EXIT

                        if not closed:
                            if chk_hi >= t_sl:
                                closed = True
                                exit_price = (max(opens[i],t_sl) if not precise_mode else opens[i] if opens[i] > stop_at_bar_open else t_sl) + slippage
                                exit_reason = REASON_STOP_LOSS
                            elif chk_lo <= t_tp:
                                if exit_code == EXIT_PARTIAL_TP and (not t_partial_done):
                                    if t_has_tp1 and ext_lo <= t_tp1 and ext_lo > t_tp:
                                        t_tp1_hit = True
                                    elif ext_lo <= t_tp:
                                        closed = True
                                        exit_price = t_tp
                                        exit_reason = REASON_TAKE_PROFIT
                                else:
                                    closed = True
                                    exit_price = t_tp
                                    exit_reason = REASON_TAKE_PROFIT

                            if exit_code == EXIT_PARTIAL_TP and (not t_partial_done) and t_has_tp1:
                                if ext_lo <= t_tp1:
                                    partial_size = _round2(t_size * (partial_pct / 100.0))
                                    if partial_size >= 0.01:
                                        add_pnl = (t_entry_price - t_tp1) * point_val * partial_size - commission_per_lot * partial_size
                                        balance += add_pnl
                                        t_size = _round2(t_size - partial_size)
                                        t_partial_done = True
                                        tr_dir[n_trades] = -1
                                        tr_entry_idx[n_trades] = t_entry_idx
                                        tr_exit_idx[n_trades] = i
                                        tr_entry_price[n_trades] = t_entry_price
                                        tr_exit_price[n_trades] = t_tp1
                                        tr_size[n_trades] = partial_size
                                        tr_pnl[n_trades] = _round2(add_pnl)
                                        tr_pips[n_trades] = _round1((t_entry_price - t_tp1) / pip_size)
                                        tr_bars[n_trades] = t_bars_held
                                        tr_reason[n_trades] = REASON_PARTIAL_TP1
                                        tr_bal_after[n_trades] = _round2(balance)
                                        tr_avg_levels[n_trades] = 0
                                        n_trades += 1
                                        t_sl = t_entry_price - (spread * 0.5)

                    if closed:
                        break

            # Close full position
            if closed:
                diff_points = (exit_price - t_entry_price) if t_dir == 1 else (t_entry_price - exit_price)
                pnl_raw = diff_points * point_val * t_size
                comm = commission_per_lot * t_size
                net_pnl = pnl_raw - comm
                pips = _round1(diff_points / pip_size)
                balance += net_pnl

                if net_pnl > 0.0:
                    consecutive_wins += 1
                    consecutive_losses = 0
                    if consecutive_wins > max_consec_wins:
                        max_consec_wins = consecutive_wins
                else:
                    consecutive_losses += 1
                    consecutive_wins = 0
                    if consecutive_losses > max_consec_losses:
                        max_consec_losses = consecutive_losses

                tr_dir[n_trades] = t_dir
                tr_entry_idx[n_trades] = t_entry_idx
                tr_exit_idx[n_trades] = i
                tr_entry_price[n_trades] = t_entry_price
                tr_exit_price[n_trades] = exit_price
                tr_size[n_trades] = _round2(t_size)
                tr_pnl[n_trades] = _round2(net_pnl)
                tr_pips[n_trades] = pips
                tr_bars[n_trades] = t_bars_held
                tr_reason[n_trades] = exit_reason
                tr_bal_after[n_trades] = _round2(balance)
                tr_avg_levels[n_trades] = t_avg_levels
                n_trades += 1

                in_trade = False

                # Risk limit updates after close
                if day_start_balance > 0.0:
                    day_loss_pct = ((day_start_balance - balance) / day_start_balance) * 100.0
                    if max_daily_loss_pct > 0.0 and day_loss_pct >= max_daily_loss_pct:
                        day_loss_locked = True
                    day_gain_pct = ((balance - day_start_balance) / day_start_balance) * 100.0
                    if max_daily_gain_pct > 0.0 and day_gain_pct >= max_daily_gain_pct:
                        day_gain_locked = True

                if week_start_balance > 0.0:
                    week_loss_pct = ((week_start_balance - balance) / week_start_balance) * 100.0
                    if max_weekly_loss_pct > 0.0 and week_loss_pct >= max_weekly_loss_pct:
                        week_loss_locked = True
                    week_gain_pct = ((balance - week_start_balance) / week_start_balance) * 100.0
                    if max_weekly_gain_pct > 0.0 and week_gain_pct >= max_weekly_gain_pct:
                        week_gain_locked = True

                if month_start_balance > 0.0:
                    month_loss_pct = ((month_start_balance - balance) / month_start_balance) * 100.0
                    if max_monthly_loss_pct > 0.0 and month_loss_pct >= max_monthly_loss_pct:
                        month_loss_locked = True
                    month_gain_pct = ((balance - month_start_balance) / month_start_balance) * 100.0
                    if max_monthly_gain_pct > 0.0 and month_gain_pct >= max_monthly_gain_pct:
                        month_gain_locked = True

                if max_account_gain_pct > 0.0 and ((balance - capital) / capital) * 100.0 >= max_account_gain_pct:
                    account_gain_locked = True
                if max_consecutive_wins > 0 and consecutive_wins >= max_consecutive_wins:
                    consec_win_locked = True
                if max_consecutive_losses > 0 and consecutive_losses >= max_consecutive_losses:
                    consec_loss_locked = True

            # Averaging (DCA / pyramiding)
            if in_trade and avg_enabled and t_avg_levels < avg_max_levels:
                if avg_spacing_unit == AVG_UNIT_ATR:
                    spacing = avg_spacing_value * cur_atr
                elif avg_spacing_unit == AVG_UNIT_PERCENT:
                    spacing = abs(t_entry_price) * (avg_spacing_value / 100.0)
                else:
                    spacing = avg_spacing_value * pip_size
                do_add = False
                c_now = closes[i]
                if t_dir == 1:
                    if (avg_mode == AVG_DCA or avg_mode == AVG_BOTH) and c_now <= t_last_avg_price - spacing:
                        do_add = True
                    if (avg_mode == AVG_PYRAMIDING or avg_mode == AVG_BOTH) and c_now >= t_last_avg_price + spacing:
                        do_add = True
                else:
                    if (avg_mode == AVG_DCA or avg_mode == AVG_BOTH) and c_now >= t_last_avg_price + spacing:
                        do_add = True
                    if (avg_mode == AVG_PYRAMIDING or avg_mode == AVG_BOTH) and c_now <= t_last_avg_price - spacing:
                        do_add = True
                if do_add:
                    add_size = _round2(t_init_size * avg_size_multiplier)
                    if add_size >= 0.01:
                        old_size = t_size
                        new_size = _round2(old_size + add_size)
                        new_entry = (t_entry_price * old_size + c_now * add_size) / new_size
                        t_entry_price = new_entry
                        t_size = new_size
                        t_avg_levels += 1
                        t_last_avg_price = c_now
                        if avg_recompute_stop:
                            d_sl = abs(t_init_entry - t_init_sl)
                            if t_dir == 1:
                                t_sl = new_entry - d_sl
                            else:
                                t_sl = new_entry + d_sl

        # ----------------------------------------------------
        # 3. Track Drawdown and Equity
        # ----------------------------------------------------
        unrealized_pnl = 0.0
        if in_trade:
            cur_close = closes[i]
            if t_dir == 1:
                unrealized_pnl = (cur_close - t_entry_price) * point_val * t_size
            else:
                unrealized_pnl = (t_entry_price - cur_close) * point_val * t_size

        current_equity = balance + unrealized_pnl
        if current_equity > peak_equity:
            peak_equity = current_equity
        dd_usd = peak_equity - current_equity
        dd_pct = (dd_usd / peak_equity) * 100.0 if peak_equity > 0.0 else 0.0

        if dd_usd > max_drawdown_usd:
            max_drawdown_usd = dd_usd
        if dd_pct > max_drawdown_pct:
            max_drawdown_pct = dd_pct

        if (i % eq_stride == 0) or (i == n - 1):
            eq_idx[n_eq] = i
            eq_vals[n_eq] = current_equity
            bal_vals[n_eq] = balance
            dd_vals[n_eq] = -dd_pct
            n_eq += 1

    return (
        balance,
        max_drawdown_usd,
        max_drawdown_pct,
        max_consec_wins,
        max_consec_losses,
        tr_dir[:n_trades],
        tr_entry_idx[:n_trades],
        tr_exit_idx[:n_trades],
        tr_entry_price[:n_trades],
        tr_exit_price[:n_trades],
        tr_size[:n_trades],
        tr_pnl[:n_trades],
        tr_pips[:n_trades],
        tr_bars[:n_trades],
        tr_reason[:n_trades],
        tr_bal_after[:n_trades],
        tr_avg_levels[:n_trades],
        eq_idx[:n_eq],
        eq_vals[:n_eq],
        bal_vals[:n_eq],
        dd_vals[:n_eq],
    )

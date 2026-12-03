import numpy as np
import pandas as pd
import pytest
from backend.backtester import Backtester
from backend.strategy import Strategy,Condition


def run(rows,**kwargs):
    df=pd.DataFrame(rows,columns=['Open','High','Low','Close'],index=pd.date_range('2024-01-01 10:00',periods=len(rows),freq='h',tz='UTC'))
    df['Volume']=100
    s=Strategy(symbol='EURUSD',timeframe='1h',buy_conditions=[Condition('PRICE',{},'GREATER_THAN',target_value=1.099)],
        sell_conditions=[],direction='LONG_ONLY',sizing_mode='FIXED_LOT',fixed_lot=.1,
        exit_mode='PIPS_FIXED',sl_pips=10,tp_pips=kwargs.pop('tp_pips',20),close_before_weekend=False,
        max_daily_trades=100,max_daily_loss_pct=0,max_account_loss_pct=0,**kwargs)
    return Backtester().run_backtest(s,df,custom_spread_pips=0,custom_slippage_pips=0,commission_per_lot=0)


def test_sl_applies_on_market_entry_candle():
    r=run([(1.1,1.1001,1.0999,1.1),(1.1,1.1001,1.098,1.098),(1.098,1.0981,1.0979,1.098)])
    assert len(r.trades)==1
    t=r.trades[0]
    assert t['entry_time']==t['exit_time']
    assert t['exit_reason']=='Stop Loss' and t['pnl_usd']==-10
    assert t['bars_held']==0


def test_stop_gap_fills_at_available_open_not_unavailable_stop_price():
    r=run([(1.1,1.1001,1.0999,1.1),(1.1,1.1001,1.0999,1.1),(1.09,1.0901,1.0899,1.09)])
    assert r.trades[0]['exit_price']==1.09
    assert r.trades[0]['pnl_usd']==-100


def test_intrabar_exit_does_not_backdate_another_entry_to_same_bar_open():
    r=run([(1.1,1.1001,1.0999,1.1),(1.1,1.1001,1.0999,1.1),
           (1.1,1.1001,1.098,1.1),(1.1,1.1001,1.098,1.098)])
    assert len(r.trades)==2
    assert r.trades[1]['entry_time']>r.trades[0]['exit_time']


def test_ohlc_trailing_cannot_use_future_high_to_fill_above_available_price():
    r=run([(1.1,1.1001,1.0999,1.1),(1.1,1.105,1.0998,1.1),
           (1.101,1.1012,1.1008,1.101)],modifier_trailing=True,trail_atr=.5,tp_pips=100)
    assert r.trades[0]['exit_time']>r.trades[0]['entry_time']
    assert r.trades[0]['exit_price']==1.101
    assert r.trades[0]['pnl_usd']==10


def test_daily_sharpe_and_drawdown_are_independent_of_display_sampling():
    from backend.numba_kernels import simulate_backtest_numba
    # Capture full numerical outputs while retaining the actual implementation.
    import backend.backtester as module
    original=module.simulate_backtest_numba
    captured=[]
    def capture(*args):
        result=simulate_backtest_numba(*args);captured.append(result);return result
    module.simulate_backtest_numba=capture
    try:
        rng=np.random.default_rng(2306)
        prices=1.1+np.cumsum(rng.normal(0,.0003,2000))
        rows=[(p,p+.0009,p-.0009,p+.0001) for p in prices]
        result=run(rows)
    finally:module.simulate_backtest_numba=original
    output=captured[0]
    idx,eq=output[-4],output[-3]
    full=pd.Series(eq,index=pd.date_range('2024-01-01 10:00',periods=2000,freq='h',tz='UTC')[idx])
    daily=full.resample('D').last().dropna()
    returns=daily/daily.shift(fill_value=10000)-1
    expected=round(float(returns.mean()/returns.std(ddof=1)*np.sqrt(252)),2)
    assert result.metrics['sharpe_ratio']==expected
    assert result.audit['full_equity_observations']==2000
    assert len(result.equity_curve)<2000
    peak=full.cummax().clip(lower=10000)
    assert result.metrics['max_drawdown_pct']==round(float(((peak-full)/peak*100).max()),2)
    worst=int(np.argmax(((peak-full)/peak).to_numpy()))
    chart_times={p['time'] for p in result.equity_curve}
    assert str(full.index[worst]) in chart_times
    assert str(full.index[int(np.argmax(full.iloc[:worst+1].to_numpy()))]) in chart_times

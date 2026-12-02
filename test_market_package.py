import io
import json
import struct
import zipfile

import numpy as np
import pandas as pd
import pytest

from backend.market_package import MarketPackage, parse_forexsb, parse_histdata, compare
from backend.execution_contract import align_higher_signals
from backend.perps.market_feed import candle_frame
from backend.perps.algorithms import mfp_compatibility
from backend.strategy import Strategy, Condition
from backend.data_manager import DataManager
from backend.historical_data import atomic_frame, atomic_json


def test_forexsb_precise_binary_order_and_volume_not_invented():
    data=struct.pack('<7i',0,110000,110200,109900,110100,0,10)
    result=parse_forexsb(data,{'priceScale':100000,'volumeScale':1})
    assert result.iloc[0].High==1.102 and result.iloc[0].Close==1.101
    assert result.iloc[0].Volume==0
    assert result.index[0]==pd.Timestamp('2000-01-01',tz='UTC')


def test_histdata_fixed_est_not_new_york_dst():
    data=io.BytesIO()
    with zipfile.ZipFile(data,'w') as z:
        z.writestr('EURUSD.csv','20200701 120000;1.1;1.2;1.0;1.15;0\n')
    frame=parse_histdata(data.getvalue())
    assert frame.index[0]==pd.Timestamp('2020-07-01 17:00',tz='UTC')
    assert frame.iloc[0].Volume==0


def test_higher_timeframe_uses_bar_closing_at_decision_not_future():
    lower=pd.date_range('2026-01-01',periods=8,freq='h')
    higher=pd.date_range('2026-01-01',periods=2,freq='4h')
    buy,sell=align_higher_signals(lower,'1h',higher,'4h',np.array([True,False]),np.array([False,True]))
    assert buy.tolist()==[False,False,False,True,True,True,True,False]
    assert sell.tolist()==[False,False,False,False,False,False,False,True]


def test_explicit_intrabar_strategy_rejected_until_tick_model_available():
    with pytest.raises(ValueError,match='intravela'):
        Strategy(signal_timing='every_tick')
    assert Strategy.from_dict(Strategy().to_dict()).signal_timing=='bar_close_next_open'


def test_package_becomes_default_but_old_saved_source_remains(tmp_path):
    manager=DataManager(tmp_path)
    idx=pd.date_range('2020-01-01',periods=240,freq='h',tz='UTC')
    frame=pd.DataFrame({'Open':1.,'High':1.2,'Low':.9,'Close':1.1,'Volume':2.},index=idx)
    path=manager.archive.path('EURUSD','1h','stratix_package')
    atomic_frame(path,frame)
    atomic_json(path.parent/'manifest.json',{'status':'complete','source':'stratix_package','volume_kind':'mixed_unavailable','missing_months':[]})
    atomic_frame(manager.get_file_path('EURUSD','1h','yahoo'),frame*2)
    assert manager.load_data('EURUSD').attrs['data_source']=='stratix_package'
    assert manager.load_data('EURUSD',source='yahoo').iloc[0].Close==2.2
    from backend.backtester import Backtester
    with pytest.raises(ValueError,match='volumen'):
        Backtester().generate_signal_arrays(manager.load_data('EURUSD'),Strategy(buy_conditions=[Condition('MFI',{},'LESS_THAN',target_value=20)]))


def test_disagreeing_histdata_is_quarantined_before_blending(tmp_path):
    idx=pd.date_range('2010-01-01',periods=240,freq='h',tz='UTC')
    frame=pd.DataFrame({'Open':1.,'High':1.2,'Low':.9,'Close':1.1,'Volume':2.},index=idx)
    meta=MarketPackage(tmp_path).publish('EURUSD',{'forexsb':frame,'histdata':frame*2},[])
    assert meta['status']=='complete'
    assert 'histdata' in meta['quarantined_sources']
    assert meta['source_counts']=={'forexsb':240}


def test_mfp_feed_excludes_forming_bar_and_other_provider():
    now=pd.Timestamp('2026-01-10',tz='UTC')
    events=[]
    for t in pd.date_range(end=now-pd.Timedelta(hours=1),periods=220,freq='h'):
        events.append(dict(provider='composite',symbol='XYZ100',interval='1h',openTime=int(t.timestamp()*1000),
            closeTime=int((t+pd.Timedelta(hours=1)).timestamp()*1000)-1,isFinal=True,open='100',high='102',low='99',close='101',volume='10'))
    events.append(events[-1]|{'openTime':int(now.timestamp()*1000),'isFinal':False,'high':'9999'})
    frame=candle_frame(events,'composite','XYZ100','1h',int(now.timestamp()*1000))
    assert len(frame)==220 and frame.High.max()==102
    with pytest.raises(ValueError,match='desactualizado'):
        candle_frame(events,'composite','XYZ100','1h',int((now+pd.Timedelta(days=2)).timestamp()*1000))


def test_mfp_live_never_silently_drops_unsupported_exit_or_lot_model():
    strategy=Strategy(exit_mode='TRAILING_ATR',sizing_mode='FIXED_LOT',buy_conditions=[Condition('RSI',{},'LESS_THAN',target_value=30)])
    reasons=mfp_compatibility(strategy)
    assert any('salidas' in r for r in reasons)
    assert any('monetario' in r for r in reasons)


def test_entry_size_cannot_use_atr_from_the_forming_entry_bar(monkeypatch):
    from backend.backtester import Backtester
    from backend.indicators import indicator_engine
    index=pd.date_range('2024-01-01',periods=100,freq='h')
    frame=pd.DataFrame({'Open':100.,'High':100.1,'Low':99.9,'Close':100.,'Volume':10.},index=index)
    frame.loc[index[-1],['High','Close']]=[150.,149.]
    strategy=Strategy(symbol='BTCUSD',max_daily_trades=100,max_daily_loss_pct=0,max_weekly_loss_pct=0,
        max_monthly_loss_pct=0,max_account_loss_pct=0,buy_conditions=[Condition('RSI',{},'LESS_THAN',target_value=100)])
    engine=Backtester()
    monkeypatch.setattr(engine,'generate_signal_arrays',lambda df,s:(np.ones(len(df),dtype=bool),np.zeros(len(df),dtype=bool)))
    atr=pd.Series(1.,index=index)
    monkeypatch.setattr(indicator_engine,'atr',lambda *a,**kw:atr)
    result=engine.run_backtest(strategy,frame,custom_spread_pips=0,custom_slippage_pips=0,commission_per_lot=0)
    assert result.trades
    first=result.trades[0]
    entry=index.get_loc(pd.Timestamp(first['entry_time']))
    atr.iloc[entry]=100
    changed=engine.run_backtest(strategy,frame,custom_spread_pips=0,custom_slippage_pips=0,commission_per_lot=0)
    assert changed.trades[0]['size_lots']==first['size_lots']

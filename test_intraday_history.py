import json
import struct

import pandas as pd
import pytest

from backend.historical_data import atomic_frame,atomic_json,resample_closed
from backend.history_integrity import gaps
from backend.history_snapshot import publish_snapshot
from backend.intraday_history import IntradayHistory
from backend.data_manager import DataManager
from backend.execution_contract import TF_SECONDS,align_higher_signals


def candles(index):
    return pd.DataFrame(dict(Open=1.,High=1.2,Low=.9,Close=1.1,Volume=3.),index=index)


def test_minute_timeframe_aggregation_never_becomes_monthly():
    f=candles(pd.date_range('2026-10-05',periods=60,freq='min',tz='UTC'))
    result=resample_closed(f,'15m',pd.Timestamp('2026-10-05T01:00Z'))
    assert len(result)==4 and (result.Volume==45).all()


def test_calendar_audit_excludes_weekends_but_reports_an_intraday_hole():
    f=candles(pd.date_range('2026-10-05T00:00Z','2026-10-10T23:45Z',freq='15min'))
    ny=f.index.tz_convert('America/New_York')
    session=(ny.dayofweek<4)|((ny.dayofweek==4)&(ny.hour<17))|((ny.dayofweek==6)&(ny.hour>=17))
    f=f.loc[session].drop(pd.Timestamp('2026-10-06T10:15Z'))
    quality=gaps(f,'15m','EURUSD')
    assert quality['potential_session_missing_bars']==1
    assert quality['calendar_is_authoritative'] is False
    assert quality['potential_missing_intervals'][0]['start'].startswith('2026-10-06 10:15')


def test_intraday_source_is_loaded_and_saved_separately_from_yahoo(tmp_path):
    manager=DataManager(tmp_path);f=candles(pd.date_range('2026-10-05',periods=96,freq='15min',tz='UTC'))
    meta=dict(source='forexsb',status='complete',missing_months=[],volume_kind='forexsb_provider_volume')
    publish_snapshot(manager.archive.root/'forexsb'/'EURUSD',f,None,meta,pd.Timestamp('2026-10-06T00:00Z'),frames={'15m':f})
    loaded=manager.load_data('EURUSD','15m')
    assert loaded.attrs['data_source']=='forexsb' and loaded.VolumeAvailable.all()
    assert loaded.Volume.equals(f.Volume)


def test_unprepared_intraday_never_silently_uses_old_yahoo_data(tmp_path,monkeypatch):
    manager=DataManager(tmp_path)
    old=candles(pd.date_range('2026-10-05',periods=96,freq='15min',tz='UTC'))
    atomic_frame(tmp_path/'EURUSD_15m.parquet',old)
    monkeypatch.setattr(manager,'download_symbol_history',lambda *a:pytest.fail('unexpected Yahoo/network fallback'))
    with pytest.raises(FileNotFoundError,match='Yahoo'):manager.load_data('EURUSD','15m')


def test_refresh_keeps_older_original_bars_and_rejects_changed_units(tmp_path,monkeypatch):
    from backend.historical_data import COLUMNS
    import backend.intraday_history as module
    service=IntradayHistory(tmp_path);path=tmp_path/'forexsb'/'EURUSD'/'15m.parquet'
    old=candles(pd.date_range('2020-01-01',periods=4,freq='15min',tz='UTC'))
    atomic_frame(path,old)
    metadata=dict(symbol='EURUSD',priceScale=100000,volumeScale=1)
    atomic_json(path.with_suffix('.json'),dict(metadata=metadata,cache_window_days=4000))
    newer=old.copy();newer.index+=pd.Timedelta(days=1)
    service.info={'EURUSD':metadata}
    monkeypatch.setattr(module,'fetch',lambda *a,**k:b'original')
    monkeypatch.setattr(module,'parse_forexsb',lambda *a:newer)
    frame,info=service.raw('EURUSD','15m',pd.Timestamp('2020-01-03T00:00Z'),True)
    assert frame.index[0]==old.index[0] and len(frame)==8
    service.info={'EURUSD':dict(metadata,volumeScale=100)}
    before=path.read_bytes()
    with pytest.raises(ValueError,match='units'):service.raw('EURUSD','15m',pd.Timestamp('2020-01-04T00:00Z'),True)
    assert path.read_bytes()==before


def test_bitcoin_incomplete_page_cannot_publish_a_partial_history(tmp_path,monkeypatch):
    import backend.intraday_history as module
    stamp=int(pd.Timestamp('2016-01-01T00:00Z').timestamp())
    payload=json.dumps(dict(data=dict(ohlc=[dict(timestamp=str(stamp),open='1',high='2',low='1',close='1.5',volume='0')]))).encode()
    monkeypatch.setattr(module,'fetch',lambda *a,**k:payload)
    with pytest.raises(ValueError):IntradayHistory(tmp_path).bitcoin(pd.Timestamp('2026-01-01T00:00Z'),True)
    assert not (tmp_path/'intraday_bitstamp'/'BTCUSD'/'manifest.json').exists()


def test_native_repair_cannot_mix_a_different_volume_scale(tmp_path):
    service=IntradayHistory(tmp_path);day=pd.Timestamp('2026-04-15T00:00Z')
    minute=candles(pd.date_range(day,periods=1440,freq='min'))
    minute.Volume=30.
    atomic_frame(tmp_path/'dukascopy'/'EURUSD'/'audit_minutes'/'2026-04-15.parquet',minute)
    frames={tf:resample_closed(minute,tf,day+pd.Timedelta(days=1)) for tf in ('15m','30m')}
    for f in frames.values():f.Volume*=100
    frames['15m']=frames['15m'].drop(day+pd.Timedelta(hours=10,minutes=15))
    frames['30m']=frames['30m'].drop(day+pd.Timedelta(hours=10))
    fixed,reports=service.repair_forex('EURUSD',frames,day+pd.Timedelta(days=1))
    assert reports[0]['status']=='unresolved'
    assert len(fixed['15m'])==95


def test_native_repair_recovers_original_bars_without_interpolation(tmp_path):
    service=IntradayHistory(tmp_path);day=pd.Timestamp('2026-04-15T00:00Z')
    minute=candles(pd.date_range(day,periods=1440,freq='min'));minute.Volume=30.
    atomic_frame(tmp_path/'dukascopy'/'EURUSD'/'audit_minutes'/'2026-04-15.parquet',minute)
    frames={tf:resample_closed(minute,tf,day+pd.Timedelta(days=1)) for tf in ('15m','30m')}
    frames['15m']=frames['15m'].drop(day+pd.Timedelta(hours=10,minutes=15))
    frames['30m']=frames['30m'].drop(day+pd.Timedelta(hours=10))
    fixed,reports=service.repair_forex('EURUSD',frames,day+pd.Timedelta(days=1))
    assert reports[0]['status']=='native_day_verified'
    assert len(fixed['15m'])==96 and fixed['15m'].Volume.iloc[0]==450.
    assert fixed['15m'].QuoteSource.eq('dukascopy_m1').all()


def test_m15_uses_the_shared_closed_bar_contract():
    assert TF_SECONDS['15m']==900
    index=pd.date_range('2026-10-05T00:00Z',periods=5,freq='15min')
    buys,sells=align_higher_signals(index,'15m',index[::4],'1h',pd.array([True,False]),pd.array([False,False]))
    assert list(buys)==[False,False,False,True,True]


def test_ninja_history_protocol_requests_fifteen_minutes_without_a_broker():
    from backend.ninja_rpc import NinjaBroker
    broker=NinjaBroker('test','Sim101','test','EURUSD',1)
    calls=[]
    def rpc(method,**kwargs):
        calls.append((method,kwargs));return []
    broker.rpc=rpc
    broker.copy_rates_from_pos('EURUSD',broker.TIMEFRAME_M15,1,1000)
    assert calls==[('bars',dict(minutes=15,count=1000))]


def test_native_cfd_hourly_is_preferred_without_mixing_mirror_volume(tmp_path,monkeypatch):
    service=IntradayHistory(tmp_path);end=pd.Timestamp('2026-01-01T00:00Z')
    native=candles(pd.date_range(pd.Timestamp('2016-01-01',tz='UTC'),end,freq='h',inclusive='left'))
    publish_snapshot(tmp_path/'dukascopy'/'XAUUSD',native,None,dict(status='complete',source='dukascopy',
        requested_start='2016-01-01T00:00Z',requested_end=str(end),volume_kind='provider_quote_volume',price_side='bid'),end)
    minute=candles(pd.date_range(pd.Timestamp('2016-01-01',tz='UTC'),end,freq='15min',inclusive='left'))
    minute.Volume=100.
    monkeypatch.setattr(service,'raw',lambda symbol,tf,end,refresh:(minute if tf=='15m' else resample_closed(minute,'30m',end),dict(metadata={},sha256='fixture')))
    service.update('XAUUSD',end,False,True)
    selected=service.archive.metadata('XAUUSD','stratix_package')
    output=pd.read_parquet(service.archive.path('XAUUSD','1h','stratix_package'))
    assert selected['native_source']=='dukascopy'
    assert output.Volume.eq(3.).all()  # Never splice the mirror's different volume units into H1.


@pytest.mark.parametrize('native_volume,restored',[(1200.,True),(120000.,False)])
def test_hourly_recovery_uses_original_rows_only_with_compatible_units(tmp_path,monkeypatch,native_volume,restored):
    service=IntradayHistory(tmp_path);end=pd.Timestamp('2026-01-01T00:00Z');start=pd.Timestamp('2016-01-01',tz='UTC')
    native=candles(pd.date_range(start,end,freq='h',inclusive='left'));native.Volume=native_volume
    publish_snapshot(tmp_path/'dukascopy'/'EURUSD',native,None,dict(status='complete',source='dukascopy',
        requested_start=str(start),requested_end=str(end),volume_kind='provider_quote_volume',price_side='bid'),end)
    minute=candles(pd.date_range(start,end,freq='15min',inclusive='left'))
    minute.Volume=300.
    missing=pd.Timestamp('2020-05-05T10:00Z')
    thirty=resample_closed(minute,'30m',end).drop([missing,missing+pd.Timedelta(minutes=30)])
    monkeypatch.setattr(service,'raw',lambda symbol,tf,end,refresh:(minute if tf=='15m' else thirty,dict(metadata={},sha256='fixture')))
    monkeypatch.setattr(service,'repair_forex',lambda symbol,frames,end:(frames,[]))
    service.update('EURUSD',end,False,True)
    output=pd.read_parquet(service.archive.path('EURUSD','1h','stratix_package'))
    assert (missing in output.index)==restored
    if restored:assert output.loc[missing,'QuoteSource']=='dukascopy_h1' and output.loc[missing,'Volume']==1200.


def test_lagging_source_cannot_evict_old_days_before_new_bars_arrive(tmp_path,monkeypatch):
    service=IntradayHistory(tmp_path);old_end=pd.Timestamp('2026-01-15T00:00Z')
    f=candles(pd.date_range(old_end-pd.DateOffset(years=10),old_end,freq='15min',inclusive='left'))
    path=tmp_path/'forexsb'/'EURUSD'/'manifest.json'
    atomic_json(path,dict(status='complete',requested_end=str(old_end),timeframes={'15m':dict(end=str(f.index[-1]))}))
    before=path.read_bytes()
    monkeypatch.setattr(service,'raw',lambda symbol,tf,end,refresh:(f,{}))
    monkeypatch.setattr(service,'repair_forex',lambda symbol,frames,end:(frames,[]))
    result=service.update('EURUSD',old_end+pd.Timedelta(days=1),False)
    assert result['status']=='no_new_closed_bars'
    assert path.read_bytes()==before


def test_scheduler_retries_a_lagging_intraday_source(tmp_path,monkeypatch):
    from backend.history_maintenance import DailyHistory
    service=DailyHistory(tmp_path)
    atomic_json(tmp_path/'forexsb'/'EURUSD'/'manifest.json',dict(status='complete'))
    monkeypatch.setattr(IntradayHistory,'update',lambda *a,**k:dict(status='no_new_closed_bars'))
    result=service.run(['EURUSD'],end='2026-01-16')
    assert result['status']=='partial' and result['pending_sources']==['EURUSD/intraday']

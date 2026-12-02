import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from backend.historical_data import atomic_frame,atomic_json,HistoricalArchive,resample_closed
from backend.history_maintenance import DailyHistory
from backend.history_snapshot import publish_snapshot
from backend.volume_data import require_volume
from backend.data_manager import DataManager
from backend.indicators import indicator_engine


def candles(start,days):
    index=pd.date_range(start,periods=24*days,freq='h',tz='UTC')
    return pd.DataFrame(dict(Open=1.,High=1.2,Low=.9,Close=1.1,Volume=3.),index=index)


def prepare(tmp_path):
    manager=DataManager(tmp_path);root=manager.archive.root
    frame=candles('2026-11-10',10)
    lineage=pd.DataFrame({'source':['histdata']*48+['dukascopy']*(len(frame)-48)},index=frame.index)
    frame.loc[frame.index[:48],'Volume']=0
    directory=root/'stratix_package'/'EURUSD'
    atomic_frame(directory/'1h.parquet',frame);atomic_frame(directory/'provenance.parquet',lineage)
    for tf in ('4h','1d'):atomic_frame(directory/f'{tf}.parquet',resample_closed(frame,tf,pd.Timestamp('2026-11-20',tz='UTC')))
    atomic_json(directory/'manifest.json',dict(status='complete',source='stratix_package',volume_kind='mixed_unavailable',
        requested_start='2026-11-10',requested_end='2026-11-20',missing_months=[]))
    return manager,DailyHistory(root),frame


def test_legacy_volume_is_checked_on_selected_range_not_entire_package(tmp_path):
    manager,service,frame=prepare(tmp_path)
    with pytest.raises(ValueError,match='sin volumen'):require_volume(manager.load_data('EURUSD'))
    recent=manager.load_data('EURUSD',start_date='2026-11-12')
    require_volume(recent)
    assert recent.VolumeAvailable.all()
    meta=service.annotate('EURUSD')
    assert meta['volume_window']['start'].startswith('2026-11-12')
    assert manager.archive.path('EURUSD','1h','stratix_package').is_file()


def test_rolling_update_adds_two_days_then_removes_exactly_two_old_days(tmp_path,monkeypatch):
    manager,service,original=prepare(tmp_path);service.annotate('EURUSD')
    monkeypatch.setattr(service,'_month',lambda *args:candles('2026-11-20',3))
    result=service.update('EURUSD','stratix_package',pd.Timestamp('2026-11-22',tz='UTC'),0)
    frame=manager.load_data('EURUSD')
    assert result['status']=='updated' and len(frame)==len(original)
    assert frame.index[0]==pd.Timestamp('2026-11-12',tz='UTC')
    assert frame.index[-1]==pd.Timestamp('2026-11-21 23:00',tz='UTC')
    require_volume(frame)
    meta=manager.archive.metadata('EURUSD','stratix_package')
    assert meta['window_days']==10
    for tf in ('4h','1d'):
        aggregate=manager.load_data('EURUSD',tf)
        assert aggregate.VolumeAvailable.all()
        assert aggregate.index[-1]+pd.Timedelta(tf)<=pd.Timestamp('2026-11-22',tz='UTC')
    revision=meta['revision']
    assert service.update('EURUSD','stratix_package',pd.Timestamp('2026-11-22',tz='UTC'),0)['status']=='already_current'
    assert manager.archive.metadata('EURUSD','stratix_package')['revision']==revision


def test_provider_failure_preserves_active_history_without_eviction(tmp_path,monkeypatch):
    manager,service,original=prepare(tmp_path);service.annotate('EURUSD')
    manifest=service.root/'stratix_package'/'EURUSD'/'manifest.json';previous=manifest.read_bytes()
    def fail(*args):raise TimeoutError('provider delayed')
    monkeypatch.setattr(service,'_month',fail)
    status=service.run(['EURUSD'],end='2026-11-22',repair_months=0)
    assert status['status']=='partial'
    assert previous==manifest.read_bytes()
    assert len(manager.load_data('EURUSD'))==len(original)


def test_failed_snapshot_never_replaces_manifest(tmp_path,monkeypatch):
    import backend.history_snapshot as snapshots
    manager,service,original=prepare(tmp_path);service.annotate('EURUSD')
    directory=service.root/'stratix_package'/'EURUSD';before=(directory/'manifest.json').read_bytes()
    real=snapshots.atomic_frame
    def fail(path,data):
        if Path(path).name=='4h.parquet':raise OSError('disk full')
        real(path,data)
    monkeypatch.setattr(snapshots,'atomic_frame',fail)
    with pytest.raises(OSError):publish_snapshot(directory,original,None,{},pd.Timestamp('2026-11-20',tz='UTC'))
    assert (directory/'manifest.json').read_bytes()==before
    assert manager.archive.path('EURUSD','4h','stratix_package').exists()


def test_zero_volume_is_not_replaced_with_one_and_mfi_handles_one_sided_flow():
    frame=candles('2026-01-01',1).iloc[:4].copy()
    frame.Volume=[2.,0.,0.,2.]
    assert indicator_engine.volume_sma(frame,2).iloc[2]==0
    frame.loc[frame.index[1:3],['Open','High','Low','Close']]=[10.,12.,9.,11.]
    vwap=indicator_engine.vwap(frame)
    assert vwap.iloc[1]==vwap.iloc[0] and vwap.iloc[2]==vwap.iloc[0]
    zero=frame.copy();zero.Volume=0
    with pytest.raises(ValueError,match='cero'):require_volume(zero)
    increasing=candles('2026-01-01',1)
    increasing['Close']=np.arange(24)+1.;increasing['High']=increasing.Close+.1;increasing['Low']=increasing.Close-.1
    assert indicator_engine.mfi(increasing,3).iloc[-1]==100


def test_scheduler_runs_after_three_utc_and_retries_failed_cycle(tmp_path):
    service=DailyHistory(tmp_path)
    assert not service.due('2026-11-22T02:59:00Z')
    assert service.due('2026-11-22T03:00:00Z')
    atomic_json(service.state_path,dict(status='completed',target_end='2026-11-22 00:00:00+00:00',started_at=0))
    assert not service.due('2026-11-22T04:00:00Z')
    atomic_json(service.state_path,dict(status='partial',target_end='2026-11-22 00:00:00+00:00',started_at=0))
    assert service.due('2026-11-22T04:00:00Z')


def test_revisions_and_expired_download_cache_are_bounded(tmp_path,monkeypatch):
    manager,service,original=prepare(tmp_path);service.annotate('EURUSD')
    monkeypatch.setattr(service,'_month',lambda symbol,stamp,end:candles('2026-11-20',10))
    old=service.root/'dukascopy'/'EURUSD'/'days'/'2000-01-01.parquet';atomic_frame(old,original)
    for day in (21,22,23):service.update('EURUSD','stratix_package',pd.Timestamp(f'2026-11-{day}',tz='UTC'),0)
    assert len(list((service.root/'stratix_package'/'EURUSD'/'snapshots').iterdir()))==2
    assert not old.exists()


def test_incomplete_aggregate_retains_unavailable_volume_flag():
    frame=candles('2026-01-01',1);frame['VolumeAvailable']=True
    frame.loc[frame.index[1],'VolumeAvailable']=False
    result=resample_closed(frame,'4h',pd.Timestamp('2026-01-02',tz='UTC'))
    assert not result.VolumeAvailable.iloc[0] and result.VolumeAvailable.iloc[1]


def test_volume_research_dates_survive_strategy_serialization():
    from backend.strategy import Strategy
    value=Strategy(research_start_date='2015-01-01',research_end_date='2025-12-31',data_source='stratix_package')
    saved=Strategy.from_dict(value.to_dict())
    assert saved.research_start_date=='2015-01-01' and saved.research_end_date=='2025-12-31'


def test_volume_history_never_silently_shortens_requested_range(tmp_path):
    from backend.volume_data import prepare_volume_history
    manager,service,original=prepare(tmp_path)
    with pytest.raises(ValueError,match='sin volumen'):prepare_volume_history(manager.load_data('EURUSD'))
    frame=prepare_volume_history(manager.load_data('EURUSD',start_date='2026-11-12'))
    assert len(frame)==len(original)-48
    assert frame.attrs['research_start_date']=='2026-11-12'
    require_volume(frame)

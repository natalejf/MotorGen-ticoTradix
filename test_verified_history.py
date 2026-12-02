import pandas as pd
import pytest

from backend.verified_history import audit,VerifiedHistory
from backend.historical_data import atomic_frame,atomic_json,HistoricalArchive


def source_frame():
    index=pd.date_range('2016-01-01','2026-01-01',freq='h',inclusive='left',tz='UTC')
    return pd.DataFrame(dict(Open=1.,High=1.2,Low=.9,Close=1.1,Volume=2.),index=index)


def test_audit_requires_ten_year_coverage_and_volume_every_month():
    frame=source_frame();start=frame.index[0];end=pd.Timestamp('2026-01-01',tz='UTC')
    assert audit(frame,start,end,{'status':'complete'})['months']==120
    with pytest.raises(ValueError,match='coverage'):audit(frame.iloc[-100:],start,end,{'status':'complete'})
    broken=frame.copy();broken.loc['2020-01','Volume']=0
    with pytest.raises(ValueError,match='month'):audit(broken,start,end,{'status':'complete'})
    with pytest.raises(ValueError,match='missing'):audit(frame,start,end,{'status':'partial','missing_months':['2019-01']})


def test_builder_uses_native_ohlcv_preserves_zero_volume_and_marks_no_synthetic_bars(tmp_path):
    frame=source_frame();frame.iloc[20,frame.columns.get_loc('Volume')]=0
    directory=tmp_path/'dukascopy'/'EURUSD';atomic_frame(directory/'1h.parquet',frame)
    atomic_json(directory/'manifest.json',dict(status='complete',missing_months=[],requested_start='2016-01-01T00:00:00Z',
        requested_end='2026-01-01T00:00:00Z',price_side='bid',volume_kind='provider_quote_volume'))
    result=VerifiedHistory(tmp_path).build(['EURUSD'],end='2026-01-01T00:00:00Z')
    assert result['status']=='completed',result
    archive=HistoricalArchive(tmp_path);meta=archive.metadata('EURUSD','stratix_package')
    output=pd.read_parquet(archive.path('EURUSD','1h','stratix_package'))
    assert len(output)==len(frame) and output.Volume.iloc[20]==0
    assert meta['quality']['synthetic_bars']==0 and meta['window_years']==10
    assert meta['source_counts']=={'dukascopy':len(frame)}
    assert output.VolumeAvailable.all()


def test_incomplete_native_download_does_not_replace_previous_active_package(tmp_path):
    archive=HistoricalArchive(tmp_path);directory=tmp_path/'stratix_package'/'EURUSD'
    atomic_json(directory/'manifest.json',{'status':'complete','sentinel':'preserve'})
    before=(directory/'manifest.json').read_bytes()
    result=VerifiedHistory(tmp_path).build(['EURUSD'],end='2026-01-01T00:00:00Z')
    assert result['status']=='partial' and result['errors']
    assert (directory/'manifest.json').read_bytes()==before


def test_complete_mirror_is_used_as_whole_source_without_zero_to_one_transform(tmp_path,monkeypatch):
    frame=source_frame()
    mirror=frame.resample('30min').ffill()  # Synthetic fixture only; importer never fills observations.
    mirror.iloc[20,mirror.columns.get_loc('Volume')]=0
    directory=tmp_path/'forexsb'/'EURUSD';atomic_frame(directory/'30m.parquet',mirror)
    atomic_json(directory/'30m.json',dict(metadata={},sha256='fixture-raw-checksum'))
    result=VerifiedHistory(tmp_path).build(['EURUSD'],end='2026-01-01T00:00:00Z')
    assert result['status']=='completed',result
    archive=HistoricalArchive(tmp_path);meta=archive.metadata('EURUSD','stratix_package')
    assert meta['native_source']=='forexsb' and meta['raw_sha256']=='fixture-raw-checksum'
    assert meta['source_counts']=={'forexsb':len(frame)}
    output=pd.read_parquet(archive.path('EURUSD','1h','stratix_package'))
    assert output.Volume.iloc[10]==2  # 0+2, never 1+2.
    from backend.history_maintenance import DailyHistory
    service=DailyHistory(tmp_path)
    latest=pd.concat([output.drop(columns='VolumeAvailable'),frame.iloc[:24].set_axis(pd.date_range('2026-01-01',periods=24,freq='h',tz='UTC'))])
    def refreshed(self,symbol,end,refresh=False):
        assert refresh
        return latest,dict(status='complete',volume_kind='forexsb_provider_volume')
    monkeypatch.setattr(VerifiedHistory,'mirror',refreshed)
    monkeypatch.setattr(service,'delta',lambda *args:pytest.fail('must not mix native volume into mirror'))
    service.update('EURUSD','stratix_package',pd.Timestamp('2026-01-02',tz='UTC'))
    updated=archive.metadata('EURUSD','stratix_package')
    assert updated['native_source']=='forexsb' and set(updated['source_counts'])=={'forexsb'}


def test_daily_mirror_can_refresh_after_only_active_package_is_copied_to_vps(tmp_path,monkeypatch):
    import struct
    from backend.market_package import MarketPackage
    directory=tmp_path/'stratix_package'/'EURUSD'
    atomic_json(directory/'manifest.json',dict(status='complete',source_metadata=dict(symbol='EURUSD',priceScale=100000,volumeScale=1)))
    minutes=int((pd.Timestamp('2026-01-01',tz='UTC')-pd.Timestamp('2000-01-01',tz='UTC')).total_seconds()/60)
    content=b''.join(struct.pack('<7i',minutes+offset,100000,100200,99900,100100,volume,2) for offset,volume in [(0,0),(30,5)])
    monkeypatch.setattr(MarketPackage,'get',lambda *args,**kwargs:content)
    frame,meta=VerifiedHistory(tmp_path).mirror('EURUSD',pd.Timestamp('2026-01-02',tz='UTC'),refresh=True)
    assert frame.Volume.iloc[0]==5
    assert meta['raw_sha256']
    assert (tmp_path/'forexsb'/'EURUSD'/'30m.json').exists()

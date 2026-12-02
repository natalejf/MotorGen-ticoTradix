"""Offline verification of active OHLCV against original cached observations. No orders/network."""
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import pandas as pd
from backend.historical_data import ROOT,INSTRUMENTS,COLUMNS,HistoricalArchive,resample_closed,atomic_json
from backend.data_manager import DataManager
from backend.backtester import Backtester
from backend.strategy import Strategy,Condition


def verify():
    archive=HistoricalArchive(ROOT);manager=DataManager();engine=Backtester()
    totals=dict(instruments=0,timeframes=0,indicator_checks=0,original_value_checks=0,synthetic_bars=0)
    for symbol in INSTRUMENTS:
        source='intraday_bitstamp' if symbol=='BTCUSD' else 'forexsb'
        meta=archive.metadata(symbol,source);end=pd.Timestamp(meta['requested_end'])
        hourly_reference=None
        for tf in ('15m','30m'):
            actual=manager.load_data(symbol,tf)
            if symbol=='BTCUSD':
                parts=[pd.read_parquet(p) for p in sorted((ROOT/'bitstamp'/'BTCUSD'/'intraday_chunks').glob('*.parquet'))]
                original=pd.concat(parts).sort_index()
                assert not original.index.has_duplicates
                if tf=='30m':original=resample_closed(original,tf,end)
            else:
                original=pd.read_parquet(ROOT/'forexsb'/symbol/f'{tf}.parquet')[COLUMNS]
                for check in meta['intraday_quality'][tf]['native_day_checks']:
                    if check['status']!='native_day_verified':continue
                    day=pd.Timestamp(check['day']);path=ROOT/'dukascopy'/symbol/'audit_minutes'/f'{day:%Y-%m-%d}.parquet'
                    assert hashlib.sha256(path.read_bytes()).hexdigest()==check['minute_sha256']
                    native=resample_closed(pd.read_parquet(path),tf,end)
                    native=native.loc[(native.Volume>0)|(native.High!=native.Low),COLUMNS]
                    original=pd.concat([original.loc[(original.index<day)|(original.index>=day+pd.Timedelta(days=1))],native]).sort_index()
            if tf=='30m':
                hourly_reference=resample_closed(original,'1h',end)
                hourly_reference=hourly_reference.loc[hourly_reference.index>=original.index[0].ceil('h')]
            original=original.loc[(original.index>=pd.Timestamp(meta['intraday_quality'][tf]['requested_start']))&(original.index+pd.Timedelta(tf)<=end)]
            pd.testing.assert_frame_equal(actual[COLUMNS],original[COLUMNS],check_freq=False)
            assert actual.VolumeAvailable.all()
            totals['original_value_checks']+=1
        for tf in ('1h','4h','1d'):
            actual=manager.load_data(symbol,tf)
            if tf=='1h':
                package=archive.metadata(symbol,'stratix_package')
                primary=package['native_source']
                if primary in ('dukascopy','bitstamp'):
                    expected=pd.read_parquet(archive.path(symbol,'1h',primary))
                else:
                    expected=hourly_reference
                    for check in package.get('quality',{}).get('native_h1_day_recoveries',[]):
                        day=pd.Timestamp(check['day'])
                        native=pd.read_parquet(archive.path(symbol,'1h','dukascopy'))
                        native=native.loc[(native.index>=day)&(native.index<day+pd.Timedelta(days=1))]
                        expected=pd.concat([expected.loc[(expected.index<day)|(expected.index>=day+pd.Timedelta(days=1))],native[COLUMNS]]).sort_index()
                pd.testing.assert_frame_equal(actual[COLUMNS],expected[COLUMNS],check_freq=False)
                totals['original_value_checks']+=1
            else:
                hour=manager.load_data(symbol,'1h')
                expected=resample_closed(hour,tf,end)
                pd.testing.assert_frame_equal(actual[COLUMNS],expected[COLUMNS],check_freq=False)
                totals['original_value_checks']+=1
        for tf in ('15m','30m','1h','4h','1d'):
            sample=manager.load_data(symbol,tf).tail(400)
            for indicator in ('MFI','OBV','VOLUME_SMA','CMF','VWAP'):
                strategy=Strategy(symbol=symbol,timeframe=tf,buy_conditions=[Condition(indicator,{},'GREATER_THAN',target_value=0)])
                buys,sells=engine.generate_signal_arrays(sample,strategy)
                assert len(buys)==len(sample) and len(sells)==len(sample)
                totals['indicator_checks']+=1
            totals['timeframes']+=1
        totals['instruments']+=1
    atomic_json(ROOT/'value-verification.json',totals)
    return totals


if __name__=='__main__':print(json.dumps(verify()),flush=True)

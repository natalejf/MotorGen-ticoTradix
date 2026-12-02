"""Original M15/M30 OHLCV, bounded retention, and an explicit per-timeframe gap audit."""
import datetime as dt
import hashlib
import json
import concurrent.futures
import lzma
import struct
from pathlib import Path

import pandas as pd

from backend.historical_data import (ROOT,INSTRUMENTS,COLUMNS,HistoricalArchive,atomic_frame,
    atomic_json,validate,resample_closed,fetch,download_lock)
from backend.market_package import MarketPackage,parse_forexsb,unpack_http,compare
from backend.history_snapshot import publish_snapshot
from backend.history_integrity import gaps


class IntradayHistory:
    def __init__(self,root=ROOT):
        self.root=Path(root);self.archive=HistoricalArchive(root);self.info=None

    def raw(self,symbol,tf,end,refresh):
        path=self.root/'forexsb'/symbol/f'{tf}.parquet'
        info_path=path.with_suffix('.json')
        old=json.loads(info_path.read_text(encoding='utf-8')) if info_path.exists() else {}
        if path.exists() and (not refresh or old.get('checked_day')==str(end)):
            return validate(pd.read_parquet(path)),old
        if self.info is None:
            self.info=json.loads(unpack_http(fetch('https://data.forexsb.com/datafeed/info/premium.json.gz',attempts=2)))
        metadata=self.info[INSTRUMENTS[symbol][0]]
        minutes={'15m':15,'30m':30}[tf]
        url=f"https://data.forexsb.com/datafeed/data/dukascopy/{metadata['symbol']}{minutes}.lb.gz"
        content=fetch(url,attempts=2);frame=parse_forexsb(content,metadata)
        old_frame=validate(pd.read_parquet(path)) if path.exists() else None
        if old_frame is not None and compare(old_frame,frame)['status']=='review':
            raise ValueError('Provider changed prices; previous active dataset retained')
        previous_metadata=old.get('metadata',{})
        for key in ('priceScale','volumeScale'):
            if key in previous_metadata and previous_metadata[key]!=metadata.get(key):
                raise ValueError('Provider changed units; refuse to mix volume/price scales')
        duration=old.get('cache_window_days',int((end-frame.index[0]).days)+1)
        if old_frame is not None:
            frame=pd.concat([old_frame,frame]);frame=frame.loc[~frame.index.duplicated(keep='last')].sort_index()
        frame=validate(frame.loc[frame.index>=end-pd.Timedelta(days=duration)])
        info=dict(metadata=metadata,sha256=hashlib.sha256(content).hexdigest(),url=url,
                  checked_day=str(end),raw_start=str(frame.index[0]),raw_end=str(frame.index[-1]),raw_bars=len(frame),cache_window_days=duration)
        atomic_frame(path,frame);atomic_json(info_path,info)
        return frame,info

    def bitcoin(self,end,refresh):
        start=end-pd.DateOffset(years=10);parts=[]
        directory=self.root/'bitstamp'/'BTCUSD'/'intraday_chunks'
        # Independent exchange series; never replace Bitstamp by a Dukascopy crypto CFD.
        anchor=pd.Timestamp((int(start.timestamp())//864000)*864000,unit='s',tz='UTC')
        for lower in pd.date_range(anchor,end,freq='10D',inclusive='left'):
            upper=min(lower+pd.Timedelta(days=10),end)
            path=directory/f'{lower:%Y%m%d}.parquet'
            part=validate(pd.read_parquet(path)) if path.exists() else None
            if part is None or part.index[-1]+pd.Timedelta(minutes=15)<upper:
                url=f'https://www.bitstamp.net/api/v2/ohlc/btcusd/?step=900&limit=1000&start={int(lower.timestamp())}&end={int(upper.timestamp())-1}&exclude_current_candle=true'
                content=fetch(url,attempts=2)
                rows=json.loads(content)['data']['ohlc'];part=pd.DataFrame(rows)
                part.index=pd.DatetimeIndex(pd.to_datetime(part.pop('timestamp').astype(int),unit='s',utc=True),name='Date')
                part=part.rename(columns={c:c.title() for c in part.columns})[COLUMNS].astype(float)
                part=validate(part.loc[(part.index>=lower)&(part.index+pd.Timedelta(minutes=15)<=upper)])
                expected=int((upper-lower)/pd.Timedelta(minutes=15))
                if len(part)!=expected:raise ValueError(f'Bitstamp M15 incomplete at {lower}: {len(part)}/{expected}; no fill permitted')
                atomic_frame(path,part)
                atomic_json(path.with_suffix('.json'),dict(url=url,sha256=hashlib.sha256(content).hexdigest(),requested_end=str(upper)))
            parts.append(part)
        frame=validate(pd.concat(parts).sort_index())
        return frame,dict(url='https://www.bitstamp.net/api/v2/ohlc/btcusd/',raw_start=str(frame.index[0]),raw_end=str(frame.index[-1]))

    def repair_forex(self,symbol,raw_frames,end):
        """Recover original observations only after checking source units on overlapping bars."""
        currencies={'AUD','CAD','CHF','EUR','GBP','JPY','NZD','USD'}
        if len(symbol)!=6 or symbol[:3] not in currencies or symbol[3:] not in currencies:return raw_frames,[]
        dates=set();reports=[]
        for tf,years in [('15m',5),('30m',10)]:
            f=raw_frames[tf].loc[raw_frames[tf].index>=end-pd.DateOffset(years=years)]
            for interval in gaps(f,tf,symbol)['potential_missing_intervals']:
                for day in pd.date_range(pd.Timestamp(interval['start']).normalize(),pd.Timestamp(interval['end']).normalize(),freq='D'):
                    # Holiday-adjacent hours remain explicitly reported, not "repaired" as a normal session.
                    if day.dayofweek<5 and not ((day.month==12 and day.day>=24) or (day.month==1 and day.day<=2)):
                        dates.add(day)
        directory=self.root/'dukascopy'/symbol/'audit_minutes'
        latest_day=end-pd.Timedelta(days=1)
        if latest_day.dayofweek<5:dates.add(latest_day)
        native_meta=self.archive.metadata(symbol,'dukascopy')
        if native_meta and native_meta.get('status')=='complete':
            native_hour=pd.read_parquet(self.archive.path(symbol,'1h','dukascopy'))
            mirror_hour=resample_closed(raw_frames['30m'],'1h',end)
            for stamp in native_hour.index.difference(mirror_hour.index):
                if raw_frames['30m'].index[0]<=stamp<end:dates.add(stamp.normalize())
        calibrated=False
        for day in sorted(dates,key=lambda d:(d!=latest_day,d))[:64]:
            path=directory/f'{day:%Y-%m-%d}.parquet';url=f'http://datafeed.dukascopy.com/datafeed/{symbol}/{day.year}/{day.month-1:02d}/{day.day:02d}/BID_candles_min_1.bi5'
            try:
                if path.exists():minute=validate(pd.read_parquet(path))
                else:
                    payload=fetch(url,attempts=2);decoded=lzma.decompress(payload)
                    if len(decoded)%24:raise ValueError('Invalid native minute payload')
                    minute=pd.DataFrame(struct.iter_unpack('>5If',decoded),columns=['seconds','Open','Close','Low','High','Volume'])
                    if minute.empty or (minute.seconds%60!=0).any() or (minute.seconds>=86400).any():raise ValueError('Invalid native minute timestamps')
                    minute.index=pd.DatetimeIndex(day+pd.to_timedelta(minute.pop('seconds'),unit='s'),name='Date')
                    minute[['Open','High','Low','Close']]/=INSTRUMENTS[symbol][1]
                    minute=validate(minute[COLUMNS]);atomic_frame(path,minute)
                    atomic_json(path.with_suffix('.json'),dict(url=url,sha256=hashlib.sha256(payload).hexdigest()))
                native=resample_closed(minute,'15min',day+pd.Timedelta(days=1))
                overlap=native.join(raw_frames['15m'],how='inner',lsuffix='_native',rsuffix='_mirror')
                overlap=overlap.loc[(overlap.Volume_native>100)&(overlap.Volume_mirror>0)]
                # For older days compare the M30 feed instead, with its own observed volume.
                if len(overlap)<20:
                    native30=resample_closed(minute,'30min',day+pd.Timedelta(days=1))
                    overlap=native30.join(raw_frames['30m'],how='inner',lsuffix='_native',rsuffix='_mirror')
                    overlap=overlap.loc[(overlap.Volume_native>100)&(overlap.Volume_mirror>0)]
                ratios=overlap.Volume_mirror/overlap.Volume_native
                exact=(overlap.Close_native-overlap.Close_mirror).abs()<=1/INSTRUMENTS[symbol][1]+1e-12
                if len(overlap)<20 and calibrated:
                    # Short Sunday/holiday sessions use the independently checked same feed units;
                    # available overlapping prices still have to agree.
                    compatible=not len(overlap) or exact.mean()>=.9
                else:
                    compatible=len(overlap)>=20 and exact.mean()>=.9 and .99<=ratios.median()<=1.01 and (ratios-1).abs().quantile(.9)<=.03
                if not compatible:
                    raise ValueError('Native/mirror price or volume units not sufficiently consistent; no replacement')
                if len(overlap)>=20:calibrated=True
                counts={};no_quotes={}
                for tf in ('15m','30m'):
                    observed=resample_closed(minute,tf,end)
                    active=observed.loc[(observed.Volume>0)|(observed.High!=observed.Low)].copy()
                    current=raw_frames[tf];current_day=current.loc[(current.index>=day)&(current.index<day+pd.Timedelta(days=1))]
                    counts[tf]=int(len(active.index.difference(current_day.index)))
                    no_quotes[tf]=[str(v) for v in observed.index[(observed.Volume==0)&(observed.High==observed.Low)]]
                    active['QuoteSource']='dukascopy_m1'
                    if 'QuoteSource' not in current:current=current.assign(QuoteSource='forexsb')
                    result=pd.concat([current.loc[(current.index<day)|(current.index>=day+pd.Timedelta(days=1))],active]).sort_index()
                    raw_frames[tf]=validate(result)
                reports.append(dict(day=str(day),status='native_day_verified',added_original_bars=counts,
                    volume_ratio_median=float(ratios.median()) if len(ratios) else None,exact_close_share=float(exact.mean()) if len(exact) else None,
                    used_previously_checked_feed_units=len(overlap)<20,reference=url,
                    confirmed_no_quote_intervals=no_quotes,minute_sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
            except Exception as exc:reports.append(dict(day=str(day),status='unresolved',message=str(exc)[:180]))
        return raw_frames,reports

    def update(self,symbol,end=None,refresh=True,extend_hourly=False):
        end=pd.Timestamp(end or dt.datetime.now(dt.timezone.utc)).normalize()
        end=end.tz_localize('UTC') if end.tzinfo is None else end.tz_convert('UTC')
        previous=self.archive.metadata(symbol,'intraday_bitstamp' if symbol=='BTCUSD' else 'forexsb')
        frames={};raw_info={};quality={}
        if symbol=='BTCUSD':
            minute,info=self.bitcoin(end,refresh)
            raw_frames={'15m':minute,'30m':resample_closed(minute,'30min',end)}
            raw_info={'15m':info,'30m':info};provider='bitstamp'
        else:
            raw_frames={}
            for tf in ('15m','30m'):
                raw_frames[tf],raw_info[tf]=self.raw(symbol,tf,end,refresh)
            provider='forexsb'
        raw_frames,repairs=self.repair_forex(symbol,raw_frames,end) if provider=='forexsb' else (raw_frames,[])
        for tf,years in [('15m',5),('30m',10)]:
            raw=raw_frames[tf];start=end-pd.DateOffset(years=years)
            frame=raw.loc[(raw.index>=start)&(raw.index+pd.Timedelta(tf)<=end)].copy()
            if frame.empty or frame.index[0]>start+pd.Timedelta(days=4):
                raise ValueError(f'{tf}: source does not cover {years} years; no reconstructed bars permitted')
            if frame.index[-1]+pd.Timedelta(tf)<end-pd.Timedelta(days=4):raise ValueError(f'{tf}: stale provider tail')
            expected_months=pd.period_range(start.tz_localize(None),(end-pd.Timedelta(seconds=1)).tz_localize(None),freq='M')
            observed_months=frame.index.tz_localize(None).to_period('M').unique()
            if len(expected_months.difference(observed_months)):raise ValueError(f'{tf}: missing whole months; previous dataset retained')
            if frame.index.to_series().diff().max()>pd.Timedelta(days=7):raise ValueError(f'{tf}: gap exceeds seven days; previous dataset retained')
            if not (frame.Volume.groupby(frame.index.tz_localize(None).to_period('M')).sum()>0).all():raise ValueError('Month without usable volume')
            frame['VolumeAvailable']=True;frames[tf]=frame
            previous_end=(previous or {}).get('timeframes',{}).get(tf,{}).get('end')
            if previous_end and end>pd.Timestamp(previous['requested_end']) and frame.index[-1]<=pd.Timestamp(previous_end):
                return dict(status='no_new_closed_bars',source=provider,retained_previous_revision=True,timeframe=tf)
            quality[tf]=dict(gaps(frame,tf,symbol),requested_start=str(start),requested_end=str(end),window_years=years,
                             source=provider,raw=raw_info[tf],zero_volume_bars=int((frame.Volume==0).sum()))
            quality[tf]['native_day_checks']=repairs
        # Keep the longest original M30-derived H1 series, not an upsample of H1 to M15.
        hour=resample_closed(raw_frames['30m'],'1h',end)
        hour=hour.loc[hour.index>=raw_frames['30m'].index[0].ceil('h')]
        hour['QuoteSource']=provider
        for check in repairs:
            if check['status']=='native_day_verified':
                day=pd.Timestamp(check['day'])
                hour.loc[(hour.index>=day)&(hour.index<day+pd.Timedelta(days=1)),'QuoteSource']='dukascopy_m1'
        hourly_repairs=[]
        currencies={'AUD','CAD','CHF','EUR','GBP','JPY','NZD','USD'}
        native_meta=self.archive.metadata(symbol,'dukascopy') if symbol[:3] in currencies and symbol[3:] in currencies else None
        if native_meta and native_meta.get('status')=='complete':
            original=pd.read_parquet(self.archive.path(symbol,'1h','dukascopy'))
            paired=hour[COLUMNS].join(original[COLUMNS],how='inner',lsuffix='_mirror',rsuffix='_native')
            paired=paired.loc[(paired.Volume_native>100)&(paired.Volume_mirror>0)]
            ratio=paired.Volume_mirror/paired.Volume_native
            price_match=(paired.Close_native-paired.Close_mirror).abs()<=1/INSTRUMENTS[symbol][1]+1e-12
            if len(paired)>=100 and price_match.mean()>=.9 and .99<=ratio.median()<=1.01 and (ratio-1).abs().quantile(.9)<=.03:
                missing=original.index.difference(hour.index)
                days=missing[(missing>=hour.index[0])&(missing<end)].normalize().unique()
                for day in days:
                    native_day=original.loc[(original.index>=day)&(original.index<day+pd.Timedelta(days=1)),COLUMNS].copy()
                    native_day['QuoteSource']='dukascopy_h1'
                    hour=pd.concat([hour.loc[(hour.index<day)|(hour.index>=day+pd.Timedelta(days=1))],native_day]).sort_index()
                    hourly_repairs.append(dict(day=str(day),source='dukascopy_h1',original_bars=len(native_day),volume_ratio_median=float(ratio.median())))
        if hour.index.to_series().diff().max()>pd.Timedelta(days=7):raise ValueError('Extended H1 has a gap over seven days; previous dataset retained')
        for tf in ('1h','4h','1d'):
            frames[tf]=hour if tf=='1h' else resample_closed(hour,tf,end)
            quality[tf]=dict(gaps(frames[tf],tf,symbol),source=provider,native_day_checks=repairs,native_h1_day_recoveries=hourly_repairs)
        meta=dict(symbol=symbol,source=provider,status='complete',missing_months=[],native_source=provider,
            requested_start=str(hour.index[0]),requested_end=str(end),volume_kind='BTC_traded' if provider=='bitstamp' else 'forexsb_provider_volume',
            price_side='trade' if provider=='bitstamp' else 'bid',rolling=True,intraday_quality=quality,
            updated_at=dt.datetime.now(dt.timezone.utc).isoformat(),description=INSTRUMENTS[symbol][2])
        if symbol in ('NASDAQ','US30','SPXUSD'):meta['point_value']=1.
        directory=self.root/('intraday_bitstamp' if symbol=='BTCUSD' else 'forexsb')/symbol
        publish_snapshot(directory,hour,None,meta,end,frames=frames)
        if symbol=='BTCUSD':
            for path in (self.root/'bitstamp'/'BTCUSD'/'intraday_chunks').glob('*.parquet'):
                chunk_end=pd.to_datetime(path.stem,format='%Y%m%d',utc=True)+pd.Timedelta(days=10)
                if chunk_end<=end-pd.DateOffset(years=10):
                    path.resolve().relative_to(self.root.resolve());path.unlink()
        if extend_hourly and symbol!='BTCUSD':
            old=self.archive.metadata(symbol,'stratix_package')
            native=self.archive.metadata(symbol,'dukascopy')
            prefer_native=symbol in ('XAUUSD','XAGUSD','NASDAQ','US30','SPXUSD') and native and native.get('status')=='complete' and pd.Timestamp(native['requested_end'])>=end and pd.Timestamp(native['requested_start'])<=end-pd.DateOffset(years=10)
            if prefer_native:
                original=pd.read_parquet(self.archive.path(symbol,'1h','dukascopy'))
                lineage=pd.DataFrame({'source':'dukascopy'},index=original.index)
                package=dict(native,source='stratix_package',native_source='dukascopy',source_counts={'dukascopy':len(original)},
                    coverage_status='native_preferred_audited',window_years=10,volume_contract='native_source_ohlcv',quality=gaps(original,'1h',symbol))
                publish_snapshot(self.root/'stratix_package'/symbol,original,lineage,package,end)
                return dict(status='updated',source=provider,primary_hourly='dukascopy',source_check_warnings=[r for r in repairs if r['status']=='unresolved'],timeframes={tf:dict(start=str(f.index[0]),end=str(f.index[-1]),bars=len(f),potential_missing_bars=quality[tf]['potential_session_missing_bars']) for tf,f in frames.items()})
            if not old or hour.index[0]<pd.Timestamp(old['timeframes']['1h']['start']) or old.get('coverage_status')=='source_original_audited':
                if old:
                    previous=pd.read_parquet(self.archive.path(symbol,'1h','stratix_package'))
                    if compare(previous,hour)['status']=='review':raise ValueError('Extended H1 prices require review')
                lineage=pd.DataFrame({'source':hour.QuoteSource.where(~hour.QuoteSource.str.startswith('dukascopy'),'dukascopy')},index=hour.index)
                package=dict(meta,source='stratix_package',source_counts=lineage.source.value_counts().to_dict(),
                    source_metadata=raw_info['30m'].get('metadata'),raw_sha256=raw_info['30m'].get('sha256'),
                    window_days=int((end-hour.index[0]).days),coverage_status='source_original_audited',
                    quality=quality['1h'],volume_contract='native_source_ohlcv')
                publish_snapshot(self.root/'stratix_package'/symbol,hour,lineage,package,end)
        return dict(status='updated',source=provider,source_check_warnings=[r for r in repairs if r['status']=='unresolved'],timeframes={tf:dict(start=str(f.index[0]),end=str(f.index[-1]),bars=len(f),
            potential_missing_bars=quality[tf]['potential_session_missing_bars']) for tf,f in frames.items()})

    def run(self,symbols=None,end=None,refresh=True,extend_hourly=False):
        symbols=list(symbols or INSTRUMENTS);state=dict(status='running',datasets={},errors=[],total=len(symbols))
        if any(symbol not in INSTRUMENTS for symbol in symbols):raise ValueError('Unsupported instrument')
        with download_lock(self.root),download_lock(self.root/'stratix_package'):
            state['completed']=0;atomic_json(self.root/'intraday-progress.json',state)
            with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
                pending={pool.submit(self.update,symbol,end,refresh,extend_hourly):symbol for symbol in symbols}
                for future in concurrent.futures.as_completed(pending):
                    symbol=pending[future];state['current_symbol']=symbol
                    try:state['datasets'][symbol]=future.result()
                    except Exception as exc:state['errors'].append(dict(symbol=symbol,message=str(exc)[:300]))
                    state['completed']+=1
                    atomic_json(self.root/'intraday-progress.json',state)
            state['status']='partial' if state['errors'] else 'completed'
            from backend.history_report import coverage_report
            coverage_report(self.root)
            atomic_json(self.root/'intraday-progress.json',state)
        return state


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--symbols',nargs='+');parser.add_argument('--cached',action='store_true')
    parser.add_argument('--extend-hourly',action='store_true');args=parser.parse_args()
    result=IntradayHistory().run(args.symbols,refresh=not args.cached,extend_hourly=args.extend_hourly)
    print(json.dumps(result,ensure_ascii=False),flush=True)

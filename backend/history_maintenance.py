"""Daily source updates, bounded rolling retention and auditable volume repair."""
import argparse
import datetime as dt
import json
import os
import threading
import time
from pathlib import Path

import pandas as pd

from backend.historical_data import (ROOT,INSTRUMENTS,HistoricalArchive,atomic_json,
    download_lock,validate,source_for,fetch)
from backend.history_snapshot import publish_snapshot
from backend.volume_data import availability


def utc(value):
    stamp=pd.Timestamp(value)
    return stamp.tz_localize('UTC') if stamp.tzinfo is None else stamp.tz_convert('UTC')


class DailyHistory:
    def __init__(self,root=ROOT):
        self.root=Path(root);self.archive=HistoricalArchive(root,fetcher=lambda url:fetch(url,attempts=1))
        self.state_path=self.root/'maintenance.json'
        self.stop_event=threading.Event();self.thread=None;self.month_cache={}

    def status(self):
        try:return json.loads(self.state_path.read_text(encoding='utf-8'))
        except FileNotFoundError:return {'status':'idle','enabled':True,'next_hour_utc':3}

    def _lineage(self,symbol,frame,meta):
        directory=self.root/'stratix_package'/symbol
        path=directory/meta.get('provenance_file','provenance.parquet')
        path.resolve().relative_to(directory.resolve())
        if path.exists():return pd.read_parquet(path).reindex(frame.index)
        return pd.DataFrame({'source':'unknown'},index=frame.index)

    def annotate(self,symbol):
        """One-time metadata migration; OHLCV observations are unchanged."""
        meta=self.archive.metadata(symbol,'stratix_package')
        if not meta or meta.get('revision'):return meta
        frame=validate(pd.read_parquet(self.archive.path(symbol,'1h','stratix_package')))
        lineage=self._lineage(symbol,frame,meta)
        frame['VolumeAvailable']=availability(frame,meta,lineage).to_numpy()
        return publish_snapshot(self.root/'stratix_package'/symbol,frame,lineage,meta,utc(meta['requested_end']))

    def _month(self,symbol,month,end):
        key=(symbol,str(month),str(end))
        if key not in self.month_cache:
            frame=self.archive._month(symbol,month,end)
            self.month_cache[key]=frame
        return self.month_cache[key]

    def delta(self,symbol,start,end):
        parts=[]
        # Reuse already validated native data instead of downloading the catch-up twice.
        native_source=source_for(symbol)
        meta=self.archive.metadata(symbol,native_source)
        cached=pd.read_parquet(self.archive.path(symbol,'1h',native_source)) if meta and meta.get('status')=='complete' else None
        complete_until=utc(meta['requested_end']) if cached is not None else start
        for month in pd.date_range(start.replace(day=1),end-pd.Timedelta(seconds=1),freq='MS'):
            lower=max(start,month);upper=min(end,month+pd.offsets.MonthBegin(1))
            if cached is not None and complete_until>=upper:
                part=cached.loc[(cached.index>=lower)&(cached.index<upper)]
            else:
                part=self._month(symbol,month,end)
                part=part.loc[(part.index>=lower)&(part.index+pd.Timedelta(hours=1)<=upper)]
            if not part.empty:parts.append(validate(part))
        return validate(pd.concat(parts).sort_index()) if parts else pd.DataFrame(columns=['Open','High','Low','Close','Volume'],index=pd.DatetimeIndex([],tz='UTC'))

    def update(self,symbol,source,end,repair_months=1):
        meta=self.archive.metadata(symbol,source)
        if not meta or meta.get('status')!='complete':return {'status':'not_prepared'}
        directory=self.root/source/symbol
        frame=validate(pd.read_parquet(self.archive.path(symbol,'1h',source)))
        if source=='stratix_package' and meta.get('native_source')=='forexsb':
            if end<=utc(meta['requested_end']):return {'status':'already_current'}
            from backend.verified_history import VerifiedHistory,audit
            from backend.market_package import compare
            latest,feedmeta=VerifiedHistory(self.root).mirror(symbol,end,refresh=True)
            if latest.index[-1]<=frame.index[-1]:return {'status':'no_new_closed_bars','retained':len(frame)}
            start=end-pd.DateOffset(years=int(meta['window_years'])) if meta.get('window_years') else end-pd.Timedelta(days=int(meta['window_days']))
            latest=latest.loc[(latest.index>=start)&(latest.index+pd.Timedelta(hours=1)<=end)].copy()
            quality=audit(latest,start,end,feedmeta)
            from backend.history_integrity import gaps
            quality['timestamp_integrity']=gaps(latest,'1h',symbol)
            if compare(frame,latest)['status']=='review':raise ValueError('Updated mirror prices require review')
            latest['VolumeAvailable']=True
            lineage=pd.DataFrame({'source':'forexsb'},index=latest.index)
            updated=dict(meta,requested_start=str(start),requested_end=str(end),quality=quality,
                         updated_at=dt.datetime.now(dt.timezone.utc).isoformat(),raw_sha256=feedmeta.get('raw_sha256'),
                         source_counts={'forexsb':len(latest)},update_provider='forexsb')
            publish_snapshot(directory,latest,lineage,updated,end)
            return dict(status='updated',bars=len(latest),start=str(latest.index[0]),end=str(latest.index[-1]),source='forexsb')
        native_source=source_for(symbol)
        lineage=self._lineage(symbol,frame,meta) if source=='stratix_package' else pd.DataFrame({'source':native_source},index=frame.index)
        frame['VolumeAvailable']=availability(frame,meta,lineage).to_numpy()
        old_end=utc(meta['requested_end']);old_start=utc(meta['requested_start'])
        days=int(meta.get('window_days',(old_end-old_start).days))
        if days<1:raise ValueError('Invalid retention window')
        if end<old_end:return {'status':'already_current'}
        if end==old_end and meta.get('revision') and (not repair_months or frame.VolumeAvailable.all()):
            return {'status':'already_current'}
        added=self.delta(symbol,old_end,end) if end>old_end else frame.iloc[:0]
        if end>old_end and added.empty:
            return {'status':'no_new_closed_bars','retained':len(frame)}
        if not added.empty:
            added=added.copy();added['VolumeAvailable']=True
            frame=pd.concat([frame,added]);frame=frame.loc[~frame.index.duplicated(keep='last')].sort_index()
            incoming=pd.DataFrame({'source':native_source},index=added.index)
            lineage=pd.concat([lineage,incoming]);lineage=lineage.loc[~lineage.index.duplicated(keep='last')].sort_index()
        # Only evict old days after EVERY requested delta month has downloaded successfully.
        start=end-pd.DateOffset(years=int(meta['window_years'])) if meta.get('window_years') else end-pd.Timedelta(days=days)
        frame=validate(frame.loc[(frame.index>=start)&(frame.index+pd.Timedelta(hours=1)<=end)])
        lineage=lineage.reindex(frame.index)
        repaired=dict(meta.get('volume_repair_checked',{}));repair_errors=[]
        if source=='stratix_package' and repair_months:
            from backend.market_package import compare
            missing=frame.index[~frame.VolumeAvailable].tz_localize(None).to_period('M').unique()
            for period in [p for p in missing if str(p) not in repaired][:repair_months]:
                month=period.start_time.tz_localize('UTC')
                try:
                    native=self._month(symbol,month,end)
                    native=native.loc[(native.index>=start)&(native.index+pd.Timedelta(hours=1)<=min(end,month+pd.offsets.MonthBegin(1)))]
                    if native.empty:raise ValueError('No provider bars for this month')
                    if compare(frame,native)['status']=='review':raise ValueError('Provider price comparison requires review')
                    native=native.copy();native['VolumeAvailable']=True
                    frame=pd.concat([frame,native]);frame=validate(frame.loc[~frame.index.duplicated(keep='last')].sort_index())
                    lineage=pd.concat([lineage,pd.DataFrame({'source':'dukascopy'},index=native.index)])
                    lineage=lineage.loc[~lineage.index.duplicated(keep='last')].sort_index().reindex(frame.index)
                    repaired[str(period)]='checked'
                except Exception as exc:
                    repair_errors.append({'month':str(period),'error':type(exc).__name__})
                    # Do not hammer a rate-limited provider or discard unverified prices.
                    break
        meta=dict(meta,requested_start=str(start),requested_end=str(end),window_days=days,
                  updated_at=dt.datetime.now(dt.timezone.utc).isoformat(),
                  volume_kind=('BTC_traded' if native_source=='bitstamp' else 'provider_quote_volume') if frame.VolumeAvailable.all() else 'mixed_unavailable',
                  source_counts=lineage.source.value_counts().to_dict(),volume_repair_checked=repaired,
                  volume_repair_errors=repair_errors,rolling=True,update_provider=native_source)
        if meta.get('volume_contract')=='native_source_ohlcv':
            from backend.verified_history import audit
            meta['quality']=audit(frame,start,end,meta)
        meta=publish_snapshot(directory,frame,lineage,meta,end)
        self.prune_cache(symbol,start)
        return dict(status='updated',bars=len(frame),start=str(frame.index[0]),end=str(frame.index[-1]),
                    volume_window=meta.get('volume_window'),repair_errors=repair_errors)

    def prune_cache(self,symbol,start):
        directory=self.root/source_for(symbol)/symbol
        for name,freq in [('months','M'),('days','D'),('audit_minutes','D')]:
            for path in (directory/name).glob('*.parquet'):
                try:expired=pd.Period(path.stem,freq=freq).end_time.tz_localize('UTC')<start
                except ValueError:continue
                if expired:
                    path.resolve().relative_to(self.root.resolve())
                    path.unlink()

    def run(self,symbols=None,end=None,repair_months=1,annotate_only=False):
        end=utc(end or dt.datetime.now(dt.timezone.utc)).normalize()
        symbols=list(symbols or INSTRUMENTS)
        if any(s not in INSTRUMENTS for s in symbols):raise ValueError('Unsupported instrument')
        self.month_cache={}
        with download_lock(self.root),download_lock(self.root/'stratix_package'):
            state=dict(status='running',target_end=str(end),started_at=time.time(),completed=0,total=len(symbols),datasets={},errors=[],pending_sources=[],next_hour_utc=3)
            atomic_json(self.state_path,state)
            for symbol in symbols:
                state['current_symbol']=symbol;atomic_json(self.state_path,state)
                try:
                    self.annotate(symbol)
                    if not annotate_only:
                        package_meta=self.archive.metadata(symbol,'stratix_package') or {}
                        for source in ('stratix_package',source_for(symbol)):
                            if source=='stratix_package' and package_meta.get('coverage_status')=='source_original_audited':
                                continue  # Publish the checked M15/M30-derived H1 revision below, not an unpatched mirror first.
                            state['datasets'][symbol+'/'+source]=self.update(symbol,source,end,repair_months)
                        intraday_source='intraday_bitstamp' if symbol=='BTCUSD' else 'forexsb'
                        if self.archive.metadata(symbol,intraday_source):
                            from backend.intraday_history import IntradayHistory
                            state['datasets'][symbol+'/intraday']=IntradayHistory(self.root).update(symbol,end,extend_hourly=True)
                            if state['datasets'][symbol+'/intraday']['status']=='no_new_closed_bars':
                                day=end-pd.Timedelta(days=1)
                                if day.dayofweek!=5 and (day.month,day.day) not in ((12,25),(1,1)):
                                    state['pending_sources'].append(symbol+'/intraday')
                    state['completed']+=1
                except Exception as exc:
                    state['errors'].append(dict(symbol=symbol,error=type(exc).__name__,message=str(exc)[:200]))
                    # A failed request never triggers eviction; resume in the next cycle.
                    if '429' in str(exc):break
                finally:atomic_json(self.state_path,state)
            state.update(status='partial' if state['errors'] or state['pending_sources'] else 'completed',finished_at=time.time(),annotation_only=annotate_only)
            if not annotate_only:
                try:
                    from backend.history_report import coverage_report
                    coverage_report(self.root)
                except Exception as exc:state['report_error']=str(exc)[:200]
            atomic_json(self.state_path,state)
            return state

    def due(self,now=None):
        now=utc(now or dt.datetime.now(dt.timezone.utc))
        if now.hour<3:return False
        previous=self.status()
        if previous.get('target_end')==str(now.normalize()) and previous.get('status')=='completed' and not previous.get('annotation_only'):return False
        return time.time()-previous.get('started_at',0)>=3600

    def start(self):
        if os.getenv('STRATIX_HISTORY_AUTO_UPDATE','1')!='1':return
        self.stop_event.clear()
        self.thread=threading.Thread(target=self.loop,daemon=True,name='stratix-history-daily');self.thread.start()

    def loop(self):
        while not self.stop_event.wait(60):
            try:
                if self.due():self.run()
            except Exception:
                # Lock contention means another process owns maintenance. Retry later.
                self.stop_event.wait(60)

    def stop(self):self.stop_event.set()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--daemon',action='store_true')
    parser.add_argument('--annotate-only',action='store_true');parser.add_argument('--symbols',nargs='+')
    parser.add_argument('--repair-months',type=int,default=1);args=parser.parse_args()
    service=DailyHistory()
    if args.daemon:service.loop()
    else:print(json.dumps(service.run(args.symbols,repair_months=max(0,min(args.repair_months,12)),annotate_only=args.annotate_only),ensure_ascii=False))

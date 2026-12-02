"""Promote a minimum ten-calendar-year native OHLCV archive, never synthetic volume."""
import datetime as dt
import json
from pathlib import Path

import pandas as pd

from backend.historical_data import ROOT,INSTRUMENTS,HistoricalArchive,validate,atomic_json,download_lock,source_for,resample_closed
from backend.history_snapshot import publish_snapshot
from backend.market_package import compare


def audit(frame,start,end,metadata):
    frame=validate(frame)
    if metadata.get('status')!='complete' or metadata.get('missing_months'):
        raise ValueError('Native download has unverified or missing months')
    if frame.index[0]>start+pd.Timedelta(days=4) or frame.index[-1]+pd.Timedelta(hours=1)<end-pd.Timedelta(days=4):
        raise ValueError('Insufficient coverage at the ten-year window boundaries')
    expected=pd.period_range(start.tz_localize(None), (end-pd.Timedelta(seconds=1)).tz_localize(None),freq='M')
    observed=frame.index.tz_localize(None).to_period('M')
    missing=[str(month) for month in expected if month not in observed]
    if missing:raise ValueError('Missing months: '+', '.join(missing))
    groups=frame.Volume.groupby(observed)
    if (groups.sum()<=0).any():raise ValueError('A full month has no usable source volume')
    max_gap=frame.index.to_series().diff().max()
    if max_gap>pd.Timedelta(days=7):raise ValueError('Unexplained gap larger than seven days')
    gaps=frame.index.to_series().diff()
    closures=[dict(after=str(stamp-gap),before=str(stamp),hours=float(gap.total_seconds()/3600))
              for stamp,gap in gaps[gaps>pd.Timedelta(hours=72)].items()]
    return dict(months=len(expected),bars=len(frame),zero_volume_bars=int((frame.Volume==0).sum()),
                max_gap_hours=float(max_gap.total_seconds()/3600),duplicates=0,synthetic_bars=0,
                unavailable_volume_bars=0,volume_definition=metadata.get('volume_kind'),
                source_tail_hours=float((end-frame.index[-1]-pd.Timedelta(hours=1)).total_seconds()/3600),
                gaps_over_72h=closures)


class VerifiedHistory:
    def __init__(self,root=ROOT):
        self.root=Path(root);self.archive=HistoricalArchive(root)
        self.info_cache=None

    def mirror(self,symbol,end,refresh=False):
        from backend.market_package import MarketPackage,parse_forexsb,unpack_http
        import hashlib
        from backend.historical_data import atomic_frame
        path=self.root/'forexsb'/symbol/'30m.parquet';info_path=path.with_suffix('.json')
        if info_path.exists():info=json.loads(info_path.read_text(encoding='utf-8'))
        else:
            package=self.archive.metadata(symbol,'stratix_package') or {}
            metadata=package.get('source_metadata')
            if not metadata and refresh:
                if self.info_cache is None:self.info_cache=json.loads(unpack_http(MarketPackage(self.root).get('https://data.forexsb.com/datafeed/info/premium.json.gz')))
                metadata=self.info_cache.get(INSTRUMENTS[symbol][0])
            if not metadata:raise ValueError('Mirror metadata unavailable; refuse to infer price/volume scale')
            info=dict(metadata=metadata,sha256=package.get('raw_sha256'))
        if refresh:
            metadata=info['metadata']
            url=f"https://data.forexsb.com/datafeed/data/dukascopy/{metadata['symbol']}30.lb.gz"
            content=MarketPackage(self.root).get(url)
            frame=parse_forexsb(content,metadata)
            atomic_frame(path,frame)
            info=dict(info,url=url,sha256=hashlib.sha256(content).hexdigest())
            atomic_json(info_path,info)
        raw=validate(pd.read_parquet(path))
        frame=resample_closed(raw,'1h',end)
        meta=dict(status='complete',missing_months=[],requested_start=str(raw.index[0]),requested_end=str(end),provider_metadata=info.get('metadata'),
                  price_side='bid',volume_kind='forexsb_provider_volume',raw_sha256=info.get('sha256'))
        return frame,meta

    def build(self,symbols=None,end=None,download_missing=False):
        end=pd.Timestamp(end or dt.datetime.now(dt.timezone.utc)).normalize()
        if end.tzinfo is None:end=end.tz_localize('UTC')
        else:end=end.tz_convert('UTC')
        start=end-pd.DateOffset(years=10)
        symbols=list(symbols or INSTRUMENTS)
        if any(symbol not in INSTRUMENTS for symbol in symbols):raise ValueError('Unsupported instrument')
        state=dict(status='running',requested_start=str(start),requested_end=str(end),datasets={},errors=[])
        with download_lock(self.root),download_lock(self.root/'stratix_package'):
            for symbol in symbols:
                try:
                    source=source_for(symbol);meta=self.archive.metadata(symbol,source)
                    if meta and meta.get('status')=='complete' and pd.Timestamp(meta['requested_start'])<=start and pd.Timestamp(meta['requested_end'])>=end:
                        frame=pd.read_parquet(self.archive.path(symbol,'1h',source))
                    else:
                        if source=='bitstamp':raise ValueError('Bitstamp archive incomplete; refusing to replace the exchange')
                        source='forexsb';frame,meta=self.mirror(symbol,end,refresh=download_missing and not (self.root/'forexsb'/symbol/'30m.parquet').exists())
                    frame=frame.loc[(frame.index>=start)&(frame.index+pd.Timedelta(hours=1)<=end)].copy()
                    result=audit(frame,start,end,meta)
                    mirror_path=self.root/'forexsb'/symbol/'30m.parquet'
                    comparison_source='forexsb' if source!='forexsb' else source_for(symbol)
                    comparison_path=mirror_path if source!='forexsb' else self.archive.path(symbol,'1h',comparison_source)
                    if comparison_path.exists() and source!='bitstamp':
                        mirror=validate(pd.read_parquet(comparison_path))
                        if source!='forexsb':mirror=resample_closed(mirror,'1h',end)
                        crosscheck=compare(frame,mirror)
                        if crosscheck['status']=='review':raise ValueError('Independent price comparison requires review')
                        joined=frame[['Volume']].join(mirror[['Volume']],how='inner',lsuffix='_native',rsuffix='_mirror')
                        joined=joined[(joined.Volume_native>0)&(joined.Volume_mirror>0)]
                        ratio=joined.Volume_mirror/joined.Volume_native
                        result['mirror_comparison']=dict(source=comparison_source,prices=crosscheck,volume_ratio_median=float(ratio.median()) if len(ratio) else None,
                            used_for_prices=False,used_for_volume=False)
                    frame['VolumeAvailable']=True
                    lineage=pd.DataFrame({'source':source},index=frame.index)
                    package=dict(symbol=symbol,source='stratix_package',status='complete',missing_months=[],
                        coverage_status='10_years_verified',requested_start=str(start),requested_end=str(end),window_years=10,
                        window_days=int((end-start).days),timezone='UTC',price_side=meta['price_side'],
                        volume_kind=meta['volume_kind'],source_counts={source:len(frame)},native_source=source,
                        volume_contract='native_source_ohlcv',quality=result,rolling=True,
                        updated_at=dt.datetime.now(dt.timezone.utc).isoformat(),
                        raw_sha256=meta.get('raw_sha256'),source_metadata=meta.get('provider_metadata'),
                        references=dict(primary='https://www.dukascopy.com/client/javadoc/com/dukascopy/api/IBar.html' if source=='dukascopy' else 'https://data.forexsb.com/datafeed/info/premium.json.gz' if source=='forexsb' else 'https://www.bitstamp.net/api/',
                                        comparison='https://github.com/yllvar/fx-historical-data'),
                        aggregation='Original provider OHLCV; no forward fills or zero-to-one replacements; UTC closed bars')
                    if 'point_value' in meta:package['point_value']=meta['point_value']
                    publish_snapshot(self.root/'stratix_package'/symbol,frame,lineage,package,end)
                    state['datasets'][symbol]=dict(source=source,**result,start=str(frame.index[0]),end=str(frame.index[-1]))
                except Exception as exc:
                    state['errors'].append(dict(symbol=symbol,error=str(exc)[:300]))
                atomic_json(self.root/'verified-history.json',state)
            state['status']='completed' if not state['errors'] else 'partial'
            atomic_json(self.root/'verified-history.json',state)
        return state


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--download',action='store_true');parser.add_argument('--symbols',nargs='+')
    args=parser.parse_args();service=VerifiedHistory();progress=service.root/'stratix_package'/'progress.json'
    try:
        atomic_json(progress,dict(status='running',phase='native_ohlcv',completed=0,total=len(args.symbols or INSTRUMENTS),errors=[]))
        if args.download:service.archive.download(args.symbols or list(INSTRUMENTS))
        result=service.build(args.symbols,download_missing=args.download)
        atomic_json(progress,dict(status=result['status'],completed=len(result['datasets']),total=len(args.symbols or INSTRUMENTS),errors=result['errors']))
        print(json.dumps(result,ensure_ascii=False),flush=True)
    except Exception as exc:
        atomic_json(progress,dict(status='failed',completed=0,total=len(args.symbols or INSTRUMENTS),errors=[str(exc)[:300]]))
        raise

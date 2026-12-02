"""Auditable multi-source OHLC package. Downloads data, never third-party code.

Existing archives remain untouched. The curated package records each H1 source
and uses a fixed 2006-2025 research window; forward execution uses broker data.
"""
import concurrent.futures
import datetime as dt
import gzip
import hashlib
import io
import json
import re
import struct
import time
import zipfile
from pathlib import Path

import pandas as pd
import requests

from backend.historical_data import COLUMNS, ROOT, atomic_frame, atomic_json, validate, resample_closed, download_lock

PACKAGE_SOURCE = 'stratix_package'
FOREX = ['EURUSD','GBPUSD','USDJPY','AUDUSD','USDCAD','USDCHF','NZDUSD','EURJPY','GBPJPY','EURGBP','AUDJPY']
SYMBOLS = FOREX + ['XAUUSD','XAGUSD','NASDAQ','US30','SPXUSD','BTCUSD']
REFERENCES = {
    'dukascopy': 'https://github.com/Leo4815162342/dukascopy-node',
    'forexsb': 'https://github.com/yllvar/fx-historical-data',
    'histdata': 'https://github.com/philipperemy/FX-1-Minute-Data',
}


def unpack_http(content):
    # requests already decodes Content-Encoding: gzip; .gz is sometimes also an actual archive.
    return gzip.decompress(content) if content[:2] == b'\x1f\x8b' else content


def parse_forexsb(content, metadata):
    raw = unpack_http(content)
    # Premium feed contract has seven little-endian int32 fields, including spread.
    if not raw or len(raw) % 28:
        raise ValueError('ForexSB: invalid 28-byte candle stream')
    rows = list(struct.iter_unpack('<7i', raw))
    frame = pd.DataFrame(rows, columns=['time','Open','High','Low','Close','Volume','spread'])
    frame.index = pd.DatetimeIndex(pd.Timestamp('2000-01-01', tz='UTC') + pd.to_timedelta(frame.pop('time'), unit='m'), name='Date')
    scale = float(metadata['priceScale'])
    if scale <= 0:
        raise ValueError('Invalid price scale')
    frame[['Open','High','Low','Close']] /= scale
    # Preserve supplied volume; do not replace zero values with invented observations.
    frame['Volume'] /= max(float(metadata.get('volumeScale', 1)), 1)
    return validate(frame[COLUMNS])


def parse_histdata(content):
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        names = [n for n in archive.namelist() if n.lower().endswith('.csv')]
        if not names or sum(i.file_size for i in archive.infolist()) > 250_000_000:
            raise ValueError('HistData: invalid/oversized annual archive')
        parts = []
        for name in names:
            frame = pd.read_csv(archive.open(name), sep=';', header=None, names=['Date', *COLUMNS])
            # HistData timestamps are fixed EST (UTC-5), explicitly WITHOUT DST.
            frame.index = pd.DatetimeIndex(pd.to_datetime(frame.pop('Date'), format='%Y%m%d %H%M%S', utc=True) + pd.Timedelta(hours=5), name='Date')
            parts.append(frame[COLUMNS].astype(float))
    frame = pd.concat(parts).sort_index()
    if frame.index.has_duplicates:
        if frame.groupby(level=0).nunique().max().max() > 1:
            raise ValueError('Conflicting duplicate HistData bars')
        frame = frame.loc[~frame.index.duplicated()]
    return validate(frame)


def compare(left, right):
    pair = left[['Close']].join(right[['Close']], how='inner', lsuffix='_a', rsuffix='_b').dropna()
    if len(pair) < 100:
        return {'overlap': len(pair), 'status': 'insufficient_overlap'}
    bps = (pair.Close_a - pair.Close_b).abs() / pair.Close_a * 10000
    return {'overlap': len(pair), 'median_close_difference_bps': float(bps.median()),
            'p99_close_difference_bps': float(bps.quantile(.99)),
            'status': 'review' if bps.median() > 5 else 'consistent'}


class MarketPackage:
    def __init__(self, root=ROOT):
        self.root = Path(root)
        self.directory = self.root / PACKAGE_SOURCE
        self.state_path = self.directory / 'progress.json'
        self.start = pd.Timestamp('2006-01-01', tz='UTC')
        self.end = pd.Timestamp('2026-01-01', tz='UTC')
        self.state = {'status':'idle','completed':0,'total':len(SYMBOLS),'errors':[]}

    def get(self, url, **kwargs):
        response = requests.get(url, timeout=(8, 45), headers={'User-Agent':'Stratix-History/2.0'}, **kwargs)
        response.raise_for_status()
        return response.content

    def histdata_year(self, symbol, year):
        path = self.root / 'histdata' / symbol / 'years' / f'{year}.parquet'
        if path.exists():
            return validate(pd.read_parquet(path))
        url = f'https://www.histdata.com/download-free-forex-historical-data/?/ascii/1-minute-bar-quotes/{symbol.lower()}/{year}'
        session = requests.Session()
        response = session.get(url, timeout=(8, 30))
        response.raise_for_status()
        token = re.search(r'<input[^>]*id=[\"\x27]tk[\"\x27][^>]*value=[\"\x27]([^\"\x27]+)', response.text)
        if not token:
            raise ValueError('HistData annual download is not available for this symbol/year')
        response = session.post('https://www.histdata.com/get.php', data={
            'tk':token.group(1),'date':str(year),'datemonth':str(year),'platform':'ASCII','timeframe':'M1','fxpair':symbol},
            headers={'Referer':url,'Origin':'https://www.histdata.com'}, timeout=(8, 90))
        response.raise_for_status()
        minute = parse_histdata(response.content)
        frame = resample_closed(minute, '1h', self.end)
        atomic_frame(path, frame)
        atomic_json(path.with_suffix('.json'), {'url':url,'sha256':hashlib.sha256(response.content).hexdigest(),
            'original_timezone':'EST fixed UTC-5','normalized_timezone':'UTC','volume_kind':'unavailable',
            'input_rows':len(minute),'hourly_rows':len(frame)})
        return frame

    def forexsb(self, symbol, metadata):
        path = self.root / 'forexsb' / symbol / '30m.parquet'
        if path.exists():
            return resample_closed(validate(pd.read_parquet(path)), '1h', self.end)
        instrument = metadata['symbol']
        content = self.get(f'https://data.forexsb.com/datafeed/data/dukascopy/{instrument}30.lb.gz')
        frame = parse_forexsb(content, metadata)
        atomic_frame(path, frame)
        atomic_json(path.with_suffix('.json'), {'source':'Dukascopy via ForexSB','sha256':hashlib.sha256(content).hexdigest(),
            'record_size':28,'timezone':'UTC','volume_kind':'provider_quote_volume','metadata':metadata})
        return resample_closed(frame, '1h', self.end)

    def publish(self, symbol, sources, errors):
        parts, provenance, comparisons = [], [], {}
        quarantined = {}
        if 'histdata' in sources and 'forexsb' in sources:
            result=compare(sources['histdata'],sources['forexsb'])
            if result['status']=='review':
                quarantined['histdata']=result
                sources={k:v for k,v in sources.items() if k!='histdata'}
        # Provider-native archive wins overlaps, then its ForexSB mirror, then HistData.
        selected = pd.DatetimeIndex([], tz='UTC')
        for source in ('dukascopy','bitstamp','forexsb','histdata'):
            if source not in sources:
                continue
            frame = sources[source]
            frame = validate(frame.loc[(frame.index >= self.start) & (frame.index + pd.Timedelta(hours=1) <= self.end)])
            for previous, other in sources.items():
                if previous != source:
                    comparisons[f'{previous}/{source}'] = compare(other, frame)
            keep = frame.loc[~frame.index.isin(selected)]
            if not keep.empty:
                parts.append(keep)
                provenance.append(pd.DataFrame({'source':source},index=keep.index))
                selected = selected.union(keep.index)
        if not parts:
            raise ValueError(f'No validated data for {symbol}')
        frame = validate(pd.concat(parts).sort_index())
        lineage = pd.concat(provenance).sort_index()
        months = pd.period_range(self.start.tz_localize(None), (self.end-pd.Timedelta(seconds=1)).tz_localize(None), freq='M')
        observed = frame.index.tz_localize(None).to_period('M').unique()
        missing = [str(m) for m in months if m not in observed]
        reviews = [k for k,v in comparisons.items() if v['status']=='review']
        meta = {'symbol':symbol,'source':PACKAGE_SOURCE,'status':'complete' if not reviews else 'review',
            'coverage_status':'20_years' if not missing else 'shorter_history','missing_months':missing,
            'requested_start':str(self.start),'requested_end':str(self.end),'timezone':'UTC','price_side':'bid' if symbol!='BTCUSD' else 'trade',
            'volume_kind':'mixed_unavailable' if (lineage.source=='histdata').any() else 'provider_quote_volume' if symbol!='BTCUSD' else 'BTC_traded',
            'source_counts':lineage.source.value_counts().to_dict(),'comparisons':comparisons,'fetch_errors':errors,
            'quarantined_sources':quarantined,
            'references':REFERENCES,'updated_at':dt.datetime.now(dt.timezone.utc).isoformat(),'timeframes':{},
            'aggregation':'UTC left-closed, no weekend fills, only completed bars; source lineage retained'}
        if symbol in ('NASDAQ','US30','SPXUSD'):
            meta['point_value']=1.0
        directory = self.directory / symbol
        from backend.history_snapshot import publish_snapshot
        return publish_snapshot(directory,frame,lineage,meta,self.end)

    def run(self, symbols=None):
        symbols = symbols or SYMBOLS
        self.state.update(status='running',total=len(symbols))
        with download_lock(self.directory):
            atomic_json(self.state_path,self.state)
            from backend.historical_data import HistoricalArchive
            archive=HistoricalArchive(self.root)
            pending=[s for s in symbols if not (archive.metadata(s,PACKAGE_SOURCE) or {}).get('status')=='complete']
            if not pending:
                self.state.update(status='completed',completed=len(symbols))
                atomic_json(self.state_path,self.state)
                return self.state
            info = json.loads(unpack_http(self.get('https://data.forexsb.com/datafeed/info/premium.json.gz')))
            for symbol in symbols:
                existing=archive.metadata(symbol,PACKAGE_SOURCE)
                if existing and existing.get('status')=='complete':
                    self.state.setdefault('datasets',{})[symbol]={'status':'complete','preserved':True}
                    self.state['completed']+=1
                    continue
                self.state['current_symbol']=symbol
                atomic_json(self.state_path,self.state)
                sources, errors = {}, []
                for source in ('dukascopy','bitstamp'):
                    path=archive.path(symbol,'1h',source)
                    if path.exists():
                        sources[source]=validate(pd.read_parquet(path))
                alias={'NASDAQ':'USATECHIDXUSD','US30':'USA30IDXUSD','SPXUSD':'USA500IDXUSD'}.get(symbol,symbol)
                if alias in info and symbol!='BTCUSD':
                    try:
                        sources['forexsb']=self.forexsb(symbol,info[alias])
                    except Exception as exc:
                        errors.append(f'forexsb: {type(exc).__name__}: {exc}')
                # Oldest period missing from the mirror, plus one overlap year for independent validation.
                if symbol in FOREX or symbol in ('XAUUSD','XAGUSD'):
                    earliest=min((f.index[0] for f in sources.values()),default=self.end)
                    years=list(range(self.start.year,min(earliest.year+1,self.end.year)))
                    if 2020 not in years:
                        years.append(2020)
                    annual=[]
                    # Bound concurrency; each annual response is parsed and reduced to H1 immediately.
                    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                        jobs={pool.submit(self.histdata_year,symbol,y):y for y in years}
                        for job in concurrent.futures.as_completed(jobs):
                            try:
                                annual.append(job.result())
                            except Exception as exc:
                                errors.append(f'histdata {jobs[job]}: {type(exc).__name__}: {exc}')
                    if annual:
                        sources['histdata']=pd.concat(annual).sort_index()
                try:
                    meta=self.publish(symbol,sources,errors)
                    self.state.setdefault('datasets',{})[symbol]={'status':meta['status'],'coverage':meta['coverage_status'],
                        'start':meta['timeframes']['1h']['start'],'end':meta['timeframes']['1h']['end'],'bars':meta['timeframes']['1h']['bars']}
                except Exception as exc:
                    errors.append(str(exc))
                self.state['errors'].extend({'symbol':symbol,'error':e} for e in errors)
                self.state['completed']+=1
                atomic_json(self.state_path,self.state)
                print(symbol, self.state.get('datasets',{}).get(symbol,{}), flush=True)
            self.state['status']='completed' if len(self.state.get('datasets',{}))==len(symbols) else 'partial'
            atomic_json(self.state_path,self.state)
        return self.state


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--symbols',nargs='*');args=parser.parse_args()
    MarketPackage().run(args.symbols)

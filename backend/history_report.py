"""Build a reproducible coverage report without treating calendar guesses as proof."""
import datetime as dt

import pandas as pd

from backend.historical_data import ROOT,INSTRUMENTS,HistoricalArchive,atomic_json,source_for
from backend.history_integrity import gaps


def coverage_report(root=ROOT,output=None):
    archive=HistoricalArchive(root)
    report=dict(generated_at=dt.datetime.now(dt.timezone.utc).isoformat(),absolute_gap_free_certified=False,
        method='Original source OHLCV, no interpolation. Potential gaps use a documented session model; historical holiday schedules are not fully certified.',
        instruments={},errors=[])
    for symbol in INSTRUMENTS:
        try:
            intraday_source='intraday_bitstamp' if symbol=='BTCUSD' else 'forexsb'
            intraday=archive.metadata(symbol,intraday_source)
            package=archive.metadata(symbol,'stratix_package')
            item=dict(timeframes={})
            for tf in ('15m','30m','1h','4h','1d'):
                source=intraday_source if tf in ('15m','30m') else 'stratix_package'
                meta=intraday if tf in ('15m','30m') else package
                if not meta or tf not in meta.get('timeframes',{}):continue
                f=pd.read_parquet(archive.path(symbol,tf,source))
                quality=gaps(f,tf,symbol)
                checks=(intraday or {}).get('intraday_quality',{}).get(tf,{}).get('native_day_checks',[])
                verified=[r for r in checks if r['status']=='native_day_verified']
                reference=archive.metadata(symbol,source_for(symbol)) if tf=='1h' else None
                confirmed_missing=[]
                if reference and reference.get('status')=='complete':
                    native=pd.read_parquet(archive.path(symbol,'1h',source_for(symbol)))
                    native=native.loc[(native.index>=f.index[0])&(native.index<=f.index[-1])]
                    confirmed_missing=[str(v) for v in native.index.difference(f.index)]
                item['timeframes'][tf]=dict(start=str(f.index[0]),end=str(f.index[-1]),bars=len(f),
                    source=source,underlying_provider=meta.get('native_source',meta.get('source')),
                    bytes=meta['timeframes'][tf]['bytes'],zero_volume_bars=int((f.Volume==0).sum()),
                    missing_months=[str(v) for v in pd.period_range(f.index[0].tz_localize(None),f.index[-1].tz_localize(None),freq='M').difference(f.index.tz_localize(None).to_period('M').unique())],
                    potential_session_missing_bars=quality['potential_session_missing_bars'],
                    potential_missing_intervals=quality['potential_missing_intervals'],
                    confirmed_missing_against_native_h1=confirmed_missing,
                    native_day_checks=len(verified),recovered_original_bars=sum(r.get('added_original_bars',{}).get(tf,0) for r in verified if f.index[0].normalize()<=pd.Timestamp(r['day'])<=f.index[-1].normalize()),
                    unresolved_native_checks=[dict(day=r['day'],message=r.get('message')) for r in checks if r['status']!='native_day_verified'],
                    synthetic_bars=0,calendar_is_authoritative=quality['calendar_is_authoritative'])
            item['latest_native_source_metadata']={key:(archive.metadata(symbol,source_for(symbol)) or {}).get(key) for key in ('status','requested_end','updated_at')}
            report['instruments'][symbol]=item
        except Exception as exc:report['errors'].append(dict(symbol=symbol,message=str(exc)[:200]))
    atomic_json(output or archive.root/'coverage-audit.json',report)
    return report


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--output');args=parser.parse_args()
    result=coverage_report(output=args.output)
    print(f"Audited {len(result['instruments'])} instruments; {len(result['errors'])} errors; no absolute gap-free claim")

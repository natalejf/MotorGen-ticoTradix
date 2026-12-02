"""Conservative timestamp audit: absence is reported, never filled or called verified."""
import pandas as pd


def gaps(frame,timeframe,symbol):
    step=pd.Timedelta(timeframe)
    expected=pd.date_range(frame.index[0],frame.index[-1],freq=step)
    absent=expected.difference(frame.index)
    if symbol=='BTCUSD':
        candidate=absent
        policy='24/7; every missing interval requires review'
    else:
        ny=absent.tz_convert('America/New_York')
        # Broad FX session only. CFD maintenance/holidays are not assumed to be missing data.
        session=((ny.dayofweek<4)|((ny.dayofweek==4)&(ny.hour<17))|((ny.dayofweek==6)&(ny.hour>=17)))
        holiday=((ny.month==12)&(ny.day==25))|((ny.month==1)&(ny.day==1))
        if symbol in ('XAUUSD','XAGUSD'):session &= ny.hour!=17
        if symbol in ('NASDAQ','US30','SPXUSD'):
            # Current official CFD break 16:15-18:00 NY, with DST handled by zoneinfo.
            minutes=ny.hour*60+ny.minute
            session &= ~((minutes>=16*60+15)&(minutes<18*60))
        candidate=absent[session&~holiday]
        policy='NY Sunday 17:00 to Friday 17:00; Jan 1/Dec 25 excluded; CFD breaks and other closures still need review'
    intervals=[]
    if len(candidate):
        begin=previous=candidate[0];count=1
        for stamp in candidate[1:]:
            if stamp-previous!=step:
                intervals.append(dict(start=str(begin),end=str(previous),bars=count))
                begin=stamp;count=0
            previous=stamp;count+=1
        intervals.append(dict(start=str(begin),end=str(previous),bars=count))
    return dict(status='requires_review' if len(candidate) else 'no_gaps_under_calendar_model',
        calendar_policy=policy,calendar_is_authoritative=symbol=='BTCUSD',
        absent_grid_bars=len(absent),potential_session_missing_bars=len(candidate),
        potential_missing_intervals=intervals,synthetic_bars=0,
        warning='No se certifica ausencia absoluta de faltantes; los huecos no se rellenan.')

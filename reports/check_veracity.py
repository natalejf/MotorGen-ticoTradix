"""Independent evidence checks for the actual finite research run.

No broker connection. Reference implementation does not call the strategy
condition evaluator, indicator engine or numerical simulator.
"""
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd
from backend.data_manager import data_manager

ROOT=Path(__file__).resolve().parent/'veracity_2026-12-03'


def reference_signals(df,s):
    close=df.Close
    tr=pd.concat([df.High-df.Low,(df.High-close.shift()).abs(),(df.Low-close.shift()).abs()],axis=1).max(axis=1)
    def series(name,params):
        period=params.get('period',14)
        if name=='PRICE':return close
        if name=='EMA':return close.ewm(span=params.get('period',50),adjust=False).mean()
        if name=='ATR':return tr.ewm(alpha=1/period,adjust=False,min_periods=period).mean()
        raise ValueError('Reference does not support '+name)
    def condition(c):
        a=series(c['indicator'],c['params'])
        b=series(c['target_indicator'],c['target_params']) if c['target_type']=='indicator' else pd.Series(c['target_value'],index=df.index)
        op=c['operator']
        if op=='GREATER_THAN':return a>b
        if op=='LESS_THAN':return a<b
        if op=='PRICE_ABOVE':return close>a
        if op=='PRICE_BELOW':return close<a
        up=(a.shift()<=b.shift())&(a>b)
        down=(a.shift()>=b.shift())&(a<b)
        if op=='CROSS_ABOVE':return up
        if op=='CROSS_BELOW':return down
        if op=='CROSS_BOTH':return up|down
        raise ValueError(op)
    def side(conditions):
        out=pd.Series(bool(conditions),index=df.index)
        for c in conditions:out &= condition(c)
        return out
    buy,sell=side(s['buy_conditions']),side(s['sell_conditions'])
    if s['direction']=='LONG_ONLY':sell[:]=False
    if s['direction']=='SHORT_ONLY':buy[:]=False
    sessions={'ALL':(0,24),'LONDON':(7,16),'NEW_YORK':(12,21),'TOKYO':(0,9),'OVERLAP_LDN_NY':(12,16),'OVERLAP_TOKYO_LDN':(7,9)}
    lo,hi=sessions[s['session_filter']]
    mask=(df.index.hour>=lo)&(df.index.hour<hi)
    if s['no_new_trades_friday']:mask &= df.index.weekday!=4
    if s['no_monday_open']:mask &= ~((df.index.weekday==0)&(df.index.hour<1))
    if s['avoid_rollover']:mask &= ~((df.index.hour==20)&(df.index.minute>=55)|(df.index.hour==21)&(df.index.minute<10))
    return (buy&mask).to_numpy(),(sell&mask).to_numpy(),tr.ewm(alpha=1/14,adjust=False,min_periods=14).mean().to_numpy()


def reference_legacy(df,s,costs,settings,corrected=False):
    """Separately reproduce the baseline OHLC contract for this audited algo.

    Matching this checks implementation/arithmetic, not market-path fidelity.
    """
    assert s['entry_order_type']=='MARKET' and not s['avg_enabled']
    assert s['sizing_mode']=='FIXED_LOT' and s['exit_mode'] in ('ATR_CLASSIC','PIPS_FIXED')
    for k,v in s.items():
        if k.startswith(('max_daily_loss','max_weekly_loss','max_monthly_loss','max_account_loss','max_daily_gain','max_weekly_gain','max_monthly_gain','max_account_gain','max_consecutive')):assert not v
    buys,sells,atr=reference_signals(df,s)
    capital=settings['initial_deposit'];balance=capital;position=None;curve=[];trades=[];day=None;count=0
    o,h,l,c=[df[k].to_numpy() for k in ('Open','High','Low','Close')]
    times=df.index
    missed_entry_bar_stops=[];ambiguous=[];gaps=[]
    for i in range(len(df)):
        if i==0:curve.append((times[i],capital,capital));continue
        if day!=times[i].date():day=times[i].date();count=0
        a=max(float(atr[i-1]) if np.isfinite(atr[i-1]) else 0,costs['pip_size']*5)
        if corrected and position is None and count<s['max_daily_trades'] and (buys[i-1] or sells[i-1]):
            sign=1 if buys[i-1] else -1;entry=o[i]+sign*costs['spread_price']/2
            sl=s['sl_pips']*costs['pip_size'] if s['exit_mode']=='PIPS_FIXED' else s['sl_atr']*a
            tp=s['tp_pips']*costs['pip_size'] if s['exit_mode']=='PIPS_FIXED' else s['tp_atr']*a
            if s['fixed_rr']>0:tp=sl*s['fixed_rr']
            tp=max(tp,sl*s['reward_risk_ratio'])
            position=dict(sign=sign,entry=entry,sl=entry-sign*sl,tp=entry+sign*tp,mfe=entry,be=False,i=i);count+=1
            if (l[i]<=position['sl'] if sign==1 else h[i]>=position['sl']):missed_entry_bar_stops.append(str(times[i]))
        if position:
            p=position;sign=p['sign'];exit_price=None;reason=None
            preexisting_sl=p['sl']
            if s['close_before_weekend'] and times[i].weekday()==4 and times[i].hour>=20:
                exit_price=c[i];reason='Weekend Close'
            elif s['close_before_ny_close'] and times[i].hour>=20:
                exit_price=c[i];reason='NY Close'
            else:
                # Revised OHLC contract updates stops from completed bars at
                # this open, not from the current bar's unknowable high/low.
                ext_high=max(o[i],h[i-1]) if corrected and p['i']<i else o[i] if corrected else h[i]
                ext_low=min(o[i],l[i-1]) if corrected and p['i']<i else o[i] if corrected else l[i]
                if s['modifier_trailing']:
                    p['mfe']=max(p['mfe'],ext_high) if sign==1 else min(p['mfe'],ext_low)
                    candidate=p['mfe']-sign*s['trail_atr']*a
                    p['sl']=max(p['sl'],candidate) if sign==1 else min(p['sl'],candidate)
                if s['modifier_breakeven'] and not p['be'] and ((ext_high-p['entry']) if sign==1 else (p['entry']-ext_low))>=s['be_atr']*a:
                    p['sl']=p['entry']+sign*costs['spread_price']/2;p['be']=True
                stop=l[i]<=p['sl'] if sign==1 else h[i]>=p['sl']
                take=h[i]>=p['tp'] if sign==1 else l[i]<=p['tp']
                if stop and take:ambiguous.append(str(times[i]))
                if stop:
                    exit_price=((min(o[i],p['sl']) if sign==1 else max(o[i],p['sl'])) if corrected else p['sl'])-sign*costs['slippage_price'];reason='Stop Loss'
                    if (o[i]-preexisting_sl)*sign<0:gaps.append(str(times[i]))
                elif take:exit_price=p['tp'];reason='Take Profit'
            if exit_price is not None:
                pnl=(exit_price-p['entry'])*sign*costs['point_value']*s['fixed_lot']-settings['commission_per_lot']*s['fixed_lot']
                balance+=pnl
                trades.append(dict(entry_time=str(times[p['i']]),exit_time=str(times[i]),direction='BUY' if sign==1 else 'SELL',entry_price=p['entry'],exit_price=exit_price,pnl_usd=round(pnl,2),exit_reason=reason,balance_after=round(balance,2)))
                position=None
        if not corrected and position is None and count<s['max_daily_trades'] and (buys[i-1] or sells[i-1]):
            sign=1 if buys[i-1] else -1;entry=o[i]+sign*costs['spread_price']/2
            sl=s['sl_pips']*costs['pip_size'] if s['exit_mode']=='PIPS_FIXED' else s['sl_atr']*a
            tp=s['tp_pips']*costs['pip_size'] if s['exit_mode']=='PIPS_FIXED' else s['tp_atr']*a
            if s['fixed_rr']>0:tp=sl*s['fixed_rr']
            tp=max(tp,sl*s['reward_risk_ratio'])
            position=dict(sign=sign,entry=entry,sl=entry-sign*sl,tp=entry+sign*tp,mfe=entry,be=False,i=i);count+=1
            if (l[i]<=position['sl'] if sign==1 else h[i]>=position['sl']):missed_entry_bar_stops.append(str(times[i]))
        floating=(c[i]-position['entry'])*position['sign']*costs['point_value']*s['fixed_lot'] if position else 0
        curve.append((times[i],balance+floating,balance))
    curve=pd.DataFrame(curve,columns=['time','equity','balance']).set_index('time')
    return trades,curve,dict(entry_bars_touching_initial_sl=len(missed_entry_bar_stops),entry_bar_stop_examples=missed_entry_bar_stops[:8],ambiguous_sl_tp_bars=len(ambiguous),stop_gap_fills=len(gaps),stop_gap_examples=gaps[:8])


def daily_metrics(curve,capital):
    daily=curve.equity.resample('1D').last().dropna()
    returns=daily/ daily.shift(1,fill_value=capital)-1
    deviation=returns.std(ddof=1)
    sharpe=float(returns.mean()/deviation*np.sqrt(252)) if deviation>0 else 0
    peak=curve.equity.cummax().clip(lower=capital)
    downside=np.sqrt(np.mean(np.minimum(returns.to_numpy(),0)**2))
    return dict(sharpe_daily=sharpe,sortino_daily=float(returns.mean()/downside*np.sqrt(252)) if downside>0 else None,
                max_drawdown_pct=float(((peak-curve.equity)/peak*100).max()),max_drawdown_usd=float((peak-curve.equity).max()),daily_observations=len(daily))


def main(corrected=False):
    candidate=json.loads((ROOT/'candidates.json').read_text(encoding='utf-8'))[0]
    s=candidate['strategy'];audit=candidate['audit']
    df=data_manager.load_data(s['symbol'],s['timeframe'],s['research_start_date'],s['research_end_date'],s['data_source'])
    df.to_parquet(ROOT/'audited_ohlcv.parquet')
    source_file=Path(data_manager.get_file_path(s['symbol'],s['timeframe'],s['data_source']))
    source_hash=hashlib.sha256(source_file.read_bytes()).hexdigest()
    expected_hash=audit['data']['source_files'][s['timeframe']]['sha256']
    ref,curve,limitations=reference_legacy(df,s,audit['effective_costs'],audit['backtest_settings'])
    if corrected:
        from backend.backtester import backtester
        from backend.strategy import Strategy
        replayed=Strategy.from_dict(s)
        result=backtester.run_backtest(replayed,df,**audit['backtest_settings'])
        candidate=dict(strategy=replayed.to_dict(),metrics=result.metrics,trades=result.trades,
            trades_complete=True,equity_curve=result.equity_curve,audit=result.audit,
            rules_desc=replayed.to_human_description(),passed_filters=False,retest_of=s['id'],
            sparkline=[e['equity'] for e in result.equity_curve[::max(1,len(result.equity_curve)//25)]])
        (ROOT/'corrected_candidate.json').write_text(json.dumps(candidate,indent=2,ensure_ascii=False),encoding='utf-8')
        ref,curve,limitations=reference_legacy(df,s,audit['effective_costs'],audit['backtest_settings'],corrected=True)
    original=candidate['trades'];price_tolerance=1e-5
    differences=[]
    for i,(a,b) in enumerate(zip(original,ref)):
        for field in ('entry_time','exit_time','direction','exit_reason','pnl_usd','balance_after'):
            if a[field]!=b[field]:differences.append(dict(trade=i+1,field=field,actual=a[field],reference=b[field]))
        for field in ('entry_price','exit_price'):
            if abs(a[field]-b[field])>price_tolerance:differences.append(dict(trade=i+1,field=field,actual=a[field],reference=b[field]))
    samples=pd.DataFrame(candidate['equity_curve']);samples['time']=pd.to_datetime(samples.time,utc=True);samples=samples.set_index('time')
    aligned=curve.reindex(samples.index)
    curve_error=float((aligned.equity.round(2)-samples.equity).abs().max())
    balance_error=float((aligned.balance.round(2)-samples.balance).abs().max())
    curve.to_csv(ROOT/('corrected_full_curve.csv' if corrected else 'independent_full_curve.csv'))
    pd.DataFrame(original).to_csv(ROOT/('corrected_trades.csv' if corrected else 'original_trades.csv'),index=False)
    buys,sells,_=reference_signals(df,s)
    from backend.backtester import backtester
    from backend.strategy import Strategy
    actual_buy,actual_sell=backtester.generate_signal_arrays(df,Strategy.from_dict(s))
    report=dict(strategy_id=s['id'],strategy_name=s['name'],bars=len(df),first=str(df.index[0]),last=str(df.index[-1]),
        data_source=s['data_source'],data_revision=audit['data']['revision'],data_sha256=hashlib.sha256(pd.util.hash_pandas_object(df,index=True).values.tobytes()).hexdigest(),
        source_file=str(source_file),source_file_sha256=source_hash,metadata_sha256_verified=source_hash==expected_hash,
        duplicate_times=int(df.index.duplicated().sum()),invalid_ohlc=int(((df.High<df[['Open','Close','Low']].max(axis=1))|(df.Low>df[['Open','Close','High']].min(axis=1))).sum()),
        nan_prices=int(df[['Open','High','Low','Close']].isna().sum().sum()),
        tested=json.loads((ROOT/'progress.json').read_text(encoding='utf-8')).get('tested_count'),
        trades_original=len(original),trades_reference=len(ref),trade_differences=len(differences),difference_examples=differences[:10],
        independent_buy_signal_mismatches=int(np.sum(buys!=actual_buy)),independent_sell_signal_mismatches=int(np.sum(sells!=actual_sell)),
        equity_sample_max_error_usd=curve_error,balance_sample_max_error_usd=balance_error,
        closed_rounded_pnl_sum=round(sum(t['pnl_usd'] for t in original),2),displayed_metrics=candidate['metrics'],
        independent_daily_metrics=daily_metrics(curve,audit['backtest_settings']['initial_deposit']),limitations=limitations,
        mt5_strategy_tester_executed=False,broker_execution_verified=False)
    (ROOT/('corrected_audit.json' if corrected else 'independent_audit.json')).write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
    print(json.dumps(report,indent=2,ensure_ascii=True),flush=True)
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,ax=plt.subplots(figsize=(12,5));ax.plot(curve.index,curve.equity,label='Reconstrucción independiente por vela',linewidth=.7);ax.scatter(samples.index,samples.equity,label='Puntos de equity mostrados por Stratix',s=10,color='#b4883e');ax.set(title=s['name']+' · EURUSD H1 · auditoría',ylabel='USD');ax.legend();ax.grid(alpha=.2);fig.tight_layout();fig.savefig(ROOT/('corrected_equity_audit.png' if corrected else 'equity_audit.png'),dpi=160);plt.close(fig)


if __name__=='__main__':
    import sys
    main(corrected='--corrected' in sys.argv)

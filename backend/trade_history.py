"""Original trade evidence: a legacy sample is never a complete ledger."""
import csv
import io

FIELDS=('trade_num','symbol','direction','signal_bar_time','entry_time','entry_price','exit_time','exit_price',
        'size_lots','pnl_usd','pips','bars_held','exit_reason','balance_after','entry_order_type','entry_signal_verified','time_precision')


def summary(candidate):
    return {k:v for k,v in candidate.items() if k not in ('trades','trade_replay')}


def ledger(candidate):
    original=candidate.get('trades')
    trades=original if isinstance(original,list) else candidate.get('trades_sample',[])
    if not isinstance(trades,list):trades=[]
    try:expected=int(candidate.get('metrics',{}).get('total_trades'))
    except (ValueError,TypeError):expected=None
    complete=isinstance(original,list) and expected is not None and len(trades)==expected and candidate.get('trades_complete',True)
    return dict(trades=trades,strategy=candidate.get('strategy',{}),total=len(trades),expected=expected,complete=bool(complete),audit=candidate.get('audit',{}),
                origin='original' if complete else 'legacy_sample',
                warning=None if complete else 'El archivo antiguo conserva una muestra; no es el historial original completo.')


def page(candidate,offset=0,limit=100):
    value=ledger(candidate);value['trades']=value['trades'][offset:offset+limit]
    return dict(value,offset=offset,limit=limit)


def csv_text(candidate):
    value=ledger(candidate)
    if not value['complete']:raise ValueError('No se exporta una muestra como si fuera un historial completo.')
    output=io.StringIO(newline='');writer=csv.DictWriter(output,fieldnames=FIELDS,extrasaction='ignore')
    writer.writeheader();writer.writerows(value['trades']);return '\ufeff'+output.getvalue()

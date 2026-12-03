"""Read broker PnL; balance changes are never presented as trading profit."""
from datetime import datetime, timezone
import math


def collect_account_metrics(broker, info, positions):
    def number(value):
        return float(value) if isinstance(value,(int,float)) and math.isfinite(value) else None
    result={'floating_pnl':number(getattr(info,'profit',None))}
    if not positions:result['floating_pnl']=0.0
    if hasattr(broker,'account_metrics'):
        try:
            metrics=broker.account_metrics()
            if isinstance(metrics,dict):result.update({k:v for k,v in metrics.items() if k in ('floating_pnl','realized_pnl','history_from','closed_trades','win_rate','profit_factor') and v is not None})
        except Exception:pass
        return result
    try:
        deals=broker.history_deals_get(datetime(1970,1,1,tzinfo=timezone.utc),datetime.now(timezone.utc))
        if deals is None:return result
        trades=[d for d in deals if getattr(d,'type',None) in (0,1)]
        net=sum(float(getattr(d,k,0) or 0) for d in trades for k in ('profit','commission','swap','fee'))
        if not math.isfinite(net):return result
        result['realized_pnl']=net
        if trades:result['history_from']=min(d.time for d in trades)
        by_position={};exited=set()
        for d in trades:
            pid=getattr(d,'position_id',None)
            if getattr(d,'entry',None) in (1,2,3):exited.add(pid)
            if pid:by_position[pid]=by_position.get(pid,0)+sum(float(getattr(d,k,0) or 0) for k in ('profit','commission','swap','fee'))
        opened={getattr(p,'identifier',p.ticket) for p in positions}
        closed=[v for key,v in by_position.items() if key not in opened and key in exited]
        wins=sum(v>0 for v in closed);loss=sum(-v for v in closed if v<0)
        result.update(closed_trades=len(closed),win_rate=100*wins/len(closed) if closed else None,
                      profit_factor=sum(v for v in closed if v>0)/loss if loss else None)
    except Exception:pass
    return result

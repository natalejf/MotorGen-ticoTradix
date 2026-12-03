from types import SimpleNamespace as NS
import pytest
from backend.account_metrics import collect_account_metrics


def test_metrics_exclude_deposits_and_include_trading_costs():
    def deal(pid,profit=0,commission=0,swap=0,fee=0,type=0):
        return NS(position_id=pid,profit=profit,commission=commission,swap=swap,fee=fee,type=type,time=1,entry=1 if profit else 0)
    broker=NS(history_deals_get=lambda *args:[deal(0,1000,type=2),deal(1,commission=-2),deal(1,100,fee=-1,type=1),deal(2,commission=-2),deal(2,-50,swap=-2,type=1)])
    result=collect_account_metrics(broker,NS(profit=-12),[])
    assert result['realized_pnl']==43
    assert result['closed_trades']==2 and result['win_rate']==50
    assert result['profit_factor']==pytest.approx(97/54)


def test_unavailable_history_does_not_invent_closed_profit_or_fail_execution():
    def unavailable(*args):raise RuntimeError('broker unavailable')
    result=collect_account_metrics(NS(history_deals_get=unavailable),NS(profit=5),[NS(ticket=1)])
    assert result['floating_pnl']==5 and 'realized_pnl' not in result


def test_partial_position_is_not_counted_as_a_completed_trade():
    broker=NS(history_deals_get=lambda *args:[NS(type=1,time=1,position_id=7,profit=10,entry=1)])
    result=collect_account_metrics(broker,NS(profit=2),[NS(ticket=7,identifier=7)])
    assert result['closed_trades']==0 and result['win_rate'] is None

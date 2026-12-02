import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.perps.algorithms import AssignmentRequest
from backend.perps.models import PlanConfig
from backend.perps.safe_service import SafeCopierService
from backend.portfolio import StrategyRecord
from backend.strategy import Strategy, Condition


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def setup(tmp_path,monkeypatch):
    service=SafeCopierService(tmp_path/'state.json')
    strategy=Strategy(strategy_id='saved',symbol='NASDAQ',exit_mode='ATR_CLASSIC',
        max_weekly_loss_pct=0,max_monthly_loss_pct=0,
        buy_conditions=[Condition('RSI',{},'LESS_THAN',target_value=40)])
    monkeypatch.setattr(StrategyRecord,'load',lambda sid:SimpleNamespace(data={'strategy':strategy.to_dict()}))
    service.connection_store.records['conn']={'id':'conn','provider':'mfp','name':'test','account_id':'a'}
    cfg=PlanConfig(mode='live',mfp_api_key='fp_live_FAKE_TEST',mfp_account_id='a',enforce_weekend_rule=False)
    monkeypatch.setattr(service.connection_store,'config',lambda *a:cfg.model_copy())
    connector=SimpleNamespace(check_health=AsyncMock(return_value={'ready_live':True,'equity':1000,'policy':{}}),
        get_open_prop_position=AsyncMock(return_value=None),resolve_market=AsyncMock(return_value={'market_id':'composite|XYZ100'}),
        get_live_quote_price=AsyncMock(return_value=100),
        open_prop_order=AsyncMock(return_value={'position_id':'own-position','ref':'own-order','entry':100,'sl':97,'tp':106}),
        get_position=AsyncMock(return_value={'id':'own-position','status':'open','side':'long'}),
        close_position=AsyncMock(return_value=True))
    monkeypatch.setattr(service.algorithms,'resources',lambda record:(cfg,None,connector))
    analysis={'last_closed_bar':'2026-12-01T00:00:00+00:00','buy':True,'sell':False,'atr':2}
    monkeypatch.setattr(service.algorithms,'analyze',AsyncMock(return_value=analysis))
    return service,strategy,cfg,connector,analysis


def test_observation_allows_signal_preview_but_live_rejects_unported_rules(setup):
    service,strategy,*_=setup
    strategy.exit_mode='STRUCTURE_SWING'
    req=AssignmentRequest(strategy_id='saved',connection_id='conn',symbol='NAS100')
    record=service.algorithms.create(req)
    assert not record['enabled'] and record['mode']=='observe'
    with pytest.raises(ValueError,match='salidas'):
        service.algorithms.create(req.model_copy(update={'mode':'live'}))


def test_live_needs_explicit_account_and_never_sends_on_arm_failure(setup):
    service,_,cfg,connector,_=setup
    record=service.algorithms.create(AssignmentRequest(strategy_id='saved',connection_id='conn',symbol='NAS100',mode='live'))
    cfg.mfp_account_id=''
    with pytest.raises(ValueError,match='Selecciona una cuenta'):
        run(service.algorithms.toggle(record['id'],True))
    connector.open_prop_order.assert_not_awaited()


def test_live_preserves_rr_caps_risk_and_deduplicates_bar(setup):
    service,_,_,connector,analysis=setup
    record=service.algorithms.create(AssignmentRequest(strategy_id='saved',connection_id='conn',symbol='NAS100',mode='live',risk_usd=5))
    async def scenario():
        await service.algorithms.toggle(record['id'],True)
        await service.algorithms.cycle(record)
        connector.open_prop_order.assert_not_awaited()
        analysis['last_closed_bar']='2026-12-01T04:00:00+00:00'
        await service.algorithms.cycle(record)
        args=connector.open_prop_order.call_args
        assert args.args[2]==pytest.approx(5/3*100)
        assert args.args[3]==3 and args.kwargs['take_profit_distance']==6
        assert args.kwargs['client_order_id'].startswith('stxa-')
        assert record['position']['position_id']=='own-position'
        await service.algorithms.cycle(record)
        assert connector.open_prop_order.await_count==1
    run(scenario())


def test_timeout_persists_journal_and_cannot_rearm(setup):
    service,_,_,connector,analysis=setup
    record=service.algorithms.create(AssignmentRequest(strategy_id='saved',connection_id='conn',symbol='NAS100',mode='live'))
    connector.open_prop_order.side_effect=TimeoutError('unknown fill')
    async def scenario():
        await service.algorithms.toggle(record['id'],True)
        analysis['last_closed_bar']='2026-12-01T04:00:00+00:00'
        await service.algorithms.tick()
        assert not record['enabled'] and record['journal']['client_order_id']
        with pytest.raises(ValueError,match='reconciliar'):
            await service.algorithms.toggle(record['id'],True)
        await service.algorithms.tick()
        assert connector.open_prop_order.await_count==1
    run(scenario())


def test_observation_never_calls_order_endpoint(setup):
    service,_,_,connector,_=setup
    record=service.algorithms.create(AssignmentRequest(strategy_id='saved',connection_id='conn',symbol='NAS100'))
    async def scenario():
        await service.algorithms.toggle(record['id'],True)
        await service.algorithms.cycle(record)
    run(scenario())
    connector.open_prop_order.assert_not_awaited()


def test_opposite_exit_closes_only_registered_position(setup):
    service,_,_,connector,analysis=setup
    record=service.algorithms.create(AssignmentRequest(strategy_id='saved',connection_id='conn',symbol='NAS100',mode='live'))
    async def scenario():
        await service.algorithms.toggle(record['id'],True)
        analysis['last_closed_bar']='2026-12-01T04:00:00+00:00'
        await service.algorithms.cycle(record)
        analysis.update(buy=False,sell=True)
        await service.algorithms.cycle(record)
        assert connector.close_position.call_args.args[1]=='own-position'
        assert connector.open_prop_order.await_count==1
    run(scenario())

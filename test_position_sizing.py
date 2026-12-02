import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from backend.position_sizing import PositionSizing,resolve_sizing,quantity,daily_envelope,trading_day,PreflightRejected
from backend.strategy import Strategy,Condition
from backend.mt5_worker import MT5Worker
from backend import copy_trading as store,portfolio
from test_copy_trading import isolated_store,account,deployment,FakeMT5


@pytest.mark.parametrize('mode,value,kind,amount',[
    ('RISK_PERCENT',1,'risk',50),('RISK_USD',100,'risk',50),
    ('NOTIONAL_USD',2000,'notional',1000),('FIXED_CONTRACTS',3,'units',3)])
def test_portfolio_weights_allocate_cash_but_not_fractional_contracts(mode,value,kind,amount):
    plan=resolve_sizing({'mode':mode,'value':value},'NT8',Strategy().to_dict(),10000,.5)
    assert plan['kind']==kind and plan['amount']==amount


def test_original_algorithm_and_portfolio_have_distinct_risk_owners():
    spec=Strategy(risk_per_trade_pct=3,risk_multiplier=2).to_dict()
    assert resolve_sizing(None,'MT5',spec,50000,.4,portfolio_risk=1)['amount']==200
    with pytest.raises(ValueError,match='excede'):
        resolve_sizing(None,'MT5',spec,50000)
    with pytest.raises(ValueError,match='equivalencia'):
        resolve_sizing(None,'NT8',Strategy(sizing_mode='FIXED_LOT').to_dict(),50000)


def test_institutional_example_freezes_daily_nav_and_consumes_only_own_envelope():
    policy=PositionSizing(mode='INSTITUTIONAL',daily_loss_percent=3).model_dump();state={}
    nav,left=daily_envelope(state,policy,50000,2/5,-100)
    assert nav==50000 and left==500
    plan=resolve_sizing(policy,'NT8',Strategy().to_dict(),50000,.4,remaining=left,day_nav=nav)
    assert plan['amount']==300  # half of the algorithm's $600 daily envelope
    nav,left=daily_envelope(state,policy,49000,.4,-550)
    assert nav==50000 and left==50
    assert resolve_sizing(policy,'NT8',{},49000,.4,remaining=left,day_nav=nav)['amount']==50
    assert daily_envelope(state,policy,60000,.4,1000)[1]==600  # profits do not expand the envelope


def test_native_steps_and_risk_cap_never_round_up():
    plan={'kind':'risk','amount':99,'max_risk':99}
    assert quantity(plan,40,100000,1,1,100)==2
    with pytest.raises(ValueError,match='mínimo'):
        quantity(plan,100,100000,1,1,100)
    with pytest.raises(ValueError,match='excede'):
        quantity({'kind':'units','amount':3,'max_risk':99},40,None,1,1,100)
    with pytest.raises(ValueError):PositionSizing(mode='FIXED_LOTS').for_platform('MFP')
    with pytest.raises(ValueError):PositionSizing(mode='FIXED_CONTRACTS',value=1.5).for_platform('NT8')


@pytest.mark.parametrize('mode,value,weight,expected',[
    ('RISK_USD',50,1,.45),('RISK_PERCENT',1,.5,.45),('FIXED_LOTS',.2,.5,.2),
    ('NOTIONAL_USD',22002,.5,.1)])
def test_mt5_worker_uses_assignment_policy_and_broker_profit_conversion(mode,value,weight,expected):
    broker=FakeMT5();worker=MT5Worker(broker,account());record=deployment()
    record.update(position_sizing=PositionSizing(mode=mode,value=value).model_dump(),sizing_strategy=Strategy().to_dict(),max_lot=100)
    result=worker.open_position(record,'sizing-entry','EURUSD','BUY',1.099,1.103,weight)
    assert result and broker.sent[0]['volume']==pytest.approx(expected)


def test_mt5_institutional_remaining_budget_limits_quantity():
    broker=FakeMT5();broker.daily_pnl=lambda magic,start,session_start:-150
    worker=MT5Worker(broker,account());record=deployment()
    record.update(position_sizing=PositionSizing(mode='INSTITUTIONAL',daily_loss_percent=2).model_dump(),sizing_strategy=Strategy().to_dict())
    worker.open_position(record,'institutional-entry','EURUSD','BUY',1.099,1.103)
    assert broker.sent[0]['volume']==pytest.approx(.45)


def test_size_edits_require_pause_and_preserve_frozen_weights():
    from backend.api import app
    record=deployment();record['strategies']=[{'weight':.4},{'weight':.6}]
    store.put('deployment',record['id'],record);client=TestClient(app)
    body={'mode':'RISK_USD','value':100}
    assert client.patch('/api/execution/sessions/deploy1/sizing',json=body).status_code==409
    record['state']='PAUSED';store.put('deployment',record['id'],record)
    assert client.patch('/api/execution/sessions/deploy1/sizing',json=body).status_code==200
    assert [x['weight'] for x in store.get('deployment','deploy1')['strategies']]==[.4,.6]


def test_mfp_portfolio_snapshots_weights_and_pauses_all_legs_after_uncertain_fill(tmp_path,monkeypatch):
    from backend.perps.safe_service import SafeCopierService
    from backend.perps.algorithms import AssignmentRequest
    from backend.perps.models import PlanConfig
    first=Strategy(strategy_id='one',symbol='NASDAQ',max_weekly_loss_pct=0,max_monthly_loss_pct=0,
        buy_conditions=[Condition('RSI',{},'LESS_THAN',target_value=30)])
    second=Strategy.from_dict(first.to_dict()|{'id':'two','symbol':'EURUSD'})
    monkeypatch.setattr(portfolio.Portfolio,'load',lambda key:NS(name='Portfolio',risk_budget=1,weights=[2,3],
        strategies=[{'strategy':first.to_dict()},{'strategy':second.to_dict()}]))
    service=SafeCopierService(tmp_path/'state.json')
    service.connection_store.records['conn']={'id':'conn','provider':'mfp','name':'test'}
    cfg=PlanConfig(mode='live',mfp_api_key='fp_live_FAKE_TEST',mfp_account_id='acct',enforce_weekend_rule=False)
    monkeypatch.setattr(service.connection_store,'config',lambda *a:cfg.model_copy())
    connector=NS(check_health=AsyncMock(return_value={'ready_live':True,'equity':10000,'policy':{}}),
        get_open_prop_position=AsyncMock(return_value=None),resolve_market=AsyncMock(side_effect=lambda cfg: {'market_id':cfg.mfp_symbol}),
        get_live_quote_price=AsyncMock(return_value=100),open_prop_order=AsyncMock(side_effect=TimeoutError('unknown fill')))
    manager=service.algorithms
    monkeypatch.setattr(manager,'resources',lambda record:(manager.config(record),None,connector))
    analysis={'last_closed_bar':'bar1','buy':True,'sell':False,'atr':2}
    monkeypatch.setattr(manager,'analyze',AsyncMock(side_effect=lambda key:dict(analysis)))
    parent=manager.create(AssignmentRequest(source_type='portfolio',source_id='port',connection_id='conn',symbol='NAS100',
        symbol_map={'NASDAQ':'NAS100','EURUSD':'EURUSD'},mode='live',max_daily_loss_usd=500,position_sizing=PositionSizing(mode='RISK_USD',value=100)))
    children=[manager.get(key) for key in parent['children']]
    assert [child['weight'] for child in children]==[.4,.6]
    assert len(manager.listing())==1 and len(manager.listing()[0]['legs'])==2
    async def scenario():
        await manager.toggle(parent['id'],True)
        analysis['last_closed_bar']='bar2'
        await manager.tick()
        assert not parent['enabled'] and all(not child['enabled'] for child in children)
        assert children[0]['journal'] and not children[1]['journal']
        assert connector.open_prop_order.await_count==1
        assert connector.open_prop_order.call_args.kwargs['sizing_plan']['amount']==40
    asyncio.run(scenario())


def test_mfp_rejected_preflight_is_not_an_uncertain_order(tmp_path):
    from backend.perps.mfp_api_connector import MFPApiConnector
    from backend.perps.models import PlanConfig
    connector=MFPApiConnector();cfg=PlanConfig(mode='live',mfp_api_key='fp_live_FAKE_TEST',mfp_account_id='acct')
    connector._cached_accounts=[{'id':'acct'}]
    connector.resolve_market=AsyncMock(return_value={'market_id':'x','size_step':1,'min_size':1,'min_notional':1,'tick_size':.1,'max_leverage':10})
    connector.get_live_quote_price=AsyncMock(return_value=100)
    connector._request=AsyncMock()
    async def scenario():
        with pytest.raises(PreflightRejected):
            await connector.open_prop_order(cfg,'buy',100,5,sizing_plan={'kind':'risk','amount':1,'max_risk':1,'max_notional':1000})
        connector._request.assert_not_awaited()
    asyncio.run(scenario())


def test_mfp_preflight_preserves_selected_dollar_risk_after_quote_rounding():
    from backend.perps.mfp_api_connector import MFPApiConnector
    from backend.perps.models import PlanConfig
    connector=MFPApiConnector();cfg=PlanConfig(mode='live',mfp_api_key='fp_live_FAKE_TEST',mfp_account_id='acct')
    connector._cached_accounts=[{'id':'acct'}]
    connector.resolve_market=AsyncMock(return_value={'market_id':'x','size_step':.1,'min_size':.1,'min_notional':1,'tick_size':.1,'max_leverage':5})
    connector.get_live_quote_price=AsyncMock(return_value=100)
    connector._request=AsyncMock(return_value={'data':{'id':'order','status':'rejected'}})
    async def scenario():
        with pytest.raises(RuntimeError,match='rechazó'):
            await connector.open_prop_order(cfg,'buy',1,5,sizing_plan={'kind':'risk','amount':10,'max_risk':10,'max_notional':1000})
        payload=connector._request.call_args.kwargs['json_body']
        assert payload['size']==2 and payload['leverage']<=5
        assert payload['size']*(payload['expected_price']-payload['stop_loss_price'])<=10
    asyncio.run(scenario())


def test_nt8_percent_risk_produces_integer_contracts(monkeypatch):
    broker=FakeMT5();broker.platform='NT8';broker.equity=50000
    broker.symbol_info=lambda symbol:NS(point=.25,digits=2,volume_min=1,volume_max=100,volume_step=1,
        trade_stops_level=1,trade_freeze_level=0,filling_mode=3,trade_exemode=2,point_value=2)
    broker.symbol_info_tick=lambda symbol:NS(bid=20000,ask=20000.25,time=__import__('time').time())
    broker.order_calc_profit=lambda kind,symbol,volume,entry,sl:-abs(entry-sl)*2*volume
    worker=MT5Worker(broker,account());record=deployment()
    record.update(max_lot=100,position_sizing=PositionSizing(mode='RISK_PERCENT',value=1).model_dump(),sizing_strategy=Strategy().to_dict())
    worker.open_position(record,'nt-entry','MNQ','BUY',19980.25,20040.25,.4)
    assert broker.sent[0]['volume']==5


def test_mfp_closed_pnl_ledger_survives_visual_history_limit(tmp_path,monkeypatch):
    from backend.perps.safe_service import SafeCopierService
    from backend.perps.models import PlanConfig
    service=SafeCopierService(tmp_path/'state.json');manager=service.algorithms
    record={'id':'one','strategy':Strategy().to_dict(),'enabled':False,'journal':{},'position':{'position_id':'p'},
        'history':[{}]*100,'daily_realized':{},'connection_id':'x'}
    manager.records['one']=record
    now=__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat()
    connector=NS(get_position=AsyncMock(return_value={'id':'p','status':'closed','closed_at':now,'realized_pnl':-20,'fees':2,'funding':1}))
    monkeypatch.setattr(manager,'resources',lambda record:(PlanConfig(),None,connector))
    asyncio.run(manager.cycle(record))
    day,_=trading_day()
    assert record['daily_realized'][day]==-23 and len(record['history'])==100
    assert not record['position']


def test_mt5_institutional_attributes_manual_exit_to_own_position():
    broker=FakeMT5();worker=MT5Worker(broker,account());record=deployment()
    _,start=trading_day()
    broker.history_deals_get=lambda *a:[NS(position_id=10,magic=record['magic'],time=start+1,profit=0,commission=-1,swap=0),
        NS(position_id=10,magic=0,time=start+2,profit=-149,commission=0,swap=0),
        NS(position_id=99,magic=0,time=start+2,profit=-9999,commission=0,swap=0)]
    record.update(position_sizing=PositionSizing(mode='INSTITUTIONAL',daily_loss_percent=2).model_dump(),sizing_strategy=Strategy().to_dict())
    worker.open_position(record,'manual-pnl-entry','EURUSD','BUY',1.099,1.103)
    assert broker.sent[0]['volume']==pytest.approx(.45)

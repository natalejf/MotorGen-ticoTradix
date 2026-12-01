import asyncio
import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.perps.models import PlanConfig
from backend.perps.mfp_api_connector import MFPApiConnector
from backend.perps.mt5_connector import MT5Connector
from backend.perps.routes import install_perps_routes
from backend.perps.safe_service import SafeCopierService
from backend.perps.roadmap_engine import compute_full_roadmap


def run(coro):
    return asyncio.run(coro)


def test_roadmap_and_simulation(tmp_path):
    svc = SafeCopierService(tmp_path / 'state.json')
    assert compute_full_roadmap(svc.config)['free_risk_profit_usd'] == 168
    async def scenario():
        snap = await svc.execute_balanced_shot('buy')
        pair = snap.progress.active_pair
        assert pair.mt5_sl_price == pair.prop_tp_price
        assert pair.mt5_tp_price == pair.prop_sl_price
        with pytest.raises(RuntimeError):
            await svc.execute_balanced_shot('sell')
        with pytest.raises(RuntimeError):
            svc.reset_roadmap()
        snap = await svc.settle_active_pair('prop_loss')
        assert snap.progress.lost_today_locked
        with pytest.raises(RuntimeError):
            await svc.execute_balanced_shot('buy')
    run(scenario())


def test_secret_redaction_and_restart_off(tmp_path):
    svc = SafeCopierService(tmp_path / 'state.json')
    svc.config.mfp_api_key = 'fp_test_NOT_A_REAL_SECRET'
    svc.config.autopilot_enabled = True
    svc._save_state()
    assert 'NOT_A_REAL_SECRET' not in svc._state_path.read_text()
    assert 'NOT_A_REAL_SECRET' not in svc.get_snapshot().model_dump_json()
    assert not SafeCopierService(svc._state_path).config.autopilot_enabled


def test_corrupt_state_never_overwritten(tmp_path):
    path = tmp_path / 'state.json'
    path.write_text('{bad')
    with pytest.raises(RuntimeError, match='Estado Perps inválido'):
        SafeCopierService(path)
    assert path.read_text() == '{bad'


def test_unknown_order_survives_restart(tmp_path):
    svc = SafeCopierService(tmp_path / 'state.json')
    svc.journal = {'client_order_id':'stx-unknown','stage':'mfp_pending'}
    svc._save_state()
    recovered = SafeCopierService(svc._state_path)
    assert recovered.journal['client_order_id'] == 'stx-unknown'
    assert recovered.fault
    with pytest.raises(RuntimeError):
        run(recovered.execute_balanced_shot('buy'))


def test_api_explicit_account_and_exact_symbol():
    mfp = MFPApiConnector()
    assert mfp._pick_account_id(PlanConfig(mfp_account_id='missing'), [{'id':'other'}]) == ''
    assert mfp._pick_account_id(PlanConfig(), [{'id':'other'}]) == ''
    mt5 = SimpleNamespace(symbol_info=lambda s: None)
    assert MT5Connector()._resolve_symbol_sync(mt5, 'TYPO') is None


def test_connection_error_is_not_a_closed_source():
    c = MFPApiConnector()
    c._cached_accounts = [{'id':'a'}]
    c.resolve_market = AsyncMock(return_value={'market_id':'composite|XYZ100'})
    c._request = AsyncMock(side_effect=TimeoutError('offline'))
    with pytest.raises(TimeoutError):
        run(c.get_open_prop_position(PlanConfig(mode='live', mfp_api_key='fp_test_fake', mfp_account_id='a')))


def test_mfp_pending_order_is_not_a_fill():
    c = MFPApiConnector()
    c._cached_accounts = [{'id':'a'}]
    c.resolve_market = AsyncMock(return_value={'market_id':'composite|XYZ100','size_step':.001,'min_size':.001,'min_notional':1,'max_leverage':12,'tick_size':.1})
    c.get_live_quote_price = AsyncMock(return_value=100)
    c._request = AsyncMock(return_value={'data':{'id':'o','status':'rejected'}})
    cfg = PlanConfig(mode='live', mfp_api_key='fp_test_fake', mfp_account_id='a')
    with pytest.raises(RuntimeError, match='rechazó'):
        run(c.open_prop_order(cfg,'buy',100,5,client_order_id='stable-id'))
    assert c._request.call_args.kwargs['idempotency'] == 'stable-id'


def test_mfp_no_fake_market():
    c = MFPApiConnector()
    c._markets_cache = {'other':{'market_id':'other','symbol':'other'}}
    with pytest.raises(RuntimeError, match='catálogo'):
        run(c.resolve_market(PlanConfig(mfp_symbol='TYPO')))


def test_nonfinite_config_rejected():
    with pytest.raises(ValueError):
        PlanConfig(stop_pts=float('nan'))


def test_routes_origin_lock_and_concurrent_execution(tmp_path):
    app = FastAPI()
    get_service = install_perps_routes(app, tmp_path/'state.json')
    with TestClient(app) as client:
        assert client.get('/api/perps/state').status_code == 200
        assert client.post('/api/perps/execute',json={'prop_side':'buy'}).status_code == 403
        headers={'X-Stratix-Perps':'1'}
        assert client.post('/api/perps/execute',headers={**headers,'Origin':'https://evil.example'},json={'prop_side':'buy'}).status_code == 403
        assert client.post('/api/perps/execute',headers=headers,json={'prop_side':'buy'}).status_code == 200
        assert client.post('/api/perps/execute',headers=headers,json={'prop_side':'buy'}).status_code == 409
        assert client.post('/api/perps/reset',headers=headers,json={}).status_code == 409
        assert client.post('/api/perps/settle',headers=headers,json={}).status_code == 200
        assert get_service().progress.active_pair is None


def test_live_manual_simulated_settlement_forbidden(tmp_path):
    svc = SafeCopierService(tmp_path/'state.json')
    run(svc.execute_balanced_shot('buy'))
    svc.config.mode='live'
    with pytest.raises(RuntimeError, match='resultados confirmados'):
        run(svc.settle_active_pair('prop_win'))


def test_mt5_wrong_account_rejected():
    mt5=SimpleNamespace(account_info=lambda:SimpleNamespace(login=2,server='wrong'), terminal_info=lambda:SimpleNamespace(connected=True))
    with pytest.raises(RuntimeError,match='no coincide'):
        MT5Connector()._validate_account(mt5,PlanConfig(mt5_login=1,mt5_server='expected'))


def test_live_timeout_records_id_without_opening_mt5(tmp_path):
    svc = SafeCopierService(tmp_path/'state.json')
    svc.config.mode='live'
    svc.refresh_connections = AsyncMock()
    svc.mfp.get_open_prop_position = AsyncMock(return_value=None)
    svc.mt5._open_hedge_order_sync = Mock(return_value={'ok':True})
    svc.mt5.open_hedge_order = AsyncMock()
    svc.mfp.open_prop_order = AsyncMock(side_effect=TimeoutError('unknown fill'))
    with pytest.raises(RuntimeError,match='Reconciliar'):
        run(svc.execute_balanced_shot('buy'))
    assert svc.journal['client_order_id'].startswith('stx-')
    assert svc.fault
    svc.mt5.open_hedge_order.assert_not_awaited()
    with pytest.raises(RuntimeError):
        run(svc.execute_balanced_shot('buy'))
    assert svc.mfp.open_prop_order.await_count == 1


def test_dpapi_roundtrip():
    from backend.perps.security import protect
    import os
    if os.name != 'nt':
        pytest.skip('Windows DPAPI')
    encrypted=protect('fp_test_fake')
    assert 'fp_test_fake' not in encrypted
    assert protect(encrypted,decrypt=True) == 'fp_test_fake'


def test_official_policy_blocks_new_exposure():
    from backend.perps.funded_rules_guardian import FundedRulesGuardian
    from backend.perps.models import CopierProgress
    result = FundedRulesGuardian().evaluate(PlanConfig(), CopierProgress(),
        policy={'opening_exposure_restricted':True,'restriction':None,'trading_halt':None})
    assert not result['allowed']


def test_manual_simulator_waits_instead_of_opening_ema_trade(tmp_path):
    svc=SafeCopierService(tmp_path/'state.json')
    svc.config.autopilot_enabled=True
    svc.config.operation_mode='manual_mirror'
    run(svc.run_autopilot_tick())
    assert svc.progress.active_pair is None
    assert svc.config.autopilot_enabled


def test_real_diagnostics_do_not_verify_simulator(tmp_path):
    svc=SafeCopierService(tmp_path/'state.json')
    svc.mt5.discover=AsyncMock(return_value={'connected':True,'demo':True,'login':123,'server':'Demo'})
    result=run(svc.inspect_connections())
    assert svc.config.mode=='dry_run'
    assert not result['simulated']
    assert not result['mfp']['connected']
    assert 'API Key' in result['mfp']['error']
    assert result['mt5']['connected']
    assert not result['mt5']['ready_live']
    assert 'Crea una conexión' in result['mt5']['error']


def test_connection_registry_redacts_keys_and_invalidates_old_checks(tmp_path):
    from backend.perps.connections import ConnectionStore, ConnectionInput
    store=ConnectionStore(tmp_path/'connections.json',MT5Connector())
    record=store.upsert(ConnectionInput(provider='mfp',name='Test',api_key='fp_test_fake',symbol='NAS100'))
    assert record['key_configured']
    assert 'fp_test_fake' not in json.dumps(record)
    assert 'fp_test_fake' not in store.path.read_text()
    cid=record['id']
    with patch.object(MFPApiConnector,'check_health',new=AsyncMock(return_value={'connected':True,'ready_live':False,'accounts':[{'id':'a'}],'error':'Selecciona cuenta'})):
        checked=run(store.verify(cid))
    assert checked['verification']['accounts'][0]['id']=='a'
    assert not checked['verification']['ready_live']
    store.upsert(ConnectionInput(provider='mfp',name='Renamed',account_id='a'),cid)
    assert store.config(cid).mfp_api_key=='fp_test_fake'
    assert store.config(cid).mfp_account_id=='a'
    reloaded=ConnectionStore(store.path,MT5Connector())
    assert not reloaded.listing()[0]['verification']['connected']


def test_connection_routes_create_verify_assign_without_arming(tmp_path):
    app=FastAPI();get_service=install_perps_routes(app,tmp_path/'state.json')
    with TestClient(app) as client:
        h={'X-Stratix-Perps':'1'}
        res=client.post('/api/perps/connections',headers=h,json={'provider':'mt5','name':'Demo','login':123,'server':'Demo','symbol':'USTECm'})
        assert res.status_code==200
        cid=res.json()['id']
        svc=get_service();svc.mt5.check_health=AsyncMock(return_value={'connected':True,'error':''})
        assert client.post(f'/api/perps/connections/{cid}/verify',headers=h,json={}).json()['verification']['ready_live']
        res=client.post('/api/perps/connections/select',headers=h,json={'mt5':cid})
        assert res.status_code==200
        assert res.json()['config']['mt5_login']==123
        assert res.json()['config']['mode']=='dry_run'
        assert not res.json()['config']['autopilot_enabled']
        assert 'encrypted_key' not in client.get('/api/perps/connections').text


def test_reset_countdown_in_midnight_buffer(tmp_path):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    svc=SafeCopierService(tmp_path/'state.json')
    result=svc.get_clock_info(datetime(2026,12,1,0,2,tzinfo=ZoneInfo('America/New_York')))
    assert result['next_reset_countdown']=='0h 03m'

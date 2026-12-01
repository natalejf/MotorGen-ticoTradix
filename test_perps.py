import asyncio
import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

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

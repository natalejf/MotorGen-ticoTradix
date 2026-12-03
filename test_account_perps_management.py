from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.perps.routes import install_perps_routes


def test_perps_connection_cannot_be_deleted_with_assignments_or_copier_enabled(tmp_path):
    app = FastAPI()
    service = install_perps_routes(app, tmp_path/'state.json')
    with TestClient(app) as client:
        headers = {'X-Stratix-Perps': '1'}
        response = client.post('/api/perps/connections', headers=headers, json=dict(
            provider='mfp', name='MFP', account_id='a', symbol='NAS100'))
        cid = response.json()['id']
        svc = service()
        svc.algorithms.records['algo'] = dict(id='algo', connection_id=cid, enabled=False, position=None, journal={})
        assert client.delete('/api/perps/connections/'+cid, headers=headers).status_code == 409
        assert client.delete('/api/perps/algorithms/algo', headers=headers).status_code == 200
        svc.config.mfp_account_id = 'a'
        svc.config.autopilot_enabled = True
        assert client.delete('/api/perps/connections/'+cid, headers=headers).status_code == 409
        svc.config.autopilot_enabled = False
        assert client.delete('/api/perps/connections/'+cid, headers=headers).status_code == 200
        assert svc.config.mfp_account_id == ''
        assert not svc.connection_store.listing()


def test_perps_portfolio_unlink_preserves_positions_and_pending_orders(tmp_path):
    app = FastAPI()
    service = install_perps_routes(app, tmp_path/'state.json')
    with TestClient(app) as client:
        headers = {'X-Stratix-Perps': '1'}
        manager = service().algorithms
        manager.records = {
            'p': dict(id='p', children=['child'], enabled=False),
            'child': dict(id='child', parent_id='p', enabled=False, position={'position_id':'owned'}, journal={})}
        assert client.delete('/api/perps/algorithms/p', headers=headers).status_code == 409
        assert manager.records['child']['position']['position_id'] == 'owned'
        manager.records['child'].update(position=None, journal={'client_order_id':'pending'})
        assert client.delete('/api/perps/algorithms/p', headers=headers).status_code == 409
        manager.records['child']['journal'] = {}
        assert client.delete('/api/perps/algorithms/child', headers=headers).status_code == 409
        assert client.delete('/api/perps/algorithms/p', headers=headers).status_code == 200
        assert not manager.records

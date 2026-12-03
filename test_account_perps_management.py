from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.perps.routes import install_perps_routes


def test_perps_connection_unlinks_with_assignments_and_pauses_copier(tmp_path):
    app = FastAPI()
    service = install_perps_routes(app, tmp_path/'state.json')
    with TestClient(app) as client:
        headers = {'X-Stratix-Perps': '1'}
        response = client.post('/api/perps/connections', headers=headers, json=dict(
            provider='mfp', name='MFP', account_id='a', symbol='NAS100'))
        cid = response.json()['id']
        svc = service()
        svc.algorithms.records['algo'] = dict(id='algo', connection_id=cid, enabled=False, position=None, journal={})
        assert client.delete('/api/perps/connections/'+cid, headers=headers).status_code == 200
        assert client.delete('/api/perps/algorithms/algo', headers=headers).status_code == 200
        svc.config.mfp_account_id = 'a'
        svc.config.autopilot_enabled = True
        assert client.delete('/api/perps/connections/'+cid, headers=headers).status_code == 200
        svc.config.autopilot_enabled = False
        assert client.delete('/api/perps/connections/'+cid, headers=headers).status_code == 200
        assert svc.connection_store.get(cid)['archived']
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
        assert client.delete('/api/perps/algorithms/p', headers=headers).status_code == 200
        assert manager.records['child']['position']['position_id'] == 'owned'
        manager.records['child'].update(position=None, journal={'client_order_id':'pending'})
        assert client.delete('/api/perps/algorithms/p', headers=headers).status_code == 200
        manager.records['child']['journal'] = {}
        assert client.delete('/api/perps/algorithms/child', headers=headers).status_code == 409
        assert client.delete('/api/perps/algorithms/p', headers=headers).status_code == 200
        assert not manager.listing()


def test_account_status_never_rebuilds_catalogues_on_the_event_loop(tmp_path,monkeypatch):
    import asyncio
    app=FastAPI();service=install_perps_routes(app,tmp_path/'state.json')
    with TestClient(app) as client:
        manager=service().algorithms
        def forbidden():raise AssertionError('Catalogue called during status poll')
        monkeypatch.setattr(manager,'catalogue',forbidden)
        assert client.get('/api/perps/algorithms/status').status_code==200
        def threaded_catalogue():
            try:asyncio.get_running_loop()
            except RuntimeError:return []
            raise AssertionError('Disk catalogue must run outside the event loop')
        monkeypatch.setattr(manager,'catalogue',threaded_catalogue)
        monkeypatch.setattr(manager,'portfolio_catalogue',lambda:[])
        assert client.get('/api/perps/algorithms').status_code==200

"""Connection checks never execute a strategy or send orders."""
import json
import time
import pytest
from types import SimpleNamespace

from fastapi.testclient import TestClient
from backend.api import app
from backend import copy_trading as store
from backend.mt5_connection_check import inspect_terminal
from test_copy_trading import isolated_store, FakeMT5, account


def test_read_only_check_validates_identity_without_orders():
    broker = FakeMT5()
    broker.initialize = lambda *args, **kwargs: True
    broker.shutdown = lambda: None
    result = inspect_terminal(broker, account())
    assert result['verified_demo'] and result['connection_check']
    assert broker.sent == []


@pytest.mark.parametrize('change', ['login', 'real'])
def test_connection_check_rejects_another_account_or_real_account(change):
    broker = FakeMT5()
    broker.initialize = lambda *args, **kwargs: True
    broker.shutdown = lambda: None
    registered = account()
    if change == 'login':
        registered['login'] = 999
    else:
        broker.mode = 2
    with pytest.raises(RuntimeError):
        inspect_terminal(broker, registered)
    assert broker.sent == []


def test_ea_check_reads_terminal_instead_of_trusting_old_snapshot(monkeypatch):
    from backend import ea_bridge
    broker = FakeMT5()
    broker.initialize = lambda *args, **kwargs: True
    broker.shutdown = lambda: None
    monkeypatch.setattr(ea_bridge, 'EABroker', lambda record: broker)
    store.put('account', 'account1', dict(account(), connection_mode='EA'))
    client = TestClient(app)
    assert client.post('/api/copy/connections/check').json()['results'][0]['status'] == 'connected'
    assert broker.sent == []
    broker.terminal_info = lambda: SimpleNamespace(connected=False)
    client.post('/api/copy/connections/check')
    assert not client.get('/api/copy/status').json()['accounts'][0]['connected']


def test_refresh_probes_inactive_but_preserves_running_connector(monkeypatch):
    store.put('account', 'account1', account())
    calls = []
    def run(*args, **kwargs):
        calls.append(json.loads(kwargs['input']))
        return SimpleNamespace(returncode=0, stdout=json.dumps(dict(
            at=time.time(), verified_demo=True, positions=[], connection_check=True)))
    monkeypatch.setattr(store.subprocess, 'run', run)
    client = TestClient(app)
    assert client.post('/api/copy/connections/check').status_code == 200
    row = client.get('/api/copy/status').json()['accounts'][0]
    assert row['connected'] and not row['connector_active']
    # A read-only check must never replace the execution/copy worker's telemetry.
    with pytest.raises(KeyError):
        store.get('snapshot', 'account1')
    store.lease('account1', 'running-worker')
    client.post('/api/copy/connections/check')
    assert len(calls) == 1
    assert client.get('/api/copy/status').json()['accounts'][0]['connector_active']


def test_probe_failure_clears_old_connection(monkeypatch):
    store.put('account', 'account1', account())
    store.put('snapshot', 'account1', dict(at=time.time(), positions=[]))
    def fail(*args, **kwargs):
        raise TimeoutError('Terminal sin respuesta')
    monkeypatch.setattr(store.subprocess, 'run', fail)
    client = TestClient(app)
    client.post('/api/copy/connections/check')
    row = client.get('/api/copy/status').json()['accounts'][0]
    assert not row['connected']
    assert 'sin respuesta' in row['snapshot']['error']


def test_delete_account_blocks_pending_close_then_removes_group_membership():
    store.put('account', 'account1', account())
    store.put('group', 'g', dict(id='g', account_ids=['account1', 'other']))
    store.put('deployment', 'd', dict(id='d', account_id='account1', state='CLOSING'))
    client = TestClient(app)
    assert client.delete('/api/copy/accounts/account1').status_code == 409
    store.put('deployment', 'd', dict(id='d', account_id='account1', state='STOPPED'))
    assert client.delete('/api/copy/accounts/account1').status_code == 200
    assert store.get('group', 'g')['account_ids'] == ['other']
    with pytest.raises(KeyError):
        store.get('account', 'account1')


def test_delete_account_cannot_forget_running_connector_or_copy_master():
    store.put('account', 'account1', account())
    store.lease('account1', 'running')
    client = TestClient(app)
    assert client.delete('/api/copy/accounts/account1').status_code == 409
    with store.connect() as db:
        db.execute('DELETE FROM leases')
    store.put('deployment', 'd', dict(id='d', account_id='other', source_type='account', source_id='account1', state='ACTIVE'))
    assert client.delete('/api/copy/accounts/account1').status_code == 409


def test_native_account_removal_persists_and_can_be_readded():
    client = TestClient(app)
    store.put('ninja_snapshot', 'bridge', dict(at=time.time(), accounts=[dict(
        name='Sim101', provider='Simulator', execution_allowed=True)]))
    request = dict(connection='bridge', account='Sim101')
    assert client.post('/api/copy/native-accounts', json=request).status_code == 200
    assert client.request('DELETE', '/api/copy/native-accounts', json=request).status_code == 200
    assert 'nt:bridge:Sim101' in client.get('/api/copy/status').json()['hidden_native_accounts']
    assert client.post('/api/copy/native-accounts', json=request).status_code == 200
    assert not client.get('/api/copy/status').json()['hidden_native_accounts']


def test_unlink_detaches_immediately_but_preserves_cleanup_and_blocks_resume():
    store.put('deployment', 'd', dict(id='d', account_id='account1', state='ACTIVE'))
    client = TestClient(app)
    result = client.post('/api/copy/deployments/d/close-stop')
    assert result.status_code == 200
    assert result.json()['detached_at'] > 0
    assert store.get('deployment', 'd')['state'] == 'CLOSING'
    assert client.post('/api/copy/deployments/d/pause').status_code == 409
    assert client.post('/api/copy/deployments/d/resume').status_code == 409
    assert store.get('deployment', 'd')['state'] == 'CLOSING'
    store.put('deployment', 'd', dict(id='d', account_id='account1', state='STOPPED'))
    assert client.post('/api/copy/deployments/d/close-stop').json()['state'] == 'STOPPED'


def test_connection_method_can_be_repaired_while_closing_without_changing_identity(tmp_path):
    terminal=tmp_path/'terminal64.exe'
    terminal.write_bytes(b'fake terminal, never executed')
    registered=dict(account(), connection_mode='EA')
    store.put('account','account1',registered)
    store.put('deployment','d',dict(id='d',account_id='account1',state='CLOSING',magic=12345))
    client=TestClient(app)
    result=client.patch('/api/copy/accounts/account1/connection',json=dict(
        connection_mode='PYTHON',terminal_path=str(terminal),login=999))
    assert result.status_code==200
    assert result.json()['login']==123 and result.json()['id']=='account1'
    assert store.get('deployment','d')['state']=='CLOSING'
    assert store.get('deployment','d')['magic']==12345
    assert not store.get('snapshot','account1')['verified_demo']
    store.put('worker_control','account1',{'stop':True})
    assert client.patch('/api/copy/accounts/account1/connection',json=dict(connection_mode='EA')).status_code==200
    assert not store.get('worker_control','account1')['stop']


def test_method_change_requires_idle_connector_and_valid_unique_terminal(tmp_path):
    store.put('account','account1',dict(account(),connection_mode='EA'))
    client=TestClient(app)
    store.lease('account1','old-worker')
    assert client.patch('/api/copy/accounts/account1/connection',json=dict(connection_mode='EA')).status_code==409
    with store.connect() as db:
        db.execute('DELETE FROM leases')
    assert client.patch('/api/copy/accounts/account1/connection',json=dict(connection_mode='PYTHON',terminal_path='missing.exe')).status_code==400
    terminal=tmp_path/'terminal64.exe';terminal.write_bytes(b'fake')
    store.put('account','other',dict(account(),id='other',connection_mode='PYTHON',terminal_path=str(terminal)))
    assert client.patch('/api/copy/accounts/account1/connection',json=dict(connection_mode='PYTHON',terminal_path=str(terminal))).status_code==409
    store.put('deployment','active',dict(id='active',account_id='account1',state='ACTIVE'))
    assert client.patch('/api/copy/accounts/account1/connection',json=dict(connection_mode='EA')).status_code==409


def test_ea_repair_returns_the_actual_application_url_without_exposing_key_in_account():
    store.put('account','account1',dict(account(),connection_mode='EA'))
    client=TestClient(app,base_url='http://localhost:8123')
    result=client.post('/api/copy/accounts/account1/ea-key')
    assert result.status_code==200
    assert result.json()['url']=='http://localhost:8123'
    assert result.json()['account_id']=='account1'
    assert result.json()['token'] not in str(client.get('/api/copy/status').json())

import threading
import time
import pytest
from backend import copy_trading as store
from backend.mt5_worker import MT5Worker,WorkerLeaseHeartbeat,LeaseLost
from test_copy_trading import account,FakeMT5,isolated_store


def test_long_cycle_keeps_single_owner_beyond_original_expiry(monkeypatch):
    from backend.ea_bridge import ensure_ea_worker
    store.put('account','account1',dict(account(),connection_mode='EA'))
    launches=[]
    monkeypatch.setattr(store,'start_local_worker',lambda key:launches.append(key))
    lost=threading.Event()
    assert store.lease('account1','owner',seconds=.5)
    heartbeat=WorkerLeaseHeartbeat('account1','owner',lost,interval=.03,seconds=.5)
    heartbeat.start()
    try:
        time.sleep(1.1)  # The main evaluator is deliberately idle longer than the lease TTL.
        assert not lost.is_set()
        assert not store.lease('account1','duplicate',seconds=.5)
        ensure_ea_worker('account1')
        assert not launches
    finally:heartbeat.stop()


def test_owner_loss_fences_old_worker_and_never_overwrites_new_owner():
    worker=MT5Worker(FakeMT5(),account())
    worker.ensure_ownership()
    heartbeat=WorkerLeaseHeartbeat('account1',worker.owner,worker.lease_lost,interval=.02,seconds=.5)
    heartbeat.start()
    try:
        with store.connect() as db:
            db.execute('UPDATE leases SET owner=?,expires=? WHERE account=?',('new-owner',time.time()+5,'account1'))
        assert worker.lease_lost.wait(1)
        with pytest.raises(LeaseLost):worker.ensure_ownership()
        assert not store.renew_lease('account1',worker.owner)
        with store.connect() as db:
            assert db.execute('SELECT owner FROM leases WHERE account=?',('account1',)).fetchone()['owner']=='new-owner'
        assert not worker.mt5.sent
    finally:heartbeat.stop()


def test_live_ea_transport_does_not_look_disconnected_during_slow_snapshot():
    from fastapi.testclient import TestClient
    from backend.api import app
    store.put('account','account1',dict(account(),connection_mode='EA'))
    store.put('snapshot','account1',dict(at=time.time()-25,verified_demo=True,positions=[]))
    store.put('ea_transport','account1',dict(at=time.time()))
    client=TestClient(app)
    row=client.get('/api/copy/status').json()['accounts'][0]
    assert row['connected'] and row['synchronizing']
    store.put('ea_transport','account1',dict(at=time.time()-10))
    assert not client.get('/api/copy/status').json()['accounts'][0]['connected']

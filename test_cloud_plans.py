import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException

from backend.cloud.app import create_app
from backend.cloud.settings import Settings
from backend.cloud.plans import Plan,period_bounds
from test_cloud_security import PASSWORD,session


@pytest.fixture
def portal(tmp_path):
    settings=Settings('sqlite:///'+str(tmp_path/'cloud.db'),'plans-test-'+('d'*40),
        'http://testserver',tmp_path/'private',tmp_path/'history',False,max_queued_per_user=20,worker_slots=10)
    app=create_app(settings)
    admin=app.state.auth.create_user('Admin@example.com','Admin',PASSWORD,'admin',False)
    user=app.state.auth.create_user('Alice@example.com','Alice',PASSWORD,'user',False)
    return app,admin,user


def configure(app,**changes):
    plan=Plan(name='Test',generation=15,retest=15,portfolio=15,concurrent=10,cooldown_seconds=0)
    app.state.plans.edit('test','free',Plan.model_validate(dict(plan.model_dump(),**changes)))


def test_admin_is_exempt_from_subscription_caps_and_document_limits(portal):
    app,admin,user=portal;configure(app,generation=0,retest=0,portfolio=0,strategies=0,portfolios=0)
    for index in range(15):
        app.state.queue.submit(admin['id'],'generation',{'config':{}})
        app.state.db.save_document(admin['id'],'strategy',str(index),{'strategy':{'id':str(index)}})
    sub=app.state.plans.snapshot(admin['id'])
    assert sub['unlimited'] and sub['usage']['generation']['remaining'] is None
    assert sub['usage']['generation']['reserved']==0
    with pytest.raises(HTTPException) as failure:app.state.queue.submit(user['id'],'generation',{})
    assert failure.value.status_code==402


def test_concurrent_requests_cannot_overspend_last_credit(portal):
    app,_,user=portal;configure(app,generation=1)
    def submit(_):
        try:return app.state.queue.submit(user['id'],'generation',{})['id']
        except HTTPException as exc:return exc.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:values=list(pool.map(submit,range(2)))
    assert sum(isinstance(value,str) for value in values)==1 and 402 in values
    assert app.state.plans.snapshot(user['id'])['usage']['generation']['remaining']==0


def test_reservations_cancel_and_server_failure_are_refunded_once(portal):
    app,_,user=portal;configure(app,generation=1)
    queue=app.state.queue
    job=queue.submit(user['id'],'generation',{})
    queue.cancel(user['id'],job['id']);queue.cancel(user['id'],job['id'])
    assert app.state.plans.snapshot(user['id'])['usage']['generation']['remaining']==1
    job=queue.submit(user['id'],'generation',{});queue.claim('worker')
    queue.update('worker',job['id'],state='FAILED');queue.update('worker',job['id'],state='SUCCEEDED')
    assert app.state.plans.snapshot(user['id'])['usage']['generation']['remaining']==1


@pytest.mark.parametrize('state',['SUCCEEDED','CANCELLED','TIMED_OUT'])
def test_started_sessions_consume_credit_and_apply_cooldown(portal,state):
    app,_,user=portal;configure(app,cooldown_seconds=600)
    queue=app.state.queue;job=queue.submit(user['id'],'generation',{});queue.claim('worker')
    queue.update('worker',job['id'],state=state)
    sub=app.state.plans.snapshot(user['id'])
    assert sub['usage']['generation']['used']==1 and sub['cooldown_until']>time.time()
    with pytest.raises(HTTPException) as failure:queue.submit(user['id'],'portfolio',{})
    assert failure.value.status_code==429


def test_retests_charge_each_selected_algorithm_and_budgets_are_separate(portal):
    app,_,user=portal;configure(app,retest=2,generation=1,portfolio=1)
    app.state.queue.submit(user['id'],'retest',{'strategies':[{},{}]})
    sub=app.state.plans.snapshot(user['id'])
    assert sub['usage']['retest']['reserved']==2
    assert sub['usage']['generation']['remaining']==1
    with pytest.raises(HTTPException):app.state.queue.submit(user['id'],'retest',{'strategies':[{}]})


def test_expiry_and_downgrade_preserve_documents_and_usage(portal):
    app,admin,user=portal;configure(app,generation=1,strategies=1)
    plans=app.state.plans;plans.assign(admin['id'],user['id'],'elite',time.time()+600)
    for i in range(4):app.state.db.save_document(user['id'],'strategy',str(i),{'id':str(i)})
    job=app.state.queue.submit(user['id'],'generation',{});app.state.queue.claim('worker')
    app.state.queue.update('worker',job['id'],state='SUCCEEDED')
    plans.assign(admin['id'],user['id'],'elite',time.time()-1)
    sub=plans.snapshot(user['id'])
    assert sub['expired'] and sub['plan_id']=='free' and sub['documents']['strategy']==4
    assert sub['usage']['generation']['remaining']==0
    assert len(app.state.db.documents(user['id'],'strategy'))==4
    with pytest.raises(HTTPException):app.state.db.save_document(user['id'],'strategy','extra',{})
    app.state.db.save_document(user['id'],'strategy','0',{'id':'0','updated':True})


def test_period_reset_and_plan_change_do_not_reset_current_usage(portal):
    app,admin,user=portal;configure(app,generation=1)
    job=app.state.queue.submit(user['id'],'generation',{});app.state.queue.claim('w')
    app.state.queue.update('w',job['id'],state='SUCCEEDED')
    app.state.plans.assign(admin['id'],user['id'],'starter',None)
    assert app.state.plans.snapshot(user['id'])['usage']['generation']['used']==1
    start,end=period_bounds('week',time.time())
    with app.state.db.connect(write=True) as conn:
        conn.execute('UPDATE job_usage SET created=? WHERE job_id=?',(start-1,job['id']))
    assert app.state.plans.snapshot(user['id'])['usage']['generation']['used']==0
    assert end-start==7*86400


def test_claim_respects_per_user_concurrency_across_workers_without_blocking_others(portal):
    app,_,user=portal;configure(app,concurrent=3)
    queue=app.state.queue
    for _ in range(3):queue.submit(user['id'],'generation',{})
    configure(app,concurrent=1)
    other=app.state.auth.create_user('Bob@example.com','Bob',PASSWORD,'user',False)
    queue.submit(other['id'],'generation',{})
    with ThreadPoolExecutor(max_workers=3) as pool:claimed=list(pool.map(queue.claim,['one','two','three']))
    assert len([item for item in claimed if item and item['user_id']==user['id']])==1
    assert len([item for item in claimed if item and item['user_id']==other['id']])==1


def test_ten_users_can_be_claimed_concurrently(portal):
    app,admin,user=portal;configure(app,concurrent=1)
    ids=[user['id']]
    for index in range(9):
        ids.append(app.state.auth.create_user(f'user{index}@example.com','User',PASSWORD,'user',False)['id'])
    for owner in ids:app.state.queue.submit(owner,'generation',{})
    with ThreadPoolExecutor(max_workers=10) as pool:claimed=list(pool.map(app.state.queue.claim,[f'w{i}' for i in range(10)]))
    assert {item['user_id'] for item in claimed}==set(ids)
    assert len({item['id'] for item in claimed})==10


def test_only_admin_can_assign_or_edit_plans(portal):
    app,admin,user=portal;alice=session(app);owner=session(app,'Admin')
    assert alice.get('/api/admin/plans').status_code==403
    assert alice.put('/api/admin/users/'+user['id']+'/subscription',json={'plan_id':'elite'}).status_code==403
    assert owner.put('/api/admin/users/'+user['id']+'/subscription',json={'plan_id':'starter'}).status_code==200
    assert alice.get('/api/cloud/subscription').json()['plan_id']=='starter'
    assert owner.put('/api/admin/plans/starter',json=Plan(name='Starter',generation=15).model_dump()).status_code==200
    assert owner.put('/api/admin/plans/starter',json={'name':'Bad','concurrent':100}).status_code==422
    assert owner.put('/api/admin/users/'+user['id']+'/subscription',json={'plan_id':'unknown'}).status_code==422


def test_stale_worker_refunds_and_migration_is_repeatable(portal):
    app,_,user=portal;configure(app,generation=1)
    job=app.state.queue.submit(user['id'],'generation',{});app.state.queue.claim('lost')
    with app.state.db.connect(write=True) as conn:conn.execute('UPDATE jobs SET lease=0 WHERE id=?',(job['id'],))
    app.state.queue.claim('new')
    assert app.state.queue.get(user['id'],job['id'])['state']=='INTERRUPTED'
    assert app.state.plans.snapshot(user['id'])['usage']['generation']['remaining']==1
    app.state.db.initialize();app.state.db.initialize()
    assert app.state.plans.snapshot(user['id'])['config']['generation']==1


def test_version_one_migration_preserves_existing_data(portal):
    app,_,user=portal
    app.state.db.save_document(user['id'],'strategy','saved',{'id':'saved'})
    job=app.state.queue.submit(user['id'],'generation',{})
    with app.state.db.connect(write=True) as conn:
        for table in ('job_usage','subscriptions','plans'):conn.execute('DROP TABLE '+table)
        conn.execute('DELETE FROM schema_migrations WHERE version=2')
    app.state.db.initialize()
    assert app.state.db.document(user['id'],'strategy','saved')['id']=='saved'
    assert app.state.queue.get(user['id'],job['id'])['state']=='QUEUED'
    assert app.state.plans.snapshot(user['id'])['usage']['generation']['used']==0


def test_runtime_is_server_assigned_and_worker_stops_at_plan_limit(portal,tmp_path):
    from backend.cloud.worker import Worker
    app,_,user=portal;configure(app,max_job_seconds=30)
    job=app.state.queue.submit(user['id'],'generation',{'_limits':{'max_job_seconds':999999}})
    worker=Worker(app.state.settings);claimed=worker.queue.claim(worker.id)
    assert claimed['payload']['_limits']['max_job_seconds']==30
    class BusyProcess:
        def poll(self):return None
    root=tmp_path/'job';root.mkdir()
    worker.running[job['id']]=dict(job=claimed,process=BusyProcess(),root=root,started=time.monotonic()-31,
                                 stop_at=None,reason=None)
    worker.tick()
    assert worker.running[job['id']]['reason']=='TIMED_OUT'
    assert (root/'STOP').exists()


def test_disabling_feature_cancels_pending_reservation_and_returns_credit(portal):
    app,_,user=portal;configure(app)
    job=app.state.queue.submit(user['id'],'generation',{})
    configure(app,generation=0)
    assert app.state.queue.claim('worker') is None
    assert app.state.queue.get(user['id'],job['id'])['state']=='CANCELLED'
    with app.state.db.connect() as conn:
        assert conn.execute('SELECT refunded FROM job_usage WHERE job_id=?',(job['id'],)).fetchone()['refunded']==1

import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.cloud.app import create_app
from backend.cloud.settings import Settings
from backend.cloud.queue import JobQueue

PASSWORD='TestOnlyPassword!2026'


@pytest.fixture
def cloud(tmp_path):
    settings=Settings('sqlite:///'+str(tmp_path/'cloud.db'),'test-secret-'+('a'*40),'http://testserver',tmp_path/'private',tmp_path/'history',False,max_job_seconds=120)
    app=create_app(settings)
    from backend.cloud.plans import Plan
    app.state.plans.edit('test','free',Plan(name='Test',period='month',generation=100,retest=100,portfolio=100,concurrent=3,cooldown_seconds=0,strategies=1000,portfolios=1000))
    users=[app.state.auth.create_user(f'{name}@example.com',name,PASSWORD,role,False) for name,role in [('Admin','admin'),('Alice','user'),('Bob','user')]]
    return app,users,settings


def session(app,name='Alice'):
    client=TestClient(app)
    response=client.post('/api/auth/login',json={'email':name+'@example.com','password':PASSWORD},headers={'Origin':'http://testserver'})
    assert response.status_code==200,response.text
    client.headers.update({'X-CSRF-Token':response.json()['csrf_token'],'Origin':'http://testserver'})
    return client


def test_production_refuses_insecure_defaults(tmp_path):
    with pytest.raises(ValueError):Settings('sqlite:///x','x'*40,'https://app.example.com',tmp_path,tmp_path).validate()
    with pytest.raises(ValueError):Settings('postgresql://u:short@db/app','x'*40,'https://app.example.com',tmp_path,tmp_path).validate()


def test_no_local_admin_or_broker_api_can_be_exposed(cloud):
    app,_,_=cloud;client=TestClient(app)
    assert client.get('/app',follow_redirects=False).status_code==303
    assert client.get('/api/licenses').status_code==401
    assert client.get('/api/user/profile').status_code==401
    client=session(app)
    for path in ('/api/licenses','/api/copy/status','/api/perps/algorithms','/api/ninja/status','/api/user/regenerate-license'):
        assert client.get(path).status_code==404
    assert client.get('/backend/cloud/database.py').status_code==404
    assert client.get('/api/admin/users').status_code==403


def test_csrf_host_and_origin_checks(cloud):
    app,_,_=cloud;client=session(app)
    assert client.post('/api/cloud/portfolio-search',json={},headers={'Origin':'https://evil.example'}).status_code==403
    assert client.post('/api/cloud/portfolio-search',json={},headers={'X-CSRF-Token':'bad'}).status_code==403
    assert client.get('/api/auth/me',headers={'Host':'evil.example'}).status_code==400
    assert client.get('/cloud.css').headers['x-content-type-options']=='nosniff'
    assert client.post('/api/cloud/generation',content=b'x'*1_000_001).status_code==413


def test_sessions_are_hashed_and_revoked(cloud):
    app,users,_=cloud;client=session(app)
    cookie=client.cookies['stratix_session']
    with app.state.db.connect() as conn:
        row=conn.execute('SELECT token_hash FROM sessions').fetchone()
        assert row['token_hash']!=cookie and len(row['token_hash'])==64
        password=conn.execute('SELECT password_hash FROM users WHERE id=?',(users[1]['id'],)).fetchone()['password_hash']
        assert password.startswith('$argon2id$') and PASSWORD not in password
    assert client.post('/api/auth/logout',json={}).status_code==200
    assert client.get('/api/auth/me').status_code==401


def test_user_data_and_jobs_are_owner_scoped(cloud):
    app,users,_=cloud;db=app.state.db;queue=app.state.queue
    db.save_document(users[1]['id'],'strategy','same',{'strategy':{'id':'same','name':'Alice private'}})
    db.save_document(users[2]['id'],'strategy','same',{'strategy':{'id':'same','name':'Bob private'}})
    alice=session(app);bob=session(app,'Bob')
    assert alice.get('/api/strategies/saved').json()[0]['strategy']['name']=='Alice private'
    assert bob.get('/api/strategies/saved').json()[0]['strategy']['name']=='Bob private'
    job=queue.submit(users[1]['id'],'retest',{'strategies':[{}]})
    assert bob.get('/api/cloud/jobs/'+job['id']).status_code==404
    assert bob.post('/api/cloud/jobs/'+job['id']+'/cancel',json={}).status_code==404
    assert not bob.get('/api/cloud/jobs').json()
    assert alice.delete('/api/strategy/same').status_code==200
    assert bob.get('/api/strategies/saved').json()[0]['strategy']['name']=='Bob private'


def test_admin_creation_temporary_password_and_password_change(cloud):
    app,_,_=cloud;admin=session(app,'Admin')
    result=admin.post('/api/admin/users',json={'email':'new@example.com','name':'New','role':'user'})
    assert result.status_code==200
    value=result.json();new=TestClient(app)
    login=new.post('/api/auth/login',json={'email':'new@example.com','password':value['temporary_password']},headers={'Origin':'http://testserver'})
    new.headers.update({'Origin':'http://testserver','X-CSRF-Token':login.json()['csrf_token']})
    assert new.get('/api/auth/me').json()['user']['must_change_password']
    assert new.get('/api/cloud/jobs').status_code==403
    changed=new.post('/api/auth/password',json={'current_password':value['temporary_password'],'new_password':'DifferentPassword!2026'})
    assert changed.status_code==200
    assert new.get('/api/auth/me').status_code==401
    assert 'password_hash' not in json.dumps(admin.get('/api/admin/users').json())
    assert value['temporary_password'] not in json.dumps(admin.get('/api/admin/audit').json())


def test_last_admin_and_disabled_user_jobs(cloud):
    app,users,_=cloud;admin=session(app,'Admin');alice=session(app)
    job=app.state.queue.submit(users[1]['id'],'retest',{'strategies':[{}]})
    assert admin.patch('/api/admin/users/'+users[0]['id'],json={'active':False}).status_code==409
    assert admin.patch('/api/admin/users/'+users[1]['id'],json={'active':False}).status_code==200
    assert alice.get('/api/auth/me').status_code==401
    assert app.state.queue.get(users[1]['id'],job['id'])['state']=='CANCELLED'


def test_queue_has_exclusive_claim_quota_and_crash_state(cloud):
    app,users,settings=cloud;queue=app.state.queue;owner=users[1]['id']
    jobs=[queue.submit(owner,'retest',{'strategies':[{}]}) for _ in range(3)]
    with pytest.raises(Exception) as failure:queue.submit(owner,'retest',{})
    assert failure.value.status_code==409
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(queue.claim,['worker-one','worker-two']))
    assert len({row['id'] for row in results})==2
    with pytest.raises(Exception) as foreign:queue.get(users[2]['id'],jobs[0]['id'])
    assert foreign.value.status_code==404
    with app.state.db.connect(write=True) as conn:
        conn.execute('UPDATE jobs SET lease=0 WHERE id=?',(results[0]['id'],))
    queue.claim('third-worker')
    assert queue.get(owner,results[0]['id'])['state']=='INTERRUPTED'


def test_login_rate_limit_persists(cloud):
    app,_,_=cloud;client=TestClient(app)
    for _ in range(15):
        assert client.post('/api/auth/login',json={'email':'unknown@example.com','password':'wrong'},headers={'Origin':'http://testserver'}).status_code==401
    assert client.post('/api/auth/login',json={'email':'unknown@example.com','password':'wrong'},headers={'Origin':'http://testserver'}).status_code==429


def test_generation_validation_and_persistent_enqueue(cloud):
    app,users,settings=cloud;client=session(app)
    assert client.post('/api/cloud/generation',json={'config':{'enabled_indicators':[]}}).status_code==422
    assert client.post('/api/cloud/generation',json={'config':{'parallel_workers':4}}).status_code==422
    result=client.post('/api/cloud/generation',json={'config':{'enabled_indicators':['RSI'],'infinite_mode':False,'generations':1,'population_size':4}})
    assert result.status_code==200,result.text
    another=JobQueue(app.state.db,settings)
    assert another.get(users[1]['id'],result.json()['id'])['state']=='QUEUED'

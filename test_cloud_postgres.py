"""Run with STRATIX_TEST_POSTGRES pointing at an EMPTY disposable database."""
import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from backend.cloud.database import Database
from backend.cloud.auth import Auth
from backend.cloud.settings import Settings
from backend.cloud.queue import JobQueue


@pytest.mark.skipif(not os.getenv('STRATIX_TEST_POSTGRES'),reason='PostgreSQL integration URL not configured')
def test_postgres_schema_and_skip_locked_claim(tmp_path):
    settings=Settings(os.environ['STRATIX_TEST_POSTGRES'],secrets.token_hex(32),'http://testserver',tmp_path,tmp_path,False)
    db=Database(settings.database_url);db.initialize();auth=Auth(db,settings)
    with db.connect() as conn:
        assert conn.execute('SELECT COUNT(*) AS n FROM users').fetchone()['n']==0, 'Use an empty disposable test database'
        assert conn.execute('SELECT COUNT(*) AS n FROM jobs').fetchone()['n']==0, 'Use an empty disposable test database'
    user=auth.create_user(secrets.token_hex(8)+'@example.com','Integration',secrets.token_urlsafe(24),'user',False)
    from backend.cloud.plans import Plan,Plans
    Plans(db).edit('test','free',Plan(name='Test',concurrent=3,retest=100,cooldown_seconds=0))
    queue=JobQueue(db,settings)
    for _ in range(3):queue.submit(user['id'],'retest',{'strategies':[{}]})
    with ThreadPoolExecutor(max_workers=2) as executor:
        rows=list(executor.map(queue.claim,['pg-one','pg-two']))
    assert len({row['id'] for row in rows})==2
    assert all(row['user_id']==user['id'] for row in rows)
    for worker,row in zip(['pg-one','pg-two'],rows):queue.update(worker,row['id'],state='FAILED')
    remaining=queue.claim('pg-three');queue.update('pg-three',remaining['id'],state='FAILED')
    Plans(db).edit('test','free',Plan(name='Test',generation=1,concurrent=3,cooldown_seconds=0))
    from fastapi import HTTPException
    def reserve(_):
        try:return queue.submit(user['id'],'generation',{})['id']
        except HTTPException as exc:return exc.status_code
    with ThreadPoolExecutor(max_workers=2) as executor:reservations=list(executor.map(reserve,range(2)))
    assert sum(isinstance(value,str) for value in reservations)==1 and 402 in reservations

import json
import time
import uuid
from fastapi import HTTPException

ACTIVE=('QUEUED','RUNNING','STOP_REQUESTED')


class JobQueue:
    def __init__(self,db,settings):self.db=db;self.settings=settings

    @staticmethod
    def decode(row):
        if not row:return None
        result=dict(row)
        for field in ('payload','progress','result'):result[field]=json.loads(result[field])
        result.pop('worker',None);result.pop('lease',None)
        return result

    def submit(self,owner,kind,payload):
        if kind not in ('generation','retest','portfolio'):raise HTTPException(422,'Trabajo no permitido.')
        with self.db.connect(write=True) as conn:
            suffix=' FOR UPDATE' if conn.postgres else ''
            user=conn.execute('SELECT active FROM users WHERE id=?'+suffix,(owner,)).fetchone()
            if not user or not user['active']:raise HTTPException(403,'Usuario deshabilitado.')
            count=conn.execute("SELECT COUNT(*) AS n FROM jobs WHERE user_id=? AND state IN ('QUEUED','RUNNING','STOP_REQUESTED')",(owner,)).fetchone()['n']
            if count>=self.settings.max_queued_per_user:raise HTTPException(409,'Ya tienes el máximo de trabajos activos/en cola.')
            key=uuid.uuid4().hex;now=time.time()
            conn.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                (key,owner,kind,'QUEUED',json.dumps(payload,allow_nan=False),'{}','{}','',now,now,None,None))
        return self.get(owner,key)

    def get(self,owner,key):
        with self.db.connect() as conn:row=conn.execute('SELECT * FROM jobs WHERE user_id=? AND id=?',(owner,key)).fetchone()
        if not row:raise HTTPException(404,'Trabajo no encontrado.')
        return self.decode(row)

    def listing(self,owner):
        with self.db.connect() as conn:
            return [dict(row,progress={},result={}) for row in conn.execute('SELECT id,user_id,kind,state,error,created,updated FROM jobs WHERE user_id=? ORDER BY created DESC LIMIT 100',(owner,)).fetchall()]

    def cancel(self,owner,key):
        with self.db.connect(write=True) as conn:
            conn.execute("UPDATE jobs SET state=CASE WHEN state='QUEUED' THEN 'CANCELLED' ELSE 'STOP_REQUESTED' END,updated=? WHERE user_id=? AND id=? AND state IN ('QUEUED','RUNNING')",(time.time(),owner,key))
        return self.get(owner,key)

    def claim(self,worker):
        now=time.time()
        with self.db.connect(write=True) as conn:
            # A crashed worker never turns a computation into a false success.
            conn.execute("UPDATE jobs SET state='INTERRUPTED',error='El worker se interrumpió. Puedes repetir el trabajo.',updated=? WHERE state IN ('RUNNING','STOP_REQUESTED') AND lease<?",(now,now))
            suffix=' FOR UPDATE OF j SKIP LOCKED' if conn.postgres else ''
            row=conn.execute("""SELECT j.* FROM jobs j JOIN users u ON u.id=j.user_id
                WHERE j.state='QUEUED' AND u.active=1 ORDER BY j.created,j.id LIMIT 1"""+suffix).fetchone()
            if not row:return None
            conn.execute("UPDATE jobs SET state='RUNNING',worker=?,lease=?,updated=? WHERE id=? AND state='QUEUED'",(worker,now+30,now,row['id']))
            result=self.decode(row);result['state']='RUNNING'
            return result

    def heartbeat(self,worker):
        with self.db.connect(write=True) as conn:
            now=time.time()
            conn.execute('INSERT INTO workers VALUES(?,?) ON CONFLICT(id) DO UPDATE SET heartbeat=excluded.heartbeat',(worker,now))
            conn.execute("UPDATE jobs SET lease=? WHERE worker=? AND state IN ('RUNNING','STOP_REQUESTED')",(now+30,worker))

    def update(self,worker,key,progress=None,result=None,state=None,error=''):
        with self.db.connect(write=True) as conn:
            row=conn.execute('SELECT state FROM jobs WHERE id=? AND worker=?',(key,worker)).fetchone()
            if not row or row['state'] not in ('RUNNING','STOP_REQUESTED'):return
            if progress is not None:conn.execute('UPDATE jobs SET progress=?,updated=? WHERE id=?',(json.dumps(progress,allow_nan=False),time.time(),key))
            if result is not None:conn.execute('UPDATE jobs SET result=? WHERE id=?',(json.dumps(result,allow_nan=False),key))
            if state:conn.execute('UPDATE jobs SET state=?,error=?,updated=?,lease=NULL WHERE id=?',(state,error,time.time(),key))

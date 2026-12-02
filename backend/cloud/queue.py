import json
import time
import uuid
from fastapi import HTTPException
from backend.cloud.plans import Plans,period_bounds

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
            user=conn.execute('SELECT * FROM users WHERE id=?'+suffix,(owner,)).fetchone()
            if not user or not user['active']:raise HTTPException(403,'Usuario deshabilitado.')
            count=conn.execute("SELECT COUNT(*) AS n FROM jobs WHERE user_id=? AND state IN ('QUEUED','RUNNING','STOP_REQUESTED')",(owner,)).fetchone()['n']
            if count>=self.settings.max_queued_per_user:raise HTTPException(409,'Ya tienes el máximo de trabajos activos/en cola.')
            key=uuid.uuid4().hex;now=time.time()
            entitlement,units=Plans(self.db).admit(conn,user,kind,payload,now)
            payload=dict(payload,_limits=dict(max_job_seconds=self.settings.max_job_seconds if entitlement['unlimited'] else
                         min(self.settings.max_job_seconds,entitlement['config']['max_job_seconds'])))
            conn.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                (key,owner,kind,'QUEUED',json.dumps(payload,allow_nan=False),'{}','{}','',now,now,None,None))
            conn.execute('INSERT INTO job_usage VALUES(?,?,?,?,?,NULL,NULL,0)',
                         (key,owner,kind,0 if entitlement['unlimited'] else units,now))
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
            conn.execute("UPDATE job_usage SET refunded=1,ended=? WHERE job_id=? AND user_id=? AND started IS NULL AND job_id IN (SELECT id FROM jobs WHERE state='CANCELLED')",(time.time(),key,owner))
        return self.get(owner,key)

    def claim(self,worker):
        now=time.time()
        with self.db.connect(write=True) as conn:
            # Serialize admission across worker replicas, not across computations.
            if conn.postgres:conn.execute('SELECT pg_advisory_xact_lock(1948712202)')
            # A crashed worker never turns a computation into a false success.
            conn.execute("UPDATE jobs SET state='INTERRUPTED',error='El worker se interrumpió. Puedes repetir el trabajo.',updated=? WHERE state IN ('RUNNING','STOP_REQUESTED') AND lease<?",(now,now))
            conn.execute("UPDATE job_usage SET refunded=1,ended=? WHERE refunded=0 AND job_id IN (SELECT id FROM jobs WHERE state='INTERRUPTED')",(now,))
            rows=conn.execute("""SELECT j.* FROM jobs j JOIN users u ON u.id=j.user_id
                WHERE j.state='QUEUED' AND u.active=1 ORDER BY j.created,j.id LIMIT 1000""").fetchall()
            for row in rows:
                user=conn.execute('SELECT * FROM users WHERE id=?',(row['user_id'],)).fetchone()
                if not user['active']:continue
                row=conn.execute("SELECT * FROM jobs WHERE id=? AND state='QUEUED'"+
                                 (' FOR UPDATE SKIP LOCKED' if conn.postgres else ''),(row['id'],)).fetchone()
                if not row:continue
                entitlement=Plans(self.db).effective(conn,user,now);config=entitlement['config']
                if not entitlement['unlimited']:
                    start,end=period_bounds(config['period'],now)
                    usage=conn.execute('SELECT COALESCE(SUM(units),0) AS n FROM job_usage WHERE user_id=? AND kind=? AND created>=? AND created<? AND refunded=0',
                                       (user['id'],row['kind'],start,end)).fetchone()['n']
                    # Old reservations cannot bypass expiry or a downgrade.
                    if config[row['kind']] is not None and (config[row['kind']]==0 or usage>config[row['kind']]):
                        conn.execute("UPDATE jobs SET state='CANCELLED',error='El plan cambió o venció. Se devolvió el cupo reservado.',updated=? WHERE id=?",(now,row['id']))
                        conn.execute('UPDATE job_usage SET refunded=1,ended=? WHERE job_id=?',(now,row['id']))
                        continue
                    active=conn.execute("SELECT COUNT(*) AS n FROM jobs WHERE user_id=? AND state IN ('RUNNING','STOP_REQUESTED')",(user['id'],)).fetchone()['n']
                    if active>=config['concurrent']:continue
                    last=conn.execute('SELECT MAX(ended) AS at FROM job_usage WHERE user_id=? AND started IS NOT NULL AND refunded=0',(user['id'],)).fetchone()['at']
                    if last and now<last+config['cooldown_seconds']:continue
                result=self.decode(row);result['state']='RUNNING'
                limits=result['payload'].setdefault('_limits',{})
                limits['max_job_seconds']=min(limits.get('max_job_seconds',self.settings.max_job_seconds),self.settings.max_job_seconds,
                    self.settings.max_job_seconds if entitlement['unlimited'] else config['max_job_seconds'])
                conn.execute("UPDATE jobs SET state='RUNNING',worker=?,lease=?,updated=?,payload=? WHERE id=? AND state='QUEUED'",
                             (worker,now+30,now,json.dumps(result['payload'],allow_nan=False),row['id']))
                conn.execute('UPDATE job_usage SET started=? WHERE job_id=?',(now,row['id']))
                return result

    def heartbeat(self,worker):
        with self.db.connect(write=True) as conn:
            now=time.time()
            conn.execute('INSERT INTO workers VALUES(?,?) ON CONFLICT(id) DO UPDATE SET heartbeat=excluded.heartbeat',(worker,now))
            conn.execute("UPDATE jobs SET lease=? WHERE worker=? AND state IN ('RUNNING','STOP_REQUESTED')",(now+30,worker))

    def update(self,worker,key,progress=None,result=None,state=None,error=''):
        with self.db.connect(write=True) as conn:
            row=conn.execute('SELECT state FROM jobs WHERE id=? AND worker=?'+(' FOR UPDATE' if conn.postgres else ''),(key,worker)).fetchone()
            if not row or row['state'] not in ('RUNNING','STOP_REQUESTED'):return
            if progress is not None:conn.execute('UPDATE jobs SET progress=?,updated=? WHERE id=?',(json.dumps(progress,allow_nan=False),time.time(),key))
            if result is not None:conn.execute('UPDATE jobs SET result=? WHERE id=?',(json.dumps(result,allow_nan=False),key))
            if state:
                if row['state']=='STOP_REQUESTED' and state=='SUCCEEDED':state='CANCELLED'
                conn.execute('UPDATE jobs SET state=?,error=?,updated=?,lease=NULL WHERE id=?',(state,error,time.time(),key))
                conn.execute('UPDATE job_usage SET ended=?,refunded=? WHERE job_id=?',
                             (time.time(),int(state in ('FAILED','INTERRUPTED')),key))

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path


class Connection:
    def __init__(self,raw,postgres):self.raw=raw;self.postgres=postgres
    def execute(self,sql,args=()):return self.raw.execute(sql.replace('?','%s') if self.postgres else sql,args)


class Database:
    def __init__(self,url):self.url=url;self.postgres=url.startswith(('postgres://','postgresql://'))

    @contextmanager
    def connect(self,write=False):
        if self.postgres:
            import psycopg
            from psycopg.rows import dict_row
            raw=psycopg.connect(self.url,row_factory=dict_row,connect_timeout=10)
        else:
            if not self.url.startswith('sqlite:///'):raise ValueError('DATABASE_URL no válido.')
            path=Path(self.url[len('sqlite:///'):]);path.parent.mkdir(parents=True,exist_ok=True)
            raw=sqlite3.connect(path,timeout=15);raw.row_factory=sqlite3.Row
            raw.execute('PRAGMA foreign_keys=ON');raw.execute('PRAGMA busy_timeout=15000')
            if write:raw.execute('BEGIN IMMEDIATE')
        try:
            yield Connection(raw,self.postgres)
            raw.commit()
        except BaseException:
            raw.rollback();raise
        finally:raw.close()

    def initialize(self):
        definitions=[
            '''CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,email TEXT UNIQUE NOT NULL,name TEXT NOT NULL,
            password_hash TEXT NOT NULL,role TEXT NOT NULL,active INTEGER NOT NULL,created DOUBLE PRECISION NOT NULL,
            must_change_password INTEGER NOT NULL DEFAULT 0)''',
            '''CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),
            expires DOUBLE PRECISION NOT NULL)''',
            '''CREATE TABLE IF NOT EXISTS documents(user_id TEXT NOT NULL REFERENCES users(id),kind TEXT NOT NULL,
            id TEXT NOT NULL,body TEXT NOT NULL,updated DOUBLE PRECISION NOT NULL,PRIMARY KEY(user_id,kind,id))''',
            '''CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),kind TEXT NOT NULL,
            state TEXT NOT NULL,payload TEXT NOT NULL,progress TEXT NOT NULL,result TEXT NOT NULL,error TEXT NOT NULL,
            created DOUBLE PRECISION NOT NULL,updated DOUBLE PRECISION NOT NULL,worker TEXT,lease DOUBLE PRECISION)''',
            'CREATE INDEX IF NOT EXISTS jobs_owner ON jobs(user_id,created)',
            '''CREATE TABLE IF NOT EXISTS login_attempts(bucket TEXT PRIMARY KEY,count INTEGER NOT NULL,reset_at DOUBLE PRECISION NOT NULL)''',
            '''CREATE TABLE IF NOT EXISTS workers(id TEXT PRIMARY KEY,heartbeat DOUBLE PRECISION NOT NULL)''',
            '''CREATE TABLE IF NOT EXISTS audit(id TEXT PRIMARY KEY,actor TEXT NOT NULL,action TEXT NOT NULL,
            target TEXT NOT NULL,created DOUBLE PRECISION NOT NULL)''',
            'CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY,applied DOUBLE PRECISION NOT NULL)']
        with self.connect(write=True) as conn:
            if conn.postgres:conn.execute('SELECT pg_advisory_xact_lock(1948712201)')
            for sql in definitions:conn.execute(sql)
            row=conn.execute('SELECT MAX(version) AS version FROM schema_migrations').fetchone()
            if row['version'] not in (None,1,2):raise RuntimeError('La versión del esquema requiere una migración compatible.')
            conn.execute('INSERT INTO schema_migrations VALUES(1,?) ON CONFLICT(version) DO NOTHING',(time.time(),))
            conn.execute('CREATE TABLE IF NOT EXISTS plans(id TEXT PRIMARY KEY,body TEXT NOT NULL)')
            conn.execute('''CREATE TABLE IF NOT EXISTS subscriptions(user_id TEXT PRIMARY KEY REFERENCES users(id),
                plan_id TEXT NOT NULL REFERENCES plans(id),expires DOUBLE PRECISION,updated DOUBLE PRECISION NOT NULL)''')
            conn.execute('''CREATE TABLE IF NOT EXISTS job_usage(job_id TEXT PRIMARY KEY REFERENCES jobs(id),
                user_id TEXT NOT NULL REFERENCES users(id),kind TEXT NOT NULL,units INTEGER NOT NULL,
                created DOUBLE PRECISION NOT NULL,started DOUBLE PRECISION,ended DOUBLE PRECISION,refunded INTEGER NOT NULL DEFAULT 0)''')
            conn.execute('CREATE INDEX IF NOT EXISTS usage_owner ON job_usage(user_id,kind,created)')
            from backend.cloud.plans import DEFAULT_PLANS
            for key,config in DEFAULT_PLANS.items():
                conn.execute('INSERT INTO plans VALUES(?,?) ON CONFLICT(id) DO NOTHING',(key,config.model_dump_json()))
            conn.execute('INSERT INTO schema_migrations VALUES(2,?) ON CONFLICT(version) DO NOTHING',(time.time(),))

    def audit(self,conn,actor,action,target):
        conn.execute('INSERT INTO audit VALUES(?,?,?,?,?)',(uuid.uuid4().hex,actor,action,target,time.time()))

    def documents(self,owner,kind):
        with self.connect() as conn:
            return [json.loads(row['body']) for row in conn.execute('SELECT body FROM documents WHERE user_id=? AND kind=? ORDER BY updated DESC',(owner,kind)).fetchall()]

    def document(self,owner,kind,key):
        with self.connect() as conn:
            row=conn.execute('SELECT body FROM documents WHERE user_id=? AND kind=? AND id=?',(owner,kind,key)).fetchone()
        if not row:raise KeyError(key)
        return json.loads(row['body'])

    def save_document(self,owner,kind,key,value):
        body=json.dumps(value,allow_nan=False,ensure_ascii=False)
        if len(body.encode())>2_000_000:raise ValueError('Documento demasiado grande.')
        with self.connect(write=True) as conn:
            suffix=' FOR UPDATE' if conn.postgres else ''
            user=conn.execute('SELECT * FROM users WHERE id=?'+suffix,(owner,)).fetchone()
            from backend.cloud.plans import Plans
            plan=Plans(self).effective(conn,user)
            cap=plan['config']['strategies' if kind=='strategy' else 'portfolios']
            existing=conn.execute('SELECT id FROM documents WHERE user_id=? AND kind=? AND id=?',(owner,kind,key)).fetchone()
            count=conn.execute('SELECT COUNT(*) AS n FROM documents WHERE user_id=? AND kind=?',(owner,kind)).fetchone()['n']
            if not existing and cap is not None and count>=cap:
                from fastapi import HTTPException
                raise HTTPException(402,'Tu biblioteca alcanzó el límite del plan. Tus datos existentes se conservan.')
            conn.execute('''INSERT INTO documents VALUES(?,?,?,?,?) ON CONFLICT(user_id,kind,id)
                DO UPDATE SET body=excluded.body,updated=excluded.updated''',(owner,kind,key,body,time.time()))

    def delete_document(self,owner,kind,key):
        with self.connect(write=True) as conn:
            return conn.execute('DELETE FROM documents WHERE user_id=? AND kind=? AND id=?',(owner,kind,key)).rowcount

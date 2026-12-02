import hashlib
import hmac
import re
import secrets
import time
import uuid
import threading

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError,InvalidHashError
from fastapi import HTTPException

COOKIE='stratix_session'
hasher=PasswordHasher()
DUMMY_HASH=hasher.hash(secrets.token_urlsafe(32))
HASH_SLOTS=threading.BoundedSemaphore(2)


def verify_password(encoded,password):
    if not HASH_SLOTS.acquire(blocking=False):raise HTTPException(429,'Acceso ocupado. Inténtalo de nuevo en unos segundos.')
    try:return hasher.verify(encoded,password)
    finally:HASH_SLOTS.release()


def email(value):
    value=value.strip().lower()
    if len(value)>254 or not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',value):raise HTTPException(422,'Correo no válido.')
    return value


def password_hash(password):
    if not 12<=len(password)<=128:raise HTTPException(422,'La contraseña debe tener entre 12 y 128 caracteres.')
    if not HASH_SLOTS.acquire(blocking=False):raise HTTPException(429,'Acceso ocupado. Inténtalo de nuevo en unos segundos.')
    try:return hasher.hash(password)
    finally:HASH_SLOTS.release()


def digest(token):return hashlib.sha256(token.encode()).hexdigest()


def public_user(row):return {key:row[key] for key in ('id','email','name','role','active','created','must_change_password')}


class Auth:
    def __init__(self,db,settings):self.db=db;self.settings=settings

    def csrf(self,token):return hmac.new(self.settings.secret.encode(),token.encode(),hashlib.sha256).hexdigest()

    def user(self,request,allow_password_change=False):
        token=request.cookies.get(COOKIE,'')
        with self.db.connect() as conn:
            row=conn.execute('''SELECT u.* FROM users u JOIN sessions s ON s.user_id=u.id
                WHERE s.token_hash=? AND s.expires>? AND u.active=1''',(digest(token),time.time())).fetchone()
        if not row:raise HTTPException(401,'Inicia sesión.')
        if request.method not in ('GET','HEAD','OPTIONS'):
            self.check_origin(request)
            if not hmac.compare_digest(request.headers.get('x-csrf-token',''),self.csrf(token)):
                raise HTTPException(403,'Solicitud no verificada. Recarga la página.')
        if row['must_change_password'] and not allow_password_change:raise HTTPException(403,'Debes cambiar la contraseña temporal.')
        return dict(row)

    def admin(self,request):
        user=self.user(request)
        if user['role']!='admin':raise HTTPException(403,'Solo administradores.')
        return user

    def check_origin(self,request):
        if request.headers.get('origin')!=self.settings.origin:
            raise HTTPException(403,'Origen no autorizado.')

    def create_user(self,address,name,password,role='user',temporary=True,actor='bootstrap'):
        address=email(address)
        if role not in ('user','admin'):raise HTTPException(422,'Rol no válido.')
        if not name.strip() or len(name)>100:raise HTTPException(422,'Nombre no válido.')
        key=uuid.uuid4().hex;encoded=password_hash(password)
        with self.db.connect(write=True) as conn:
            if conn.execute('SELECT id FROM users WHERE email=?',(address,)).fetchone():raise HTTPException(409,'Ya existe un usuario con ese correo.')
            conn.execute('INSERT INTO users VALUES(?,?,?,?,?,?,?,?)',(key,address,name.strip(),encoded,role,1,time.time(),int(temporary)))
            self.db.audit(conn,actor,'user.create',key)
            row=conn.execute('SELECT * FROM users WHERE id=?',(key,)).fetchone()
        return public_user(row)

    def login(self,request,response,address,password):
        self.check_origin(request)
        address=email(address)
        ip=request.client.host if request.client else 'unknown'
        # Persistent limits work across API replicas; both IP and email are limited.
        for label in (ip,address):
            bucket=hmac.new(self.settings.secret.encode(),label.encode(),hashlib.sha256).hexdigest()
            with self.db.connect(write=True) as conn:
                conn.execute('DELETE FROM login_attempts WHERE reset_at<?',(time.time()-86400,))
                if conn.postgres:conn.execute('SELECT id FROM users ORDER BY id LIMIT 1 FOR UPDATE')
                row=conn.execute('SELECT * FROM login_attempts WHERE bucket=?',(bucket,)).fetchone()
                now=time.time();count=row['count'] if row and row['reset_at']>now else 0
                if count>=15:raise HTTPException(429,'Demasiados intentos. Espera 15 minutos.')
                conn.execute('''INSERT INTO login_attempts VALUES(?,?,?) ON CONFLICT(bucket)
                    DO UPDATE SET count=excluded.count,reset_at=excluded.reset_at''',
                    (bucket,count+1,row['reset_at'] if count else now+900))
        with self.db.connect(write=True) as conn:
            row=conn.execute('SELECT * FROM users WHERE email=?',(address,)).fetchone()
            try:verified=verify_password(row['password_hash'] if row else DUMMY_HASH,password)
            except (VerificationError,InvalidHashError):verified=False
            if not row or not verified or not row['active']:raise HTTPException(401,'Correo o contraseña incorrectos.')
            if hasher.check_needs_rehash(row['password_hash']):conn.execute('UPDATE users SET password_hash=? WHERE id=?',(password_hash(password),row['id']))
            token=secrets.token_urlsafe(48)
            conn.execute('DELETE FROM sessions WHERE expires<?',(time.time(),))
            conn.execute('INSERT INTO sessions VALUES(?,?,?)',(digest(token),row['id'],time.time()+self.settings.session_seconds))
            for label in (ip,address):
                bucket=hmac.new(self.settings.secret.encode(),label.encode(),hashlib.sha256).hexdigest()
                conn.execute('DELETE FROM login_attempts WHERE bucket=?',(bucket,))
            self.db.audit(conn,row['id'],'login',row['id'])
        response.set_cookie(COOKIE,token,httponly=True,secure=self.settings.production,samesite='lax',
            max_age=self.settings.session_seconds,path='/')
        return dict(user=public_user(row),csrf_token=self.csrf(token))

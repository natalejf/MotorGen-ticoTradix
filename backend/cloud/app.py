import json
import secrets
import time
import uuid
from pathlib import Path

from fastapi import FastAPI,HTTPException,Request,Response
from fastapi.responses import FileResponse,RedirectResponse,JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel,Field

from backend.cloud.auth import Auth,COOKIE,digest,password_hash,public_user,verify_password
from backend.cloud.database import Database
from backend.cloud.queue import JobQueue
from backend.cloud.settings import Settings
from backend.cloud.plans import Plans,Plan

FRONTEND=Path(__file__).resolve().parents[2]/'frontend'


class Credentials(BaseModel):
    email:str=Field(max_length=254)
    password:str=Field(min_length=1,max_length=128)


class NewUser(BaseModel):
    email:str=Field(max_length=254)
    name:str=Field(min_length=1,max_length=100)
    role:str='user'


class UserEdit(BaseModel):
    role:str|None=None
    active:bool|None=None


class PasswordChange(BaseModel):
    current_password:str=Field(max_length=128)
    new_password:str=Field(min_length=12,max_length=128)


class Generation(BaseModel):
    config:dict


class PortfolioCreate(BaseModel):
    name:str=Field(min_length=1,max_length=100)
    strategy_ids:list[str]=Field(min_length=1,max_length=10)
    weights:list[float]|None=None
    risk_budget:float=Field(default=1,gt=0,le=5,allow_inf_nan=False)


class SavedCandidate(BaseModel):
    job_id:str
    strategy_id:str
    folder:str=Field(default='General',min_length=1,max_length=100)


class RetestRequest(BaseModel):
    strategy_ids:list[str]=Field(min_length=1,max_length=10)


class SubscriptionEdit(BaseModel):
    plan_id:str=Field(max_length=30)
    expires:float|None=Field(default=None,ge=0,allow_inf_nan=False)


def create_app(settings:Settings):
    settings.validate();db=Database(settings.database_url);db.initialize()
    auth=Auth(db,settings);queue=JobQueue(db,settings);plans=Plans(db)
    app=FastAPI(title='Stratix Cloud',docs_url=None,redoc_url=None,openapi_url=None)
    app.state.db=db;app.state.auth=auth;app.state.queue=queue;app.state.settings=settings
    app.state.plans=plans

    @app.get('/api/cloud/subscription')
    def my_subscription(request:Request):return plans.snapshot(auth.user(request)['id'])

    @app.get('/api/admin/plans')
    def list_plans(request:Request):
        auth.admin(request);return plans.listing()

    @app.put('/api/admin/plans/{key}')
    def edit_plan(key:str,req:Plan,request:Request):
        admin=auth.admin(request);plans.edit(admin['id'],key,req);return {'ok':True}

    @app.put('/api/admin/users/{key}/subscription')
    def assign_subscription(key:str,req:SubscriptionEdit,request:Request):
        admin=auth.admin(request)
        return plans.assign(admin['id'],key,req.plan_id,req.expires)

    @app.exception_handler(ValueError)
    async def invalid_value(request,exc):
        return JSONResponse({'detail':'Los datos exceden los límites admitidos o no son válidos.'},status_code=422)
    from urllib.parse import urlsplit
    from backend.cloud.middleware import BodyLimitMiddleware
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=[urlsplit(settings.origin).hostname],www_redirect=False)

    @app.middleware('http')
    async def boundary(request:Request,call_next):
        response=await call_next(request)
        response.headers['Cache-Control']='no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['X-Frame-Options']='DENY'
        response.headers['Referrer-Policy']='no-referrer'
        response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        if settings.production:response.headers['Strict-Transport-Security']='max-age=31536000'
        return response

    @app.get('/health/live')
    def live():return {'ok':True}

    @app.get('/health/ready')
    def ready(response:Response):
        try:
            with db.connect() as conn:conn.execute('SELECT 1').fetchone()
            return {'ok':True}
        except Exception:
            response.status_code=503;return {'ok':False}

    @app.post('/api/auth/login')
    def login(req:Credentials,request:Request,response:Response):
        return auth.login(request,response,req.email,req.password)

    @app.get('/api/auth/me')
    def me(request:Request):
        user=auth.user(request,allow_password_change=True)
        return dict(user=public_user(user),csrf_token=auth.csrf(request.cookies[COOKIE]))

    @app.post('/api/auth/logout')
    def logout(request:Request,response:Response):
        auth.user(request,allow_password_change=True)
        with db.connect(write=True) as conn:conn.execute('DELETE FROM sessions WHERE token_hash=?',(digest(request.cookies[COOKIE]),))
        response.delete_cookie(COOKIE,path='/');return {'ok':True}

    @app.post('/api/auth/password')
    def change_password(req:PasswordChange,request:Request,response:Response):
        from argon2.exceptions import VerificationError,InvalidHashError
        user=auth.user(request,allow_password_change=True)
        if req.current_password==req.new_password:raise HTTPException(422,'Elige una contraseña nueva.')
        try:verify_password(user['password_hash'],req.current_password)
        except (VerificationError,InvalidHashError):raise HTTPException(400,'La contraseña actual no coincide.')
        encoded=password_hash(req.new_password)
        with db.connect(write=True) as conn:
            conn.execute('UPDATE users SET password_hash=?,must_change_password=0 WHERE id=?',(encoded,user['id']))
            conn.execute('DELETE FROM sessions WHERE user_id=?',(user['id'],));db.audit(conn,user['id'],'password.change',user['id'])
        response.delete_cookie(COOKIE,path='/');return {'ok':True,'login_required':True}

    @app.get('/api/admin/users')
    def users(request:Request):
        auth.admin(request)
        with db.connect() as conn:items=[public_user(row) for row in conn.execute('SELECT * FROM users ORDER BY created').fetchall()]
        return [dict(item,subscription=plans.snapshot(item['id'])) for item in items]

    @app.post('/api/admin/users')
    def new_user(req:NewUser,request:Request):
        admin=auth.admin(request);temporary=secrets.token_urlsafe(18)
        user=auth.create_user(req.email,req.name,temporary,req.role,True,admin['id'])
        return dict(user=user,temporary_password=temporary)

    @app.patch('/api/admin/users/{key}')
    def edit_user(key:str,req:UserEdit,request:Request):
        admin=auth.admin(request)
        if req.role is not None and req.role not in ('user','admin'):raise HTTPException(422,'Rol no válido.')
        with db.connect(write=True) as conn:
            if conn.postgres:conn.execute('SELECT pg_advisory_xact_lock(1948712202)')
            if conn.postgres:conn.execute("SELECT id FROM users WHERE role='admin' ORDER BY id FOR UPDATE").fetchall()
            target=conn.execute('SELECT * FROM users WHERE id=?',(key,)).fetchone()
            if not target:raise HTTPException(404,'Usuario no encontrado.')
            role=req.role if req.role is not None else target['role'];active=int(req.active) if req.active is not None else target['active']
            if target['role']=='admin' and target['active'] and (role!='admin' or not active):
                n=conn.execute("SELECT COUNT(*) AS n FROM users WHERE role='admin' AND active=1").fetchone()['n']
                if n<=1:raise HTTPException(409,'Debe quedar al menos un administrador activo.')
            conn.execute('UPDATE users SET role=?,active=? WHERE id=?',(role,active,key))
            conn.execute('DELETE FROM sessions WHERE user_id=?',(key,))
            if not active:
                conn.execute("UPDATE jobs SET state=CASE WHEN state='QUEUED' THEN 'CANCELLED' ELSE 'STOP_REQUESTED' END WHERE user_id=? AND state IN ('QUEUED','RUNNING')",(key,))
                conn.execute("UPDATE job_usage SET refunded=1,ended=? WHERE user_id=? AND started IS NULL AND job_id IN (SELECT id FROM jobs WHERE state='CANCELLED')",(time.time(),key))
            db.audit(conn,admin['id'],'user.update',key)
        return {'ok':True}

    @app.post('/api/admin/users/{key}/reset-password')
    def reset_password(key:str,request:Request):
        admin=auth.admin(request)
        if key==admin['id']:raise HTTPException(409,'Usa Cambiar contraseña para tu propia cuenta.')
        temporary=secrets.token_urlsafe(18);encoded=password_hash(temporary)
        with db.connect(write=True) as conn:
            if not conn.execute('SELECT id FROM users WHERE id=?',(key,)).fetchone():raise HTTPException(404,'Usuario no encontrado.')
            conn.execute('UPDATE users SET password_hash=?,must_change_password=1 WHERE id=?',(encoded,key))
            conn.execute('DELETE FROM sessions WHERE user_id=?',(key,));db.audit(conn,admin['id'],'password.reset',key)
        return {'temporary_password':temporary}

    @app.get('/api/admin/audit')
    def audit(request:Request):
        auth.admin(request)
        with db.connect() as conn:return [dict(row) for row in conn.execute('SELECT * FROM audit ORDER BY created DESC LIMIT 100').fetchall()]

    @app.get('/api/cloud/status')
    def status(request:Request):
        auth.user(request)
        with db.connect() as conn:
            worker=conn.execute('SELECT MAX(heartbeat) AS at FROM workers').fetchone()['at']
        return dict(worker_online=bool(worker and time.time()-worker<15),max_job_seconds=settings.max_job_seconds,
            worker_slots=settings.worker_slots,broker_execution=False,public_signup=False)

    @app.get('/api/cloud/metadata')
    def metadata(request:Request):
        auth.user(request)
        from backend.historical_data import HistoricalArchive,INSTRUMENTS,catalogue_metadata
        from backend.genetic_engine import ALL_28_INDICATORS,ALL_ENTRY_TYPES,ALL_EXIT_MODES
        from backend.exploration_config import ExplorationConfigRequest
        archive=HistoricalArchive(settings.history_dir)
        return dict(symbols=[dict(symbol=key,name=value[2],dataset=catalogue_metadata(archive.metadata(key,'stratix_package')),intraday_dataset=catalogue_metadata(archive.metadata(key,'intraday_bitstamp' if key=='BTCUSD' else 'forexsb'))) for key,value in INSTRUMENTS.items()],
            indicators=ALL_28_INDICATORS,entry_types=ALL_ENTRY_TYPES,exit_modes=ALL_EXIT_MODES,
            defaults=ExplorationConfigRequest().model_dump(),timeframes=['15m','30m','1h','4h','1d'])

    @app.post('/api/cloud/generation')
    def generation(req:Generation,request:Request):
        user=auth.user(request)
        from backend.exploration_config import ExplorationConfigRequest
        from backend.exploration_policy import normalize_config
        from backend.operators import validate_selection
        from backend.historical_data import INSTRUMENTS
        from backend.genetic_engine import ALL_28_INDICATORS,ALL_ENTRY_TYPES,ALL_EXIT_MODES
        try:
            config=normalize_config(ExplorationConfigRequest.model_validate(req.config).model_dump())
            validate_selection(config['enabled_indicators'],config['enabled_operators'])
            symbols=config.get('symbols') or [config['symbol']];timeframes=config.get('timeframes') or [config['timeframe']]
            if not symbols or len(symbols)>17 or any(s not in INSTRUMENTS for s in symbols):raise ValueError('Activo no disponible.')
            if any(tf not in ('15m','30m','1h','4h','1d') for tf in timeframes):raise ValueError('Temporalidad no disponible.')
            if not 4<=config['population_size']<=100:raise ValueError('Población: entre 4 y 100.')
            if config['max_candidates'] is None or config['max_candidates']==0:config['max_candidates']=100
            if not 1<=config['max_candidates']<=100:raise ValueError('Máximo 100 candidatos por trabajo.')
            if not 1<=config['num_combinations']<=100000:raise ValueError('Presupuesto aleatorio: 1 a 100.000.')
            if config['generations']<0 or config['generations']>10000:raise ValueError('Generaciones fuera de rango.')
            if config['parallel_workers']!=0:raise ValueError('La cola cloud asigna un proceso por trabajo; workers internos deben ser 0.')
            if config['start_date'] and config['end_date'] and config['start_date']>config['end_date']:raise ValueError('Rango de fechas invertido.')
            if not set(config['enabled_indicators'])<=set(ALL_28_INDICATORS):raise ValueError('Indicador no disponible.')
            if not config['enabled_entry_types'] or not set(config['enabled_entry_types'])<=set(ALL_ENTRY_TYPES):raise ValueError('Tipos de entrada no válidos.')
            if not config['enabled_exit_modes'] or not set(config['enabled_exit_modes'])<=set(ALL_EXIT_MODES):raise ValueError('Tipos de salida no válidos.')
            if not 100<=config['initial_deposit']<=10000000:raise ValueError('Capital de backtest: entre 100 y 10.000.000 USD.')
            json.dumps(config,allow_nan=False)
        except (ValueError,TypeError) as exc:raise HTTPException(422,str(exc)[:500])
        return queue.submit(user['id'],'generation',{'config':config})

    @app.get('/api/cloud/jobs')
    def jobs(request:Request):return queue.listing(auth.user(request)['id'])

    @app.get('/api/cloud/jobs/{key}')
    def job(key:str,request:Request):return queue.get(auth.user(request)['id'],key)

    @app.get('/api/cloud/jobs/{key}/candidates/{candidate_id}/trades')
    def cloud_trade_history(key:str,candidate_id:str,request:Request,offset:int=0,limit:int=100,download:bool=False):
        import hashlib
        from backend.trade_history import page,csv_text
        from fastapi.responses import PlainTextResponse
        user=auth.user(request);job=queue.get(user['id'],key)
        result=job['result'] or job['progress']
        candidate=next((c for c in result.get('candidates',[]) if c['strategy']['id']==candidate_id),None)
        if not candidate:
            try:
                saved=db.document(user['id'],'strategy',candidate_id)
                if saved.get('trade_job_id')==key:candidate=saved
            except KeyError:pass
        if not candidate:raise HTTPException(404,'Candidato no encontrado en tu trabajo.')
        path=settings.data_dir.resolve()/'users'/user['id']/'jobs'/key/'trades'/(hashlib.sha256(candidate_id.encode()).hexdigest()+'.json')
        path.resolve().relative_to(settings.data_dir.resolve())
        if path.exists():
            stored=json.loads(path.read_text(encoding='utf-8'))
            candidate=dict(candidate,trades=stored['trades'],trades_complete=stored['complete'],audit=stored['audit'])
        if download:
            try:value=csv_text(candidate)
            except ValueError as exc:raise HTTPException(409,str(exc))
            return PlainTextResponse(value,media_type='text/csv',headers={'Content-Disposition':'attachment; filename="operaciones.csv"'})
        if offset<0 or not 1<=limit<=500:raise HTTPException(422,'Paginación inválida')
        return page(candidate,offset,limit)

    @app.post('/api/cloud/jobs/{key}/cancel')
    def cancel(key:str,request:Request):return queue.cancel(auth.user(request)['id'],key)

    @app.get('/api/strategies/saved')
    def strategies(request:Request):return db.documents(auth.user(request)['id'],'strategy')

    @app.post('/api/cloud/strategies/save')
    def save_candidate(req:SavedCandidate,request:Request):
        user=auth.user(request);job=queue.get(user['id'],req.job_id)
        if job['kind']!='generation':raise HTTPException(422,'Selecciona un trabajo de generación.')
        result=job['result'] or job['progress'];candidate=next((c for c in result.get('candidates',[]) if c['strategy']['id']==req.strategy_id),None)
        if not candidate:raise HTTPException(404,'Candidato no encontrado en tu trabajo.')
        value=dict(candidate,trade_job_id=req.job_id,folder=req.folder,saved_at=time.strftime('%Y-%m-%d %H:%M:%S'))
        db.save_document(user['id'],'strategy',req.strategy_id,value)
        return {'ok':True}

    @app.delete('/api/strategy/{key}')
    def delete_strategy(key:str,request:Request):
        if not db.delete_document(auth.user(request)['id'],'strategy',key):raise HTTPException(404,'Estrategia no encontrada.')
        return {'ok':True}

    @app.get('/api/portfolios')
    def portfolios(request:Request):return db.documents(auth.user(request)['id'],'portfolio')

    @app.post('/api/portfolio/create')
    def create_portfolio(req:PortfolioCreate,request:Request):
        user=auth.user(request)
        try:items=[db.document(user['id'],'strategy',key) for key in req.strategy_ids]
        except KeyError:raise HTTPException(404,'Una estrategia no pertenece a tu biblioteca.')
        if len(set(req.strategy_ids))!=len(req.strategy_ids):raise HTTPException(422,'No repitas estrategias.')
        from backend.position_sizing import weights_normalized
        try:weights=weights_normalized(req.weights or [1]*len(items))
        except ValueError as exc:raise HTTPException(422,str(exc))
        if len(weights)!=len(items):raise HTTPException(422,'Falta un peso por estrategia.')
        key=uuid.uuid4().hex
        value=dict(id=key,name=req.name,strategies=items,weights=weights,risk_budget=req.risk_budget,
            created_at=time.strftime('%Y-%m-%d %H:%M:%S'),execution_enabled=False)
        db.save_document(user['id'],'portfolio',key,value);return {'portfolio':value}

    @app.delete('/api/portfolio/{key}')
    def delete_portfolio(key:str,request:Request):
        if not db.delete_document(auth.user(request)['id'],'portfolio',key):raise HTTPException(404,'Portafolio no encontrado.')
        return {'ok':True}

    @app.post('/api/cloud/retest')
    def retest(req:RetestRequest,request:Request):
        user=auth.user(request)
        try:items=[db.document(user['id'],'strategy',key) for key in req.strategy_ids]
        except KeyError:raise HTTPException(404,'Estrategia no encontrada en tu biblioteca.')
        return queue.submit(user['id'],'retest',{'strategies':items})

    @app.post('/api/cloud/portfolio-search')
    def portfolio_search(request:Request):
        user=auth.user(request);items=db.documents(user['id'],'strategy')
        if not 2<=len(items)<=100:raise HTTPException(422,'Guarda entre 2 y 100 estrategias antes de explorar portafolios.')
        config=dict(min_strategies=2,max_strategies=min(5,len(items)),initial_deposit=10000,max_portfolios=20,
            weight_mode='EQUAL',objective='diversification_score',min_diversification=0,min_sharpe=0,
            infinite_mode=False,generations=100,population_size=20)
        return queue.submit(user['id'],'portfolio',{'strategies':items,'config':config})

    @app.get('/api/{path:path}')
    @app.post('/api/{path:path}')
    @app.put('/api/{path:path}')
    @app.patch('/api/{path:path}')
    @app.delete('/api/{path:path}')
    def unavailable(path:str,request:Request):
        auth.user(request)
        raise HTTPException(404,'Ruta no disponible en Cloud. Los conectores locales no están expuestos.')

    @app.get('/')
    @app.get('/app')
    def dashboard(request:Request):
        try:auth.user(request,allow_password_change=True)
        except HTTPException:return RedirectResponse('/login',status_code=303)
        return FileResponse(FRONTEND/'cloud.html')

    @app.get('/login')
    def login_page():return FileResponse(FRONTEND/'cloud-login.html')

    @app.get('/cloud.css')
    def stylesheet():return FileResponse(FRONTEND/'cloud.css',media_type='text/css')

    @app.get('/trade-ledger.css')
    def trade_stylesheet():return FileResponse(FRONTEND/'trade-ledger.css',media_type='text/css')

    @app.get('/trade-ledger.js')
    def trade_script():return FileResponse(FRONTEND/'trade-ledger.js',media_type='text/javascript')

    @app.get('/random-mix.js')
    def random_mix_script():return FileResponse(FRONTEND/'random-mix.js',media_type='text/javascript')

    @app.get('/cloud.js')
    def script():return FileResponse(FRONTEND/'cloud.js',media_type='text/javascript')

    return app

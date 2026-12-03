"""Perps runs inside Stratix, with one worker and same-origin local controls."""
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from backend.perps.models import PlanConfig, TradeDirection
from backend.perps.safe_service import SafeCopierService
from backend.perps.roadmap_engine import compute_full_roadmap
from backend.perps.connections import ConnectionInput
from backend.perps.algorithms import AssignmentRequest
from backend.position_sizing import PositionSizing


class Execute(BaseModel):
    prop_side: TradeDirection


class Toggle(BaseModel):
    enabled: bool


class SelectConnections(BaseModel):
    mfp: str = ''
    mt5: str = ''


def install_perps_routes(app, state_path=None):
    service = None
    worker_lock = None
    owns_worker = False
    router = APIRouter(prefix='/api/perps', tags=['Perps'])

    def get_service():
        nonlocal service
        if service is None:
            service = SafeCopierService(Path(state_path or Path(__file__).resolve().parents[2] / 'data/perps/state.json'))
        return service

    async def control(request):
        # A local MT5 terminal must never be controlled by arbitrary websites or unauthenticated LAN clients.
        if request.client and request.client.host not in ('127.0.0.1', '::1', 'testclient'):
            raise HTTPException(403, 'El copiador MT5 se administra desde Stratix en este equipo.')
        origin = request.headers.get('origin')
        if origin and urlsplit(origin).netloc != request.headers.get('host'):
            raise HTTPException(403, 'Origen de control no permitido.')
        if request.method != 'GET' and request.headers.get('x-stratix-perps') != '1':
            raise HTTPException(403, 'Falta cabecera de control Stratix.')
        if request.method != 'GET' and not owns_worker:
            raise HTTPException(503, 'Este proceso no tiene el control exclusivo del copiador.')

    async def invoke(request, action):
        await control(request)
        try:
            svc = get_service()
            async with svc.lock:
                return await action(svc)
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.get('/state')
    async def state(request: Request):
        await control(request)
        try:
            return get_service().get_snapshot()
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc

    @router.get('/connections')
    async def list_connections(request: Request):
        await control(request)
        return {'connections': get_service().connection_store.listing()}

    @router.get('/algorithms')
    async def algorithms(request: Request):
        await control(request)
        manager=get_service().algorithms
        return {'assignments':manager.listing(),'strategies':manager.catalogue(),'portfolios':manager.portfolio_catalogue(),
                'connections':[r for r in get_service().connection_store.listing() if r['provider']=='mfp'],
                'copier': {'enabled':get_service().config.autopilot_enabled,
                           'account_id':get_service().config.mfp_account_id,
                           'has_open_pair':bool(get_service().progress.active_pair),
                           'journal_pending':bool(get_service().journal)}}

    @router.delete('/algorithms/{key}')
    async def delete_algorithm(request: Request, key: str):
        async def action(svc):
            return svc.algorithms.remove(key)
        return await invoke(request, action)

    @router.delete('/connections/{cid}')
    async def delete_connection(request: Request, cid: str):
        async def action(svc):
            record=svc.connection_store.get(cid)
            if any(r['connection_id']==cid for r in svc.algorithms.records.values()):
                raise ValueError('Desvincula primero los algoritmos y portafolios de esta conexión.')
            if cid in svc.algorithms.feeds:
                await svc.algorithms.feeds[cid].close()
                del svc.algorithms.feeds[cid]
            if cid in svc.algorithms.connectors:
                await svc.algorithms.connectors[cid].disconnect()
                del svc.algorithms.connectors[cid]
            cfg=svc.config
            selected=(record['provider']=='mfp' and record.get('account_id') and record['account_id']==cfg.mfp_account_id) or (record['provider']=='mt5' and record.get('login')==cfg.mt5_login and record.get('server')==cfg.mt5_server)
            if selected:
                if cfg.autopilot_enabled or svc.progress.active_pair or svc.journal:
                    raise ValueError('Detén y reconcilia el copiador antes de eliminar su conexión.')
                if record['provider']=='mfp':
                    cfg.mfp_account_id=''
                    cfg.mfp_api_key=''
                    svc._secret_path.unlink(missing_ok=True)
                else:
                    cfg.mt5_login=0
                    cfg.mt5_server=''
                svc._save_state()
            previous=svc.connection_store.records.pop(cid)
            try:
                svc.connection_store.save()
            except Exception:
                svc.connection_store.records[cid]=previous
                raise
            return {'status':'deleted'}
        return await invoke(request, action)

    @router.post('/algorithms')
    async def create_algorithm(request: Request,req: AssignmentRequest):
        async def action(svc):
            return svc.algorithms.create(req)
        return await invoke(request,action)

    @router.post('/algorithms/{key}/analyze')
    async def analyze_algorithm(request: Request,key: str):
        return await invoke(request,lambda svc:svc.algorithms.analyze(key))

    @router.post('/algorithms/{key}/toggle')
    async def toggle_algorithm(request: Request,key: str,req: Toggle):
        return await invoke(request,lambda svc:svc.algorithms.toggle(key,req.enabled))

    @router.post('/algorithms/{key}/reconcile')
    async def reconcile_algorithm(request: Request,key: str):
        return await invoke(request,lambda svc:svc.algorithms.reconcile(key))

    @router.post('/algorithms/{key}/sizing')
    async def change_algorithm_sizing(request:Request,key:str,req:PositionSizing):
        async def action(svc):
            req.for_platform('MFP')
            record=svc.algorithms.get(key)
            records=[record]+[svc.algorithms.get(child) for child in record.get('children',[])]
            if any(r['enabled'] or r.get('position') or r.get('journal') for r in records):
                raise ValueError('Pausa las entradas y resuelve las posiciones/órdenes antes de cambiar el tamaño MFP.')
            for r in records:
                if not r.get('children') and r['mode']=='live':
                    from backend.perps.algorithms import mfp_compatibility
                    from backend.strategy import Strategy
                    reasons=mfp_compatibility(Strategy.from_dict(r['strategy']),req,r.get('portfolio_risk'))
                    if reasons:raise ValueError(' · '.join(reasons))
            for r in records:r['position_sizing']=req.model_dump()
            svc.algorithms.save()
            return record
        return await invoke(request,action)

    @router.post('/connections')
    async def create_connection(request: Request, req: ConnectionInput):
        async def action(svc):
            return svc.connection_store.upsert(req)
        return await invoke(request, action)

    @router.post('/connections/mt5/discover')
    async def discover(request: Request):
        return await invoke(request, lambda svc: svc.mt5.discover())

    @router.post('/connections/{cid}/update')
    async def update_connection(request: Request, cid: str, req: ConnectionInput):
        async def action(svc):
            if svc.progress.active_pair or svc.config.autopilot_enabled:
                raise RuntimeError('Pausa el controlador y cierra su par antes de editar conexiones.')
            if any(r['connection_id']==cid and (r['enabled'] or r['position'] or r['journal']) for r in svc.algorithms.records.values()):
                raise RuntimeError('Esta conexión está reservada por un algoritmo Perps. Pausa sus entradas y resuelve su posición antes de editarla.')
            return svc.connection_store.upsert(req, cid)
        return await invoke(request, action)

    @router.post('/connections/{cid}/verify')
    async def verify_connection(request: Request, cid: str):
        return await invoke(request, lambda svc: svc.connection_store.verify(cid))

    @router.post('/connections/select')
    async def select_connections(request: Request, req: SelectConnections):
        async def action(svc):
            cfg = svc.config.model_copy(deep=True)
            mode = cfg.mode
            for cid, provider in ((req.mfp, 'mfp'), (req.mt5, 'mt5')):
                if not cid:
                    continue
                if svc.connection_store.get(cid)['provider'] != provider:
                    raise ValueError('El proveedor no corresponde al lado del copiador.')
                cfg = svc.connection_store.config(cid, cfg)
            cfg.mode = mode
            return await svc.update_config(cfg)
        return await invoke(request, action)

    @router.post('/connections/refresh')
    async def connections(request: Request):
        async def action(svc):
            await svc.inspect_connections()
            return svc.get_snapshot()
        return await invoke(request, action)

    @router.post('/config')
    async def config(request: Request, cfg: PlanConfig):
        return await invoke(request, lambda svc: svc.update_config(cfg))

    @router.post('/preview')
    async def preview(request: Request, cfg: PlanConfig):
        await control(request)
        return compute_full_roadmap(cfg)

    @router.post('/execute')
    async def execute(request: Request, req: Execute):
        return await invoke(request, lambda svc: svc.execute_balanced_shot(req.prop_side))

    @router.post('/autopilot/toggle')
    async def toggle(request: Request, req: Toggle):
        return await invoke(request, lambda svc: svc.toggle_autopilot(req.enabled))

    @router.post('/settle')
    async def settle(request: Request):
        return await invoke(request, lambda svc: svc.settle_active_pair('manual_close'))

    @router.post('/simulate/{outcome}')
    async def simulate(request: Request, outcome: str):
        async def action(svc):
            if svc.config.mode != 'dry_run' or outcome not in ('prop_win', 'prop_loss'):
                raise RuntimeError('Resultado simulado no permitido.')
            return await svc.settle_active_pair(outcome)
        return await invoke(request, action)

    @router.post('/reset')
    async def reset(request: Request):
        async def action(svc):
            return svc.reset_roadmap()
        return await invoke(request, action)

    @router.post('/reconcile')
    async def reconcile(request: Request):
        return await invoke(request, lambda svc: svc.reconcile())

    @router.post('/next-day')
    async def next_day(request: Request):
        async def action(svc):
            return svc.next_day_reset()
        return await invoke(request, action)

    @router.post('/confirm-action')
    async def confirm(request: Request):
        return await invoke(request, lambda svc: svc.confirm_pending_action())

    @app.on_event('startup')
    async def start():
        nonlocal worker_lock, owns_worker
        # The local terminal is a process-wide resource. Prevent duplicate workers on reload/multiple servers.
        import os
        path = Path(state_path or Path(__file__).resolve().parents[2] / 'data/perps/state.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        worker_lock = path.with_suffix('.lock').open('a+b')
        worker_lock.write(b'0')
        worker_lock.flush()
        worker_lock.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(worker_lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(worker_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            get_service().start_background_loop()
            owns_worker = True
        except (OSError, RuntimeError):
            worker_lock.close()
            worker_lock = None
            # Keep the rest of Stratix available; state endpoint reports invalid state.
            if service:
                service.fault = 'Otro proceso controla Perps; este servidor permanece en lectura.'

    @app.on_event('shutdown')
    async def stop():
        nonlocal owns_worker
        owns_worker = False
        if service:
            await service.stop_background_loop()
        if worker_lock:
            worker_lock.close()

    app.include_router(router)
    return get_service

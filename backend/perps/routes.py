"""Perps runs inside Stratix, with one worker and same-origin local controls."""
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from backend.perps.models import PlanConfig, TradeDirection
from backend.perps.safe_service import SafeCopierService
from backend.perps.roadmap_engine import compute_full_roadmap


class Execute(BaseModel):
    prop_side: TradeDirection


class Toggle(BaseModel):
    enabled: bool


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

    @router.post('/connections/refresh')
    async def connections(request: Request):
        async def action(svc):
            await svc.refresh_connections()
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

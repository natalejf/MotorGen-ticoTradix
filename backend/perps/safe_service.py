"""Serialized execution and persistent recovery around the original roadmap calculator."""
import asyncio
import json
import os
import time
import uuid
from pathlib import Path

from backend.perps.copier_service import CopierService
from backend.perps.models import ActiveHedgePair, PlanConfig, ShotHistoryItem, utc_now_iso
from backend.perps.roadmap_engine import compute_next_shot
from backend.perps.security import protect


class SafeCopierService(CopierService):
    def __init__(self, state_path: Path, **kwargs):
        self.lock = asyncio.Lock()
        self.journal = {}
        self.fault = ""
        self.checked_at = ""
        self.diagnostics = {}
        self._secret = ""
        self._secret_path = state_path.with_suffix('.key')
        super().__init__(state_path, **kwargs)
        self.config.autopilot_enabled = False
        self.config.mfp_api_key = os.environ.get('STRATIX_MFP_API_KEY', '')
        if not self.config.mfp_api_key and self._secret_path.exists():
            try:
                self.config.mfp_api_key = protect(self._secret_path.read_text(), decrypt=True)
            except Exception:
                self.fault = "No se pudo descifrar la API key. Vuelve a configurarla."
        self._save_state()
        from backend.perps.connections import ConnectionStore
        self.connection_store = ConnectionStore(state_path.with_name('connections.json'), self.mt5)
        from backend.perps.algorithms import MFPAlgorithms
        self.algorithms = MFPAlgorithms(self)

    def _load_state(self):
        if not self._state_path.exists():
            return
        try:
            raw = json.loads(self._state_path.read_text(encoding='utf-8'))
            self.config = PlanConfig.model_validate(raw['config'])
            from backend.perps.models import CopierProgress
            self.progress = CopierProgress.model_validate(raw['progress'])
            self.journal = raw.get('journal', {})
            self.fault = raw.get('fault', '')
            if self.journal:
                self.fault = "Ejecución interrumpida: reconciliar órdenes y posiciones antes de continuar."
        except Exception as exc:
            raise RuntimeError("Estado Perps inválido; se conserva el archivo y se bloquea el módulo.") from exc

    def _save_state(self):
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        config = self.config.model_dump(exclude={'mfp_api_key'})
        config['autopilot_enabled'] = False  # Never resume trading on process restart.
        payload = {'config': config, 'progress': self.progress.model_dump(),
                   'journal': self.journal, 'fault': self.fault}
        temporary = self._state_path.with_suffix('.tmp')
        with temporary.open('w', encoding='utf-8') as f:
            json.dump(payload, f, indent=2, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        temporary.replace(self._state_path)

    def get_snapshot(self):
        snap = super().get_snapshot()
        snap.config = self.config.model_copy(update={'mfp_api_key': ''})
        snap.diagnostics = self.diagnostics
        snap.safety = {'fault': self.fault, 'journal': self.journal,
                       'checked_at': self.checked_at,
                       'key_configured': bool(self.config.mfp_api_key),
                       'worker_running': bool(self._bg_task and not self._bg_task.done())}
        if self.fault or self.journal:
            snap.next_shot.can_execute = False
            snap.next_shot.blocked_reason = self.fault or 'Reconciliación pendiente'
        return snap

    async def refresh_connections(self):
        result = await super().refresh_connections()
        self.checked_at = utc_now_iso()
        return result

    async def inspect_connections(self):
        """Explicit real read-only checks, even when the trading plan is in simulation."""
        cfg = self.config.model_copy(update={'mode': 'live'})
        async def mfp():
            from backend.perps.mfp_api_connector import MFPApiConnector
            connector = MFPApiConnector()
            try:
                return await asyncio.wait_for(connector.check_health(cfg), 30)
            except Exception as exc:
                return {'connected': False, 'ready_live': False, 'error': str(exc) or 'MFP agotó el tiempo de verificación.'}
            finally:
                await connector.disconnect()
        async def mt5():
            try:
                discovered = await asyncio.wait_for(self.mt5.discover(), 15)
                if not discovered.get('connected'):
                    return discovered
                if not cfg.mt5_login or not cfg.mt5_server:
                    return discovered | {'ready_live': False, 'error': 'Terminal detectado. Crea una conexión MT5 y selecciónala para este copiador.'}
                result = await self.mt5.check_health(cfg)
                return discovered | result | {'ready_live': bool(result.get('connected') and not result.get('error'))}
            except Exception as exc:
                return {'connected': False, 'ready_live': False, 'error': str(exc) or 'MT5 agotó el tiempo de verificación.'}
        mfp_result, mt5_result = await asyncio.gather(mfp(), mt5())
        self.diagnostics = {'mfp': mfp_result, 'mt5': mt5_result, 'checked_at': utc_now_iso(), 'simulated': False}
        return self.diagnostics

    def _guard(self):
        if self.fault or self.journal:
            raise RuntimeError(self.fault or 'Reconciliación pendiente')
        if hasattr(self,'algorithms') and self.config.mode=='live' and self.config.mfp_account_id:
            for record in self.algorithms.records.values():
                if record['mode']=='live' and (record['enabled'] or record['position'] or record['journal']):
                    if self.algorithms.config(record).mfp_account_id==self.config.mfp_account_id:
                        raise RuntimeError('La cuenta MFP está reservada a un algoritmo directo; no se abre cobertura simultánea.')

    def _fail(self, message):
        self.fault = message.replace(self.config.mfp_api_key, '[oculta]') if self.config.mfp_api_key else message
        self.config.autopilot_enabled = False
        self.connections.mfp_connected = False
        self.connections.mfp_ready_live = False
        self.connections.mt5_connected = False
        self._log('error', self.fault)
        self._save_state()

    async def update_config(self, new_cfg, reset_progress=False):
        self._guard()
        if self.progress.active_pair or self.config.autopilot_enabled:
            raise RuntimeError('Pausa las entradas y cierra el par antes de editar el plan.')
        if new_cfg.mode == 'hybrid_mt5_live':
            raise RuntimeError('Usa simulador o live: el modo híbrido puede operar dinero real sin pata MFP.')
        if new_cfg.autopilot_enabled:
            raise RuntimeError('Guarda primero y utiliza Encender para verificar conexiones.')
        key = new_cfg.mfp_api_key.strip() or self.config.mfp_api_key
        if new_cfg.mfp_api_key.strip():
            if not key.startswith(('fp_live_', 'fp_test_')):
                raise RuntimeError('API key MFP inválida.')
            encrypted = protect(key)
            self._secret_path.write_text(encrypted)
        new_cfg.mfp_api_key = key
        self.mfp._markets_cache.clear()
        self.mfp._cached_accounts.clear()
        return await super().update_config(new_cfg, reset_progress)

    async def toggle_autopilot(self, enabled):
        if enabled:
            self._guard()
            await self.refresh_connections()
            self._require_connections()
            if self.config.mode == 'live' and not self.progress.active_pair:
                if await self.mfp.get_open_prop_position(self.config):
                    raise RuntimeError('Enciende con el mercado MFP seleccionado sin posición; las próximas entradas se copiarán.')
        return await super().toggle_autopilot(enabled)

    async def reconcile(self):
        if self.progress.active_pair:
            raise RuntimeError('Cierra el par en seguimiento para confirmar ambas patas.')
        await self.refresh_connections()
        self._require_connections()
        if self.config.mode == 'live':
            if await self.mfp.get_open_prop_position(self.config) or not await self.mt5.verify_flat(self.config):
                raise RuntimeError('Todavía hay posiciones u órdenes; revisa MFP y MT5 antes de liberar el bloqueo.')
            cid = self.journal.get('client_order_id')
            if cid and self.journal.get('stage') == 'mfp_pending':
                res = await self.mfp._request('GET', self.mfp._base_url(self.config.mfp_api_key) + '/orders',
                    api_key=self.config.mfp_api_key, params={'account_id': self.config.mfp_account_id, 'client_order_id': cid})
                orders = res.get('data')
                if not isinstance(orders, list) or not orders:
                    raise RuntimeError('El servidor aún no confirma la orden por client_order_id; conserva el bloqueo.')
                if any(o.get('status') not in ('filled', 'rejected', 'canceled', 'cancelled') for o in orders):
                    raise RuntimeError('Hay una orden MFP pendiente; no se reenvía.')
        self.journal = {}
        self.fault = ''
        self.config.autopilot_enabled = False
        self._save_state()
        self._log('info', 'Reconciliación completada sin posiciones del copiador. Entradas apagadas.')
        return self.get_snapshot()

    def _require_connections(self):
        c = self.connections
        if not c.mt5_connected or c.mt5_error:
            raise RuntimeError(c.mt5_error or 'MT5 sin conexión')
        if not c.mfp_connected or not c.mfp_ready_live or c.mfp_error:
            raise RuntimeError(c.mfp_error or 'MFP no está listo; selecciona una cuenta explícita.')

    def reset_roadmap(self, log_event=True):
        self._guard()
        if self.progress.active_pair or self.config.autopilot_enabled:
            raise RuntimeError('No se puede reiniciar con par abierto o controlador encendido.')
        return super().reset_roadmap(log_event)

    def next_day_reset(self):
        if self.config.mode != 'dry_run':
            raise RuntimeError('En live el desbloqueo diario depende exclusivamente del reloj de Nueva York.')
        return super().next_day_reset()

    async def execute_balanced_shot(self, prop_side):
        self._guard()
        if self.progress.active_pair or self.progress.pending_action:
            raise RuntimeError('Ya existe un par o una validación pendiente.')
        if self.config.mode == 'dry_run':
            return await super().execute_balanced_shot(prop_side)
        await self.refresh_connections()
        self._require_connections()
        rules = self.rules_guardian.evaluate(self.config, self.progress, policy=self._last_policy)
        if not rules['allowed']:
            raise RuntimeError(' | '.join(rules['blocks']))
        if await self.mfp.get_open_prop_position(self.config):
            raise RuntimeError('Ya hay una posición MFP en este mercado. No se mezclan operaciones.')
        plan = compute_next_shot(self.config, self.progress, live_prop_price=self.connections.mfp_price)
        if not plan.can_execute:
            raise RuntimeError(plan.blocked_reason)
        if plan.mt5_lots > 0:
            sign = 1 if prop_side == 'buy' else -1
            basis = 0 if self.config.mirror_exact_prices else self.connections.mt5_price - self.connections.mfp_price
            await asyncio.to_thread(self.mt5._open_hedge_order_sync, self.config,
                'sell' if prop_side == 'buy' else 'buy', plan.mt5_lots, plan.stop_pts, 'STX-preflight',
                self.connections.mfp_price + sign * plan.stop_pts + basis,
                self.connections.mfp_price - sign * plan.stop_pts + basis, True)
        client_id = 'stx-' + uuid.uuid4().hex[:20]
        self.journal = {'client_order_id': client_id, 'stage': 'mfp_pending', 'at': utc_now_iso()}
        self._save_state()
        try:
            prop = await self.mfp.open_prop_order(self.config, prop_side, plan.prop_notional_usd,
                                                 plan.stop_pts, client_order_id=client_id)
            self.journal.update(stage='mt5_pending', prop=prop)
            self._save_state()
            await self._open_pair(plan, prop_side, prop, client_id)
        except Exception as exc:
            # A timeout can mean the order filled. Keep the journal; never blindly retry or close unrelated positions.
            self._fail(f'Ejecución detenida. Reconciliar antes de reintentar: {exc}')
            raise RuntimeError(self.fault) from exc
        return self.get_snapshot()

    async def _open_pair(self, plan, prop_side, prop, client_id, manual=False):
        basis = self.connections.mt5_price - float(prop['entry'])
        shift = 0 if self.config.mirror_exact_prices else basis
        actual_risk = abs(float(prop['entry']) - float(prop['sl'])) * float(prop.get('size', 0)) * float(prop.get('contract_size', 1))
        lots = plan.mt5_lots * actual_risk / plan.prop_risk_usd
        out = await self.mt5.open_hedge_order(self.config, 'sell' if prop_side == 'buy' else 'buy',
                    lots, plan.stop_pts, comment=client_id[:28],
                    sl_override=float(prop['tp']) + shift, tp_override=float(prop['sl']) + shift)
        if not out.get('ok') or (lots > 0 and not out.get('ticket')):
            raise RuntimeError('MT5 no confirmó la cobertura.')
        self.progress.active_pair = ActiveHedgePair(
            pair_id=client_id, phase_label=plan.phase_label, shot_number=plan.shot_number,
            prop_symbol=self.config.mfp_symbol, prop_side=prop_side, prop_risk_usd=actual_risk,
            prop_notional_usd=plan.prop_notional_usd, prop_entry_price=prop['entry'],
            prop_sl_price=prop['sl'], prop_tp_price=prop['tp'], prop_order_ref='MANUAL' if manual else prop['ref'],
            prop_position_id=prop['position_id'], prop_size=prop.get('size', 0),
            mt5_symbol=out.get('symbol', self.config.mt5_symbol), mt5_side='sell' if prop_side == 'buy' else 'buy',
            mt5_lots=out.get('volume', lots), mt5_risk_usd=lots * self.config.broker_pt_value * plan.stop_pts,
            mt5_entry_price=out['entry'], mt5_sl_price=out['sl'], mt5_tp_price=out['tp'],
            mt5_ticket=out['ticket'], stop_pts=plan.stop_pts, price_basis_pts=basis)
        self.journal = {}
        self._save_state()
        self._log('success', f'Par confirmado: MFP {prop["position_id"]} / MT5 #{out["ticket"]}')

    async def run_autopilot_tick(self, now_dt=None):
        self.check_daily_reset(now_dt)
        if self.journal or (self.fault and not self.progress.active_pair):
            return
        if self.config.mode == 'dry_run':
            if self.config.operation_mode == 'manual_mirror':
                return  # Manual simulation is driven by the Long/Short controls, never an invented EMA entry.
            return await super().run_autopilot_tick(now_dt)
        pair = self.progress.active_pair
        if pair:
            source = await self.mfp.get_position(self.config, pair.prop_position_id)
            mt5_pnl = await self.mt5.check_ticket_closed_profit(self.config, pair.mt5_ticket) if pair.mt5_ticket else 0
            source_closed = source.get('status') == 'closed'
            if source_closed or mt5_pnl is not None:
                await self.settle_active_pair('manual_close')
            elif abs(float(source['size']) - pair.prop_size) > 1e-9 or source['side'] != ('long' if pair.prop_side == 'buy' else 'short'):
                self._fail('La posición MFP cambió de tamaño o dirección. Requiere reconciliación; cobertura conservada.')
            return
        if not self.config.autopilot_enabled or self.progress.pending_action:
            return
        if time.monotonic() - self._last_auto_action_mono < self.config.autopilot_cooldown_sec:
            return
        self._last_auto_action_mono = time.monotonic()
        await self.refresh_connections()
        self._require_connections()
        if self.config.operation_mode == 'auto_ema20':
            if not str(self._ema_info.get('source', '')).startswith('mt5_') or self._ema_info.get('ema', 0) <= 0:
                raise RuntimeError('EMA MT5 no disponible; no se inventa una señal.')
            await self.execute_balanced_shot(self._ema_info['signal'])
            return
        pos = await self.mfp.get_open_prop_position(self.config)
        if not pos:
            return
        plan = compute_next_shot(self.config, self.progress, live_prop_price=pos['entry'])
        if not plan.can_execute:
            raise RuntimeError(plan.blocked_reason)
        rules = self.rules_guardian.evaluate(self.config, self.progress, policy=self._last_policy)
        if not rules['allowed']:
            raise RuntimeError(' | '.join(rules['blocks']))
        side = pos['side']
        sign = 1 if side == 'buy' else -1
        pos.update(sl=pos['entry'] - sign * plan.stop_pts, tp=pos['entry'] + sign * plan.stop_pts)
        client_id = 'stx-' + uuid.uuid4().hex[:20]
        self.journal = {'client_order_id': client_id, 'stage': 'mirror_mt5_pending', 'prop': pos, 'at': utc_now_iso()}
        self._save_state()
        try:
            await self._open_pair(plan, side, pos, client_id, manual=True)
        except Exception as exc:
            self._fail(f'Cobertura sin confirmar: {exc}')
            raise

    async def settle_active_pair(self, outcome, close_legs=True):
        if self.config.mode == 'dry_run':
            return await super().settle_active_pair(outcome, close_legs)
        pair = self.progress.active_pair
        if pair is None:
            raise RuntimeError('No hay par abierto.')
        if outcome != 'manual_close' or not close_legs:
            raise RuntimeError('En live se usan cierres y resultados confirmados por los brokers.')
        self.config.autopilot_enabled = False
        self._save_state()
        try:
            source = await self.mfp.get_position(self.config, pair.prop_position_id)
            if source.get('status') != 'closed':
                if not await self.mfp.close_position(self.config, pair.prop_position_id, pair.pair_id + '-close'):
                    raise RuntimeError('MFP todavía no confirmó el cierre.')
            if not await self.mt5.close_ticket(self.config, pair.mt5_ticket, pair.mt5_symbol):
                raise RuntimeError('MT5 todavía no confirmó el cierre.')
            source = await self.mfp.get_position(self.config, pair.prop_position_id)
            mt5_pnl = await self.mt5.check_ticket_closed_profit(self.config, pair.mt5_ticket) if pair.mt5_ticket else 0
            if source.get('status') != 'closed' or mt5_pnl is None:
                raise RuntimeError('Esperando confirmación final de ambas patas.')
            prop_pnl = float(source['realized_pnl']) - float(source.get('fees') or 0) + float(source.get('funding') or 0)
            self.progress.history.insert(0, ShotHistoryItem(day_num=self.progress.day_num, phase_label=pair.phase_label,
                shot_number=pair.shot_number, prop_side=pair.prop_side, prop_risk_usd=pair.prop_risk_usd,
                mt5_lots=pair.mt5_lots, mt5_risk_usd=pair.mt5_risk_usd, outcome='manual_close',
                prop_pnl_usd=prop_pnl, mt5_pnl_usd=mt5_pnl,
                pending_after_usd=self.progress.pending_debt_usd - mt5_pnl, note='Resultados confirmados; revisar fase con el estado oficial de la cuenta.'))
            self.progress.phase_pnl_usd += prop_pnl
            self.progress.pending_debt_usd -= mt5_pnl
            self.progress.total_mt5_pnl_usd += mt5_pnl
            self.progress.shot_in_phase += 1
            if prop_pnl < 0:
                self.progress.lost_today_locked = True
                self.progress.locked_on_day_key = self.get_clock_info()['ny_date']
            from backend.perps.models import PendingUserAction
            dd = self.config.account_size_usd * self.config.dd_pct / 100
            target = self.config.account_size_usd * (self.config.eval_target_pct if self.progress.phase == 'exam' else self.config.cycle_target_pct) / 100
            if self.progress.phase_pnl_usd <= -dd:
                self.progress.phase = 'burned'
            elif self.progress.phase_pnl_usd >= target:
                exam = self.progress.phase == 'exam'
                payout = 0 if exam else target * self.config.split_pct / 100
                self.progress.pending_action = PendingUserAction(
                    kind='exam_passed' if exam else 'payout_required',
                    title='Validar cuenta fondeada' if exam else 'Validar retiro',
                    message='Revisa el estado oficial MFP y completa el cambio de cuenta o retiro antes de confirmar.',
                    gross_amount_usd=target, net_payout_usd=payout,
                    next_phase_label='Ciclo 1' if exam else f'Ciclo {self.progress.cycle_index + 1}')
            self.progress.active_pair = None
            self.fault = ''
            self._save_state()
        except Exception as exc:
            self._fail(f'Cierre pendiente: {exc}')
            raise RuntimeError(self.fault) from exc
        return self.get_snapshot()

    async def _autopilot_loop(self):
        while True:
            try:
                async with self.lock:
                    await self.run_autopilot_tick()
                    await self.algorithms.tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._fail(f'Controlador pausado: {exc}')
            await asyncio.sleep(2)

    async def stop_background_loop(self):
        await super().stop_background_loop()
        await self.mfp.disconnect()
        await self.algorithms.close()

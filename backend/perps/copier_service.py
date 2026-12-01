from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from backend.perps.funded_rules_guardian import FundedRulesGuardian
from backend.perps.mfp_api_connector import MFPApiConnector
from backend.perps.models import (
    ActiveHedgePair,
    ConnectionHealth,
    CopierDashboardSnapshot,
    CopierProgress,
    PendingUserAction,
    PlanConfig,
    ShotHistoryItem,
    TradeDirection,
    utc_now_iso,
)
from backend.perps.mt5_connector import MT5Connector
from backend.perps.roadmap_engine import compute_full_roadmap, compute_next_shot


def _get_broker_now(tz_name: str = "America/New_York") -> datetime:
    """Hora actual en la zona horaria oficial de MyFundedPerps (00:00 America/New_York)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(tz_name))
    except Exception as exc:
        raise RuntimeError("Instala tzdata; no se usa un horario fijo para el reset NY.") from exc


class CopierService:
    """Servicio principal del Copiador de Balanza (MyFundedPerps + Exness MT5)."""

    def __init__(
        self,
        state_path: Path,
        mt5_connector: Optional[MT5Connector] = None,
        mfp_connector: Optional[MFPApiConnector] = None,
    ) -> None:
        self._state_path = state_path
        self.mt5 = mt5_connector or MT5Connector()
        self.mfp = mfp_connector or MFPApiConnector()
        self.rules_guardian = FundedRulesGuardian()
        self._last_policy: dict[str, Any] = {}
        self.config: PlanConfig = PlanConfig()
        self.progress: CopierProgress = CopierProgress(
            phase="exam" if self.config.has_eval else "funded_cycle",
            cycle_index=0 if self.config.has_eval else 1,
            pending_debt_usd=self.config.challenge_fee_usd + self.config.spread_pad_usd,
        )
        self.connections: ConnectionHealth = ConnectionHealth()
        self._ema_info: dict[str, Any] = {"price": 26655.0, "ema": 26648.0, "period": 20, "timeframe": "M5", "signal": "buy", "source": "sim_ema"}
        self._events: deque[dict[str, str]] = deque(maxlen=100)
        self._sim_master_price: float = 26655.0
        self._last_auto_action_mono: float = 0.0
        self._mirror_missing_ticks: int = 0
        self._bg_task: Optional[asyncio.Task[None]] = None

        self._load_state()
        if not self.progress.trading_day_key:
            self.progress.trading_day_key = _get_broker_now(self.config.reset_timezone).strftime("%Y-%m-%d")
        self._sync_sim_balances()
        self._log("info", "Copiador Perps listo (Reloj oficial MyFundedPerps: 00:00 New York).")

    def get_clock_info(self, now_dt: Optional[datetime] = None) -> dict[str, Any]:
        now = now_dt or _get_broker_now(self.config.reset_timezone)
        unlock_dt = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(minutes=self.config.reset_buffer_minutes)
        if unlock_dt <= now:
            unlock_dt = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(minutes=self.config.reset_buffer_minutes)
        secs_left = max(0, int((unlock_dt - now).total_seconds()))
        hrs, rem = divmod(secs_left, 3600)
        mins = rem // 60
        return {
            "timezone": self.config.reset_timezone,
            "ny_time_str": now.strftime("%H:%M:%S NY"),
            "ny_date": now.strftime("%Y-%m-%d"),
            "next_reset_countdown": f"{hrs}h {mins:02d}m",
            "autopilot_enabled": self.config.autopilot_enabled,
        }

    def check_daily_reset(self, now_dt: Optional[datetime] = None) -> bool:
        """Desbloquea automáticamente el Escudo DLL cuando pasa 00:00 NY + buffer."""
        now = now_dt or _get_broker_now(self.config.reset_timezone)
        today_key = now.strftime("%Y-%m-%d")
        past_buffer = (now.hour > 0) or (now.minute >= self.config.reset_buffer_minutes)

        if self.progress.lost_today_locked and self.progress.locked_on_day_key and today_key > self.progress.locked_on_day_key and past_buffer:
            self.progress.lost_today_locked = False
            self.progress.locked_on_day_key = ""
            self.progress.day_num += 1
            self.progress.trading_day_key = today_key
            self._save_state()
            self._log(
                "success",
                f"🕛 Reset diario oficial NY ({today_key} 00:{self.config.reset_buffer_minutes:02d} NY): "
                f"Escudo DLL desbloqueado automáticamente (Día #{self.progress.day_num}).",
            )
            return True

        if not self.progress.trading_day_key:
            self.progress.trading_day_key = today_key
        return False

    def start_background_loop(self) -> None:
        if self._bg_task is None or self._bg_task.done():
            self._bg_task = asyncio.create_task(self._autopilot_loop())

    async def stop_background_loop(self) -> None:
        if self._bg_task and not self._bg_task.done():
            self._bg_task.cancel()
            try:
                await self._bg_task
            except asyncio.CancelledError:
                pass
        self._bg_task = None

    async def _autopilot_loop(self) -> None:
        while True:
            try:
                await self.run_autopilot_tick()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self._log("error", f"Autopilot error: {exc}")
            # Polling ultrarrápido (250 ms) en modos con MT5 real (Live o Híbrido)
            await asyncio.sleep(0.25 if self.config.mode in ("live", "hybrid_mt5_live") else 1.0)

    async def toggle_autopilot(self, enabled: bool) -> CopierDashboardSnapshot:
        self.config.autopilot_enabled = enabled
        self._save_state()
        self._log(
            "success" if enabled else "warning",
            "🤖 Piloto Automático VPS ACTIVADO (respetará DLL NY y pausará con pop-up al tocar retiro)."
            if enabled
            else "⏸ Piloto Automático VPS DESACTIVADO (modo manual 1-clic).",
        )
        return self.get_snapshot()

    async def confirm_pending_action(self) -> CopierDashboardSnapshot:
        """El usuario valida en el Pop-Up que ya solicitó el retiro o cambió a cuenta Fondeada."""
        action = self.progress.pending_action
        if action is None:
            return self.get_snapshot()

        if action.kind == "exam_passed":
            self.progress.phase = "funded_cycle"
            self.progress.cycle_index = 1
            self.progress.shot_in_phase = 0
            self.progress.phase_pnl_usd = 0.0
            self.progress.day_num += 1
            self.progress.lost_today_locked = False
            self.progress.pending_action = None
            self._log("success", "✅ Cuenta Fondeada confirmada por el usuario → Iniciando Ciclo 1.")
        elif action.kind == "payout_required":
            self.progress.total_payouts_usd = round(self.progress.total_payouts_usd + action.net_payout_usd, 2)
            self.progress.pending_debt_usd = round(self.progress.pending_debt_usd - action.net_payout_usd, 2)
            self.progress.cycle_index += 1
            self.progress.shot_in_phase = 0
            self.progress.phase_pnl_usd = 0.0
            self.progress.day_num += 1
            self.progress.lost_today_locked = False
            self.progress.pending_action = None
            if self.progress.pending_debt_usd <= 0.01:
                self.progress.phase = "free_risk"
                self._log(
                    "success",
                    f"🚩 Retiro +${action.net_payout_usd:.2f} confirmado → ¡FREE RISK ALCANZADO! "
                    f"Ganancia libre: +${-self.progress.pending_debt_usd:.2f}",
                )
            else:
                self._log(
                    "success",
                    f"✅ Retiro +${action.net_payout_usd:.2f} confirmado → Continuando al Ciclo {self.progress.cycle_index} "
                    f"(te falta: ${self.progress.pending_debt_usd:.2f}).",
                )

        self._sync_sim_balances()
        self._save_state()
        return self.get_snapshot()

    async def run_autopilot_tick(self, now_dt: Optional[datetime] = None) -> None:
        if self.config.mode != 'dry_run':
            raise RuntimeError('La ejecución live requiere SafeCopierService.')
        """Un ciclo del Piloto Automático VPS: reset NY -> detectar cierres -> disparar siguiente tiro."""
        self.check_daily_reset(now_dt=now_dt)

        # Actualizar EMA 20 en cada tick
        self._ema_info = await self.mt5.get_ema_signal(self.config)

        # Si hay un Pop-Up pendiente (retiro o cambio a fondeada), NUNCA operar hasta que el usuario valide
        if self.progress.pending_action is not None:
            return

        # MODO COPIADOR MANUAL: solo actúa si el Copiador está ENCENDIDO (autopilot_enabled=True)
        if self.config.operation_mode == "manual_mirror" and self.config.mode == "live":
            if not self.config.autopilot_enabled:
                self._mirror_missing_ticks = 0
                return
            mfp_pos = await self.mfp.get_open_prop_position(self.config)
            if self.progress.active_pair is None and mfp_pos is not None:
                self._mirror_missing_ticks = 0
                plan = compute_next_shot(self.config, self.progress, live_prop_price=mfp_pos["entry"] or 26650.0)
                if plan.can_execute:
                    prop_side: TradeDirection = mfp_pos["side"]
                    mt5_side: TradeDirection = "sell" if prop_side == "buy" else "buy"
                    entry = float(mfp_pos["entry"] or self.connections.mfp_price or 26650.0)
                    prop_tp = round(entry + plan.stop_pts if prop_side == "buy" else entry - plan.stop_pts, 1)
                    prop_sl = round(entry - plan.stop_pts if prop_side == "buy" else entry + plan.stop_pts, 1)
                    mt5_res = await self.mt5.open_hedge_order(
                        self.config,
                        side=mt5_side,
                        lots=plan.mt5_lots,
                        stop_pts=plan.stop_pts,
                        comment=f"Mirror_{plan.phase_label}_T{plan.shot_number}",
                        sl_override=prop_tp if self.config.mirror_exact_prices else None,
                        tp_override=prop_sl if self.config.mirror_exact_prices else None,
                    )
                    self.progress.active_pair = ActiveHedgePair(
                        pair_id=f"MIR-{uuid.uuid4().hex[:6].upper()}",
                        phase_label=plan.phase_label,
                        shot_number=plan.shot_number,
                        prop_symbol=self.config.mfp_symbol,
                        prop_side=prop_side,
                        prop_risk_usd=plan.prop_risk_usd,
                        prop_notional_usd=float(mfp_pos.get("notional_usd", plan.prop_notional_usd)),
                        prop_entry_price=entry,
                        prop_sl_price=prop_sl,
                        prop_tp_price=prop_tp,
                        prop_order_ref="MANUAL-MFP",
                        mt5_symbol=str(mt5_res.get("symbol", self.config.mt5_symbol)),
                        mt5_side=mt5_side,
                        mt5_lots=plan.mt5_lots,
                        mt5_risk_usd=plan.mt5_risk_usd,
                        mt5_entry_price=float(mt5_res.get("entry", entry)),
                        mt5_sl_price=float(mt5_res.get("sl", prop_tp)),
                        mt5_tp_price=float(mt5_res.get("tp", prop_sl)),
                        mt5_ticket=int(mt5_res.get("ticket", 0)),
                        stop_pts=plan.stop_pts,
                    )
                    self._save_state()
                    self._log(
                        "success",
                        f"🪞 COPIADOR MANUAL: Detectada entrada {prop_side.upper()} en MFP → "
                        f"abierta cobertura {mt5_side.upper()} {plan.mt5_lots:.2f} lotes en Exness MT5.",
                    )
            elif self.progress.active_pair is not None:
                pair = self.progress.active_pair
                # Solo auto-cerrar por ausencia en DOM si el par nació de MANUAL-MFP y falta 3 ticks seguidos (~0.8s)
                if pair.prop_order_ref == "MANUAL-MFP":
                    if mfp_pos is None:
                        self._mirror_missing_ticks += 1
                        if self._mirror_missing_ticks >= 3:
                            self._mirror_missing_ticks = 0
                            await self.mt5.close_ticket(self.config, pair.mt5_ticket, pair.mt5_symbol)
                            closed_pnl = await self.mt5.check_ticket_closed_profit(self.config, pair.mt5_ticket)
                            threshold = max(2.0, pair.mt5_risk_usd * 0.50)
                            if closed_pnl is not None and closed_pnl >= threshold:
                                outcome: Literal["prop_win", "prop_loss", "manual_close"] = "prop_loss"
                            elif closed_pnl is not None and closed_pnl <= -threshold:
                                outcome = "prop_win"
                            else:
                                outcome = "manual_close"
                            await self.settle_active_pair(outcome, close_legs=False)
                    else:
                        self._mirror_missing_ticks = 0
            return

        # Si hay un par abierto con MT5 real (Live o Híbrido Tiempo Real), detectar cierre real por SL/TP en MT5
        if self.progress.active_pair is not None:
            pair = self.progress.active_pair
            if self.config.mode in ("live", "hybrid_mt5_live") and pair.mt5_ticket > 0:
                closed_pnl = await self.mt5.check_ticket_closed_profit(self.config, pair.mt5_ticket)
                if closed_pnl is not None:
                    threshold = max(2.0, pair.mt5_risk_usd * 0.50)
                    if closed_pnl >= threshold:
                        outcome2: Literal["prop_win", "prop_loss", "manual_close"] = "prop_loss"
                    elif closed_pnl <= -threshold:
                        outcome2 = "prop_win"
                    else:
                        outcome2 = "manual_close"
                    self._log(
                        "info",
                        f"🤖 Cierre detectado en MT5 (#{pair.mt5_ticket}, PnL ${closed_pnl:+.2f}) → Liquidando como {outcome2}.",
                    )
                    await self.settle_active_pair(outcome2, close_legs=False)
            return

        if not self.config.autopilot_enabled:
            return

        if (time.monotonic() - self._last_auto_action_mono) < self.config.autopilot_cooldown_sec:
            return

        plan = compute_next_shot(
            self.config,
            self.progress,
            live_prop_price=self.connections.mfp_price or self.connections.mt5_price or 26650.0,
        )
        if not plan.can_execute:
            return

        if self.config.autopilot_side_mode == "ema20" or self.config.operation_mode == "auto_ema20":
            side: TradeDirection = "buy" if self._ema_info.get("signal") == "buy" else "sell"
        elif self.config.autopilot_side_mode in ("buy", "sell"):
            side = self.config.autopilot_side_mode
        else:
            side = "buy" if (len(self.progress.history) % 2 == 0) else "sell"

        self._last_auto_action_mono = time.monotonic()
        await self.execute_balanced_shot(side)

    def _sync_sim_balances(self) -> None:
        if self.config.mode == "live":
            return
        rm = compute_full_roadmap(self.config)
        # Balance simulado de MyFundedPerps: capital inicial + PnL de la fase actual
        mfp_bal = round(self.config.account_size_usd + self.progress.phase_pnl_usd, 2)
        if self.config.mode == "hybrid_mt5_live":
            live_px = self.connections.mt5_price or self.connections.mfp_price or self._sim_master_price
            self.mfp.sync_sim_state(live_px, mfp_bal)
            self.connections.mfp_balance = mfp_bal
            self.connections.mfp_equity = mfp_bal
            return
        # Dry-Run completo: simula ambos lados
        mt5_start = max(10.0, float(rm.get("broker_deposit_usd", 196.0)))
        mt5_bal = round(mt5_start + self.progress.total_mt5_pnl_usd, 2)
        self.mfp.sync_sim_state(self._sim_master_price, mfp_bal)
        self.mt5.sync_sim_state(self._sim_master_price, mt5_bal)
        self.connections.mfp_balance = mfp_bal
        self.connections.mfp_equity = mfp_bal
        self.connections.mt5_balance = mt5_bal
        self.connections.mt5_equity = mt5_bal
        self.connections.mfp_price = self._sim_master_price
        self.connections.mt5_price = self._sim_master_price
        self.connections.mfp_connected = True
        self.connections.mfp_account = 'MyFundedPerps · Simulador'
        self.connections.mt5_account = 'MT5 · Simulador'
        self.connections.mfp_ready_live = True
        self.connections.mt5_connected = True
        self.connections.mt5_symbol_resolved = self.config.mt5_symbol
        self.connections.mfp_symbol = self.config.mfp_symbol

    def _log(self, level: str, message: str) -> None:
        self._events.appendleft({"timestamp": utc_now_iso(), "level": level, "message": message})

    def _load_state(self) -> None:
        if self._state_path.exists():
            try:
                raw = json.loads(self._state_path.read_text(encoding="utf-8"))
                if "config" in raw:
                    self.config = PlanConfig.model_validate(raw["config"])
                if "progress" in raw:
                    self.progress = CopierProgress.model_validate(raw["progress"])
                return
            except Exception:
                pass
        self._save_state()

    def _save_state(self) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "config": self.config.model_dump(),
            "progress": self.progress.model_dump(),
        }
        self._state_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    async def refresh_connections(self) -> ConnectionHealth:
        if self.config.mode == "dry_run":
            import random
            self._sim_master_price = round(self._sim_master_price + random.uniform(-3.0, 3.0), 1)
            self._sync_sim_balances()
        mt5_res = await self.mt5.check_health(self.config)
        mfp_res = await self.mfp.check_health(self.config)
        self._last_policy = mfp_res.get("policy") if isinstance(mfp_res.get("policy"), dict) else {}
        if mfp_res.get("market_max_leverage"):
            self.config.prop_max_leverage = min(self.config.prop_max_leverage, int(mfp_res["market_max_leverage"]))
        if mt5_res.get("contract_size"):
            self.config.broker_pt_value = float(mt5_res["contract_size"])
        self.connections = ConnectionHealth(
            mt5_connected=bool(mt5_res.get("connected")),
            mt5_account=str(mt5_res.get("account", "Desconectado")),
            mt5_balance=float(mt5_res.get("balance", 0.0)),
            mt5_equity=float(mt5_res.get("equity", 0.0)),
            mt5_symbol_resolved=str(mt5_res.get("symbol_resolved", "")),
            mt5_price=float(mt5_res.get("price", 0.0)),
            mt5_error=str(mt5_res.get("error", "")),
            mfp_connected=bool(mfp_res.get("connected")),
            mfp_account=str(mfp_res.get("account", "Desconectado")),
            mfp_account_id=str(mfp_res.get("account_id", "")),
            mfp_accounts=list(mfp_res.get("accounts") or []),
            mfp_balance=float(mfp_res.get("balance", 0.0)),
            mfp_equity=float(mfp_res.get("equity", 0.0)),
            mfp_symbol=str(mfp_res.get("symbol", self.config.mfp_symbol)),
            mfp_price=float(mfp_res.get("price", 0.0)),
            mfp_ready_live=bool(mfp_res.get("ready_live")),
            mfp_error=str(mfp_res.get("error", "")),
        )
        self._ema_info = await self.mt5.get_ema_signal(self.config)
        return self.connections

    async def update_config(self, new_cfg: PlanConfig, reset_progress: bool = False) -> CopierDashboardSnapshot:
        if self.progress.active_pair is not None:
            # Si venimos de Dry-Run (par simulado) y el usuario cambia a Live (o viceversa), limpiamos el par simulado automáticamente
            if self.config.mode == "dry_run" and new_cfg.mode == "live":
                self.progress.active_pair = None
                self._log("info", "Par simulado descartado automáticamente al pasar a modo LIVE REAL.")
            elif self.config.mode == "live":
                raise ValueError("Cierra o liquida el par LIVE abierto antes de cambiar la configuración.")
        self.config = new_cfg
        if reset_progress or (self.progress.shot_in_phase == 0 and self.progress.day_num == 1 and not self.progress.history):
            self.reset_roadmap(log_event=False)
        self._save_state()
        self._log("info", f"Plan actualizado: {new_cfg.account_name} (modo={new_cfg.mode}).")
        await self.refresh_connections()
        return self.get_snapshot()

    def reset_roadmap(self, log_event: bool = True) -> CopierDashboardSnapshot:
        fee_total = round(self.config.challenge_fee_usd + self.config.spread_pad_usd, 2)
        self.progress = CopierProgress(
            day_num=1,
            phase="exam" if self.config.has_eval else "funded_cycle",
            cycle_index=0 if self.config.has_eval else 1,
            shot_in_phase=0,
            phase_pnl_usd=0.0,
            pending_debt_usd=fee_total,
            total_mt5_pnl_usd=0.0,
            total_payouts_usd=0.0,
            lost_today_locked=False,
            active_pair=None,
            history=[],
        )
        self._save_state()
        if log_event:
            self._log("warning", f"Roadmap reiniciado desde Día 1 (pendiente inicial: ${fee_total:.2f}).")
        return self.get_snapshot()

    def next_day_reset(self) -> CopierDashboardSnapshot:
        self.progress.day_num += 1
        self.progress.lost_today_locked = False
        self._save_state()
        self._log("info", f"Nuevo Día #{self.progress.day_num}: Escudo DLL desbloqueado.")
        return self.get_snapshot()

    async def execute_balanced_shot(self, prop_side: TradeDirection) -> CopierDashboardSnapshot:
        if self.config.mode != 'dry_run':
            raise RuntimeError('La ejecución live requiere SafeCopierService.')
        await self.refresh_connections()
        live_price = self.connections.mfp_price or self.connections.mt5_price or 26650.0
        plan = compute_next_shot(self.config, self.progress, live_prop_price=live_price)

        if not plan.can_execute:
            raise RuntimeError(plan.blocked_reason)

        # Verificar Reglas de Cuenta Fondeada (Noticias, Cierre Fin de Semana, Policy) en modo Live
        if self.config.mode == "live":
            rules_eval = self.rules_guardian.evaluate(self.config, self.progress, policy=self._last_policy)
            if not rules_eval["allowed"]:
                raise RuntimeError("Regla MyFundedPerps: " + " | ".join(rules_eval["blocks"]))

        if self.config.mode in ("live", "hybrid_mt5_live"):
            if self.config.mode == "live" and (not self.connections.mfp_connected or not self.connections.mfp_ready_live):
                raise RuntimeError(
                    "MyFundedPerps API no está lista: " + (self.connections.mfp_error or "verifica tu API Key y cuenta activa.")
                )
            if plan.mt5_lots > 0 and not self.connections.mt5_connected:
                raise RuntimeError("Exness MT5 no está conectado: " + (self.connections.mt5_error or "abre MT5."))
            # Candado #3: Verificar capital real suficiente en Exness MT5 antes de disparar
            if plan.mt5_lots > 0 and self.connections.mt5_equity < (plan.mt5_risk_usd * 1.25):
                raise RuntimeError(
                    f"CANDADO CAPITAL MT5: Tu equity en Exness (${self.connections.mt5_equity:.2f}) es insuficiente "
                    f"para cubrir este tiro (${plan.mt5_risk_usd:.2f} + 25% margen mínimo)."
                )

        t0 = time.perf_counter()
        mt5_side: TradeDirection = "sell" if prop_side == "buy" else "buy"

        # Pre-calcular niveles espejo exactos sobre precio live para disparar AMBAS patas en paralelo (latencia mínima)
        est_prop_tp = round(live_price + plan.stop_pts if prop_side == "buy" else live_price - plan.stop_pts, 1)
        est_prop_sl = round(live_price - plan.stop_pts if prop_side == "buy" else live_price + plan.stop_pts, 1)
        basis_pts = round((self.connections.mt5_price - live_price), 2) if self.connections.mt5_price > 0 else 0.0
        target_mt5_sl = est_prop_tp if self.config.mirror_exact_prices else round(est_prop_tp + basis_pts, 1)
        target_mt5_tp = est_prop_sl if self.config.mirror_exact_prices else round(est_prop_sl + basis_pts, 1)

        # Ejecutar MyFundedPerps + Exness MT5 SIMULTÁNEAMENTE con asyncio.gather
        mfp_coro = self.mfp.open_prop_order(
            self.config,
            side=prop_side,
            notional_usd=plan.prop_notional_usd,
            stop_pts=plan.stop_pts,
        )
        mt5_coro = self.mt5.open_hedge_order(
            self.config,
            side=mt5_side,
            lots=plan.mt5_lots,
            stop_pts=plan.stop_pts,
            comment=f"Balanza_{plan.phase_label}_T{plan.shot_number}",
            sl_override=target_mt5_sl,
            tp_override=target_mt5_tp,
        )
        mfp_out, mt5_out = await asyncio.gather(mfp_coro, mt5_coro, return_exceptions=True)

        if isinstance(mfp_out, Exception) and not isinstance(mt5_out, Exception):
            # Rollback MT5 si MFP falló
            if int(mt5_out.get("ticket", 0)) > 0:
                await self.mt5.close_ticket(self.config, int(mt5_out["ticket"]), str(mt5_out.get("symbol", self.config.mt5_symbol)))
            raise RuntimeError(f"Error en pata MyFundedPerps (MT5 cerrado por rollback): {mfp_out}") from mfp_out
        if isinstance(mt5_out, Exception) and not isinstance(mfp_out, Exception):
            await self.mfp.close_all_positions(self.config)
            raise RuntimeError(f"Error en pata MT5 (MFP cerrado por rollback): {mt5_out}") from mt5_out
        if isinstance(mfp_out, Exception):
            raise RuntimeError(f"Error en ambas patas: MFP={mfp_out} | MT5={mt5_out}") from mfp_out

        mfp_res = mfp_out
        mt5_res = mt5_out
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        prop_entry = float(mfp_res.get("entry", live_price))
        prop_sl = float(mfp_res.get("sl", est_prop_sl))
        prop_tp = float(mfp_res.get("tp", est_prop_tp))
        mt5_sl_final = float(mt5_res.get("sl", 0.0))
        mt5_tp_final = float(mt5_res.get("tp", 0.0))
        mirror_ok = (
            plan.mt5_lots == 0
            or (abs(mt5_sl_final - prop_tp) <= 0.5 and abs(mt5_tp_final - prop_sl) <= 0.5)
        )

        pair = ActiveHedgePair(
            pair_id=f"PAIR-{uuid.uuid4().hex[:6].upper()}",
            phase_label=plan.phase_label,
            shot_number=plan.shot_number,
            prop_symbol=self.config.mfp_symbol,
            prop_side=prop_side,
            prop_risk_usd=plan.prop_risk_usd,
            prop_notional_usd=plan.prop_notional_usd,
            prop_entry_price=prop_entry,
            prop_sl_price=prop_sl,
            prop_tp_price=prop_tp,
            prop_order_ref=str(mfp_res.get("ref", "")),
            mt5_symbol=str(mt5_res.get("symbol", self.config.mt5_symbol)),
            mt5_side=mt5_side,
            mt5_lots=plan.mt5_lots,
            mt5_risk_usd=plan.mt5_risk_usd,
            mt5_entry_price=float(mt5_res.get("entry", prop_entry)),
            mt5_sl_price=mt5_sl_final,
            mt5_tp_price=mt5_tp_final,
            mt5_ticket=int(mt5_res.get("ticket", 0)),
            stop_pts=plan.stop_pts,
            price_basis_pts=basis_pts,
            mirror_synced=mirror_ok,
        )
        self.progress.active_pair = pair
        self._save_state()

        mt5_msg = (
            f"Exness MT5 {mt5_side.upper()} {plan.mt5_lots:.2f} lotes (${plan.mt5_risk_usd:.2f})"
            if plan.mt5_lots > 0
            else "Sin cobertura MT5 (FREE RISK 0%)"
        )
        self._log(
            "success",
            f"⚡ TIRO EJECUTADO en {elapsed_ms} ms [{plan.phase_label} T{plan.shot_number}]: "
            f"Prop {prop_side.upper()} ${plan.prop_risk_usd:.0f} ({self.config.mfp_symbol}) ⇄ {mt5_msg}",
        )
        return self.get_snapshot()

    async def settle_active_pair(
        self,
        outcome: Literal["prop_win", "prop_loss", "manual_close"],
        close_legs: bool = True,
    ) -> CopierDashboardSnapshot:
        if self.config.mode != 'dry_run':
            raise RuntimeError('La liquidación live requiere resultados confirmados.')
        pair = self.progress.active_pair
        if pair is None:
            raise RuntimeError("No hay ningún par de cobertura abierto.")

        if close_legs:
            if pair.mt5_ticket > 0:
                await self.mt5.close_ticket(self.config, pair.mt5_ticket, pair.mt5_symbol)
            await self.mfp.close_all_positions(self.config)

        if outcome == "prop_win":
            prop_pnl = pair.prop_risk_usd
            mt5_pnl = -pair.mt5_risk_usd
            note = "TP alcanzado en Prop / SL en MT5"
        elif outcome == "prop_loss":
            prop_pnl = -pair.prop_risk_usd
            mt5_pnl = pair.mt5_risk_usd
            note = "SL en Prop / TP cobrado en MT5"
        else:
            prop_pnl = 0.0
            mt5_pnl = 0.0
            note = "Cierre manual sincronizado (sin cambio de fase)"

        self.progress.active_pair = None
        if outcome != "manual_close":
            self.progress.shot_in_phase += 1
            self.progress.phase_pnl_usd = round(self.progress.phase_pnl_usd + prop_pnl, 2)
            self.progress.pending_debt_usd = round(self.progress.pending_debt_usd - mt5_pnl, 2)
            self.progress.total_mt5_pnl_usd = round(self.progress.total_mt5_pnl_usd + mt5_pnl, 2)

            dd_usd = self.config.account_size_usd * (self.config.dd_pct / 100.0)
            eval_target = self.config.account_size_usd * (self.config.eval_target_pct / 100.0)
            cycle_target = self.config.account_size_usd * (self.config.cycle_target_pct / 100.0)
            payout_net = round(cycle_target * (self.config.split_pct / 100.0), 2)

            # Activar Escudo DLL si perdió y quedó negativo en la fase
            if outcome == "prop_loss" and self.progress.phase_pnl_usd < 0 and self.config.dll_pct > 0:
                self.progress.lost_today_locked = True
                self.progress.locked_on_day_key = _get_broker_now(self.config.reset_timezone).strftime("%Y-%m-%d")
                note += " · 🛡️ Escudo DLL activado (espera 00:00 NY)"

            # Evaluar transiciones de fase (Quemada / Pop-up Aprobada / Pop-up Retiro)
            if self.progress.phase_pnl_usd <= -dd_usd + 0.01:
                self.progress.phase = "burned"
                self.config.autopilot_enabled = False
                net_final = round(-self.progress.pending_debt_usd, 2)
                note = f"Cuenta QUEMADA · Resultado neto global: ${net_final:+.2f}"
                self._log("warning", note)
            elif self.progress.phase == "exam" and self.progress.phase_pnl_usd >= eval_target - 0.01:
                self.progress.pending_action = PendingUserAction(
                    kind="exam_passed",
                    title="🎉 ¡EXAMEN APROBADO!",
                    message=(
                        f"Alcanzaste la meta de evaluación (+${eval_target:.0f}). "
                        "Activa y selecciona tu nueva cuenta Fondeada en MyFundedPerps, luego pulsa confirmar para iniciar el Ciclo 1."
                    ),
                    gross_amount_usd=eval_target,
                    net_payout_usd=0.0,
                    next_phase_label="Ciclo 1 (Fondeada)",
                )
                note = f"🎉 EXAMEN APROBADO → Esperando confirmación para pasar a Ciclo 1"
                self._log("success", note)
            elif self.progress.phase in ("funded_cycle", "free_risk") and self.progress.phase_pnl_usd >= cycle_target - 0.01:
                will_be_free = (self.progress.pending_debt_usd - payout_net) <= 0.01
                self.progress.pending_action = PendingUserAction(
                    kind="payout_required",
                    title="💰 ¡META DE RETIRO ALCANZADA!",
                    message=(
                        f"Completaste el {self.progress.phase_pnl_usd:+.0f} USD del Ciclo {self.progress.cycle_index}. "
                        f"Solicita tu retiro en MyFundedPerps de ${cycle_target:.2f} bruto (${payout_net:.2f} netos al {self.config.split_pct:.0f}%). "
                        "El Copiador queda en PAUSA hasta que valides que ya retiraste y tu cuenta volvió al balance inicial."
                    ),
                    gross_amount_usd=cycle_target,
                    net_payout_usd=payout_net,
                    next_phase_label="FREE RISK 🚩" if will_be_free else f"Ciclo {self.progress.cycle_index + 1}",
                )
                note = f"💰 META ALCANZADA → Solicita retiro de ${payout_net:.0f} netos y valida en el Pop-Up"
                self._log("success", note)

        self.progress.history.insert(
            0,
            ShotHistoryItem(
                day_num=self.progress.day_num,
                phase_label=pair.phase_label,
                shot_number=pair.shot_number,
                prop_side=pair.prop_side,
                prop_risk_usd=pair.prop_risk_usd,
                mt5_lots=pair.mt5_lots,
                mt5_risk_usd=pair.mt5_risk_usd,
                outcome=outcome,
                prop_pnl_usd=prop_pnl,
                mt5_pnl_usd=mt5_pnl,
                pending_after_usd=self.progress.pending_debt_usd,
                note=note,
            ),
        )
        self._save_state()
        self._sync_sim_balances()
        return self.get_snapshot()

    def get_snapshot(self) -> CopierDashboardSnapshot:
        live_price = self.connections.mfp_price or self.connections.mt5_price or 26650.0
        roadmap = compute_full_roadmap(self.config)
        next_shot = compute_next_shot(self.config, self.progress, live_prop_price=live_price)
        rules_eval = self.rules_guardian.evaluate(self.config, self.progress, policy=self._last_policy)
        if self.progress.pending_action is not None:
            next_shot.can_execute = False
            next_shot.blocked_reason = f"PAUSA DE VALIDACIÓN: {self.progress.pending_action.title}"
        elif self.config.mode == "live" and not rules_eval["allowed"]:
            next_shot.can_execute = False
            next_shot.blocked_reason = rules_eval["blocks"][0]
        return CopierDashboardSnapshot(
            config=self.config,
            progress=self.progress,
            next_shot=next_shot,
            roadmap=roadmap,
            connections=self.connections,
            clock=self.get_clock_info(),
            ema_info=self._ema_info,
            funded_rules=rules_eval,
            events=list(self._events)[:50],
        )

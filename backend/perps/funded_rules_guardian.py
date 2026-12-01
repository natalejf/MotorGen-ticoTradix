from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from backend.perps.models import CopierProgress, PlanConfig

INDEX_FX_SYMBOLS = {"NAS100", "XYZ100", "SP500", "QQQ", "SOXL", "JP225", "EURUSD", "GBPUSD", "USDJPY"}


def get_ny_now(now_dt: Optional[datetime] = None) -> datetime:
    if now_dt is not None:
        return now_dt
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/New_York"))
    except Exception as exc:
        raise RuntimeError("Instala tzdata para aplicar correctamente el horario NY y DST.") from exc


class FundedRulesGuardian:
    """
    Guardián de Reglas Oficiales de MyFundedPerps (especialmente para cuentas Fondeadas):
    1. Ventana de noticias de alto impacto (10 min antes → 2 min después, solo Fondeadas).
    2. Cierre de fin de semana en índices/FX (bloquea desde viernes 16:35 NY hasta domingo 18:05 NY).
    3. Alerta de inactividad (7 días Fondeada / 30 días Evaluación).
    4. Trading Policy del servidor (lockout, payout pendiente, halts).
    """

    def evaluate(
        self,
        cfg: PlanConfig,
        progress: CopierProgress,
        policy: Optional[dict[str, Any]] = None,
        now_dt: Optional[datetime] = None,
    ) -> dict[str, Any]:
        now = get_ny_now(now_dt)
        sym = cfg.mfp_symbol.upper().replace("-USD", "").replace("-PERP", "")
        is_funded = progress.phase in ("funded_cycle", "free_risk")
        is_index_or_fx = sym in INDEX_FX_SYMBOLS

        blocks: list[str] = []
        warnings: list[str] = []

        # 1. Regla de Cierre de Fin de Semana (solo índices/FX; BTC/ETH operan 24/7)
        if cfg.enforce_weekend_rule and is_index_or_fx:
            wd = now.weekday()  # 0=Lun .. 4=Vie, 5=Sab, 6=Dom
            mins_of_day = now.hour * 60 + now.minute
            # Viernes >= 16:35 NY (25 min antes cierre 17:00 NY; MFP cierra forzado 15 min antes)
            if wd == 4 and mins_of_day >= (16 * 60 + 35):
                blocks.append(
                    f"Cierre de fin de semana en {sym} (Viernes ≥16:35 NY). "
                    "MyFundedPerps cierra posiciones de índices 15 min antes del cierre semanal."
                )
            elif wd == 5:
                blocks.append(f"Mercado cerrado (Sábado) para {sym}. Opera BTC/ETH 24/7 o espera al Domingo 18:05 NY.")
            elif wd == 6 and mins_of_day < (18 * 60 + 5):
                blocks.append(f"Mercado cerrado (Domingo antes de 18:05 NY) para {sym}.")

        # 2. Regla de Noticias de Alto Impacto (10 min antes a 2 min después — aplica en Fondeadas)
        if cfg.enforce_news_rule and is_funded and cfg.news_blackout_times_ny:
            today_str = now.strftime("%Y-%m-%d")
            for raw_item in cfg.news_blackout_times_ny:
                item = raw_item.strip()
                if not item:
                    continue
                # Acepta "HH:MM" (hoy NY) o "YYYY-MM-DD HH:MM"
                try:
                    if len(item) == 5 and ":" in item:
                        hh, mm = map(int, item.split(":"))
                        ev_dt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
                    elif " " in item:
                        d_part, t_part = item.split(" ", 1)
                        if d_part != today_str:
                            continue
                        hh, mm = map(int, t_part.split(":"))
                        ev_dt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
                    else:
                        continue
                except ValueError:
                    continue

                diff_min = (ev_dt - now).total_seconds() / 60.0
                # Bloqueo estricto: desde 10 min antes (diff_min <= 10) hasta 2 min después (diff_min >= -2)
                if -2.0 <= diff_min <= 10.0:
                    blocks.append(
                        f"⛔ VENTANA DE NOTICIA ALTO IMPACTO ({item} NY): "
                        "En Fondeada no se permite abrir exposición de 10m antes a 2m después."
                    )
                elif 10.0 < diff_min <= 25.0:
                    warnings.append(f"Noticia de alto impacto próxima ({item} NY, en {int(diff_min)} min).")

        # 3. Regla de Inactividad (7 días Fondeada / 30 días Evaluación)
        if progress.history:
            try:
                last_ts = datetime.fromisoformat(progress.history[0].timestamp.replace("Z", "+00:00"))
                days_inactive = (now.astimezone(timezone.utc) - last_ts.astimezone(timezone.utc)).days
                limit_days = 7 if is_funded else 30
                warn_at = 5 if is_funded else 25
                if days_inactive >= warn_at:
                    warnings.append(
                        f"Alerta de inactividad: llevas {days_inactive} día(s) sin operar "
                        f"(límite {'Fondeada: 7 días' if is_funded else 'Evaluación: 30 días'})."
                    )
            except Exception:
                pass

        # 4. Trading Policy oficial del servidor MFP (si está disponible)
        if isinstance(policy, dict) and policy:
            if any(policy.get(k) for k in ('manual_trading_blocked', 'opening_exposure_restricted', 'payout_pending', 'copy_follower_locked', 'copy_scope_blocked')):
                blocks.append('La política oficial MFP restringe nuevas operaciones en esta cuenta.')
            if (policy.get('restriction') or {}).get('restriction') in ('reduce_only', 'blocked'):
                blocks.append('MFP permite únicamente reducir exposición o tiene la cuenta bloqueada.')
            if (policy.get('trading_halt') or {}).get('platform') or (policy.get('trading_halt') or {}).get('categories'):
                blocks.append('La política oficial MFP reporta una pausa de trading.')
            if policy.get("trader_lockout_active") or policy.get("lockout_active"):
                blocks.append("Trader Lockout activo en tu cuenta de MyFundedPerps.")
            if policy.get("pending_payout") or policy.get("payout_lock"):
                blocks.append("Retiro pendiente en revisión: MyFundedPerps bloquea órdenes hasta aprobarlo.")
            if policy.get("trading_halted") or policy.get("is_halted"):
                blocks.append("Cuenta temporalmente pausada/halted por el servidor de MyFundedPerps.")

        return {
            "allowed": len(blocks) == 0,
            "is_funded_account": is_funded,
            "blocks": blocks,
            "warnings": warnings,
            "summary": blocks[0] if blocks else (warnings[0] if warnings else "✅ Todas las reglas de Fondeada OK"),
        }

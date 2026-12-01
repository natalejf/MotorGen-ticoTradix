from __future__ import annotations

import math
from typing import Any

from backend.perps.models import CopierProgress, NextShotPlan, PlanConfig


def compute_base_shot(dd_usd: float, dll_usd: float, dll_pct: float) -> float:
    """Calcula el tiro base RR 1:1 respetando el DLL para aprovechar el 100% del DD."""
    if dll_pct > 0 and dll_usd < dd_usd:
        n_lives = math.ceil(dd_usd / dll_usd)
        if dd_usd / n_lives >= dll_usd * 0.96:
            n_lives += 1
        return round(dd_usd / n_lives, 2)
    if dd_usd >= 200:
        return round(dd_usd / 2.0, 2)
    return round(dd_usd, 2)


def compute_full_roadmap(cfg: PlanConfig) -> dict[str, Any]:
    """Replica exacta del motor matemático de Calculadora de Balanza Perps (MFP)."""
    size = cfg.account_size_usd
    fee = cfg.challenge_fee_usd + cfg.spread_pad_usd
    dd_usd = size * (cfg.dd_pct / 100.0)
    dll_usd = size * (cfg.dll_pct / 100.0) if cfg.dll_pct > 0 else dd_usd
    eval_target_usd = size * (cfg.eval_target_pct / 100.0) if cfg.has_eval else 0.0
    cycle_target_usd = size * (cfg.cycle_target_pct / 100.0)
    payout_net_usd = cycle_target_usd * (cfg.split_pct / 100.0)
    base_shot = compute_base_shot(dd_usd, dll_usd, cfg.dll_pct)

    # Valores Auto Igualado (ganas lo mismo si quema o si retira)
    re = (eval_target_usd / dd_usd) if (cfg.has_eval and eval_target_usd > 0) else 0.0
    rc = cycle_target_usd / dd_usd
    p_after_eval_cur = (fee + (fee + cfg.secured_eval_usd) * re) if (cfg.has_eval and eval_target_usd > 0) else fee
    if cfg.secured_from_cycle == 1 or not cfg.has_eval:
        auto_funded_val = max(0.0, math.floor((payout_net_usd / (1.0 + rc) - p_after_eval_cur) * 100) / 100.0)
    else:
        p_after_c1 = p_after_eval_cur * (1.0 + rc) - payout_net_usd
        auto_funded_val = max(0.0, math.floor((payout_net_usd / (1.0 + rc) - p_after_c1) * 100) / 100.0)

    auto_eval_total_val = (
        max(0.0, math.floor(((payout_net_usd * (2.0 + rc)) / ((1.0 + re) * ((1.0 + rc) ** 2)) - fee) * 100) / 100.0)
        if (cfg.has_eval and eval_target_usd > 0)
        else auto_funded_val
    )

    nodes: list[dict[str, Any]] = [{"num": 1, "name": "Pago", "val": round(-fee, 2), "phase": "pago"}]
    pending = fee
    total_broker_loss = 0.0
    day = 0
    prob = 1.0

    if cfg.has_eval and eval_target_usd > 0:
        day += 1
        eval_ratio = (pending + cfg.secured_eval_usd) / dd_usd
        prob *= dd_usd / (eval_target_usd + dd_usd)
        loss_eval = eval_target_usd * eval_ratio
        pending += loss_eval
        total_broker_loss += loss_eval
        nodes.append({"num": len(nodes) + 1, "name": "Examen OK", "val": round(pending, 2), "phase": "exam"})

    c1_extra = cfg.secured_funded_usd if cfg.secured_from_cycle <= 1 else 0.0
    first_cycle_broker_loss = cycle_target_usd * ((pending + c1_extra) / dd_usd)
    can_cycle = (payout_net_usd - first_cycle_broker_loss) > 0.01

    cycles_to_free_risk = 0
    free_risk_profit = 0.0

    if can_cycle:
        cycle_idx = 0
        while pending > 0.01 and cycle_idx < 20:
            cycle_idx += 1
            extra_sec = cfg.secured_funded_usd if cycle_idx >= cfg.secured_from_cycle else 0.0
            ratio = (pending + extra_sec) / dd_usd
            broker_loss = cycle_target_usd * ratio
            if broker_loss >= payout_net_usd - 0.01:
                can_cycle = False
                break
            day += 1
            prob *= dd_usd / (cycle_target_usd + dd_usd)
            total_broker_loss += broker_loss
            pending = pending + broker_loss - payout_net_usd

            if pending <= 0.01:
                cycles_to_free_risk = cycle_idx
                free_risk_profit = round(max(0.0, -pending), 2)
                nodes.append({
                    "num": len(nodes) + 1,
                    "name": f"Ciclo {cycle_idx} 🚩",
                    "val": free_risk_profit,
                    "phase": f"cycle_{cycle_idx}",
                    "freerisk": True,
                })
            else:
                nodes.append({
                    "num": len(nodes) + 1,
                    "name": f"Ciclo {cycle_idx}",
                    "val": round(pending, 2),
                    "phase": f"cycle_{cycle_idx}",
                })

        if can_cycle and cycles_to_free_risk == 0:
            can_cycle = False

        if can_cycle:
            nodes.append({
                "num": len(nodes) + 1,
                "name": f"Ciclo {cycles_to_free_risk + 1} (Libre)",
                "val": round(free_risk_profit + payout_net_usd, 2),
                "phase": "free_risk",
            })

    gross_capital = round(fee + total_broker_loss, 2)
    broker_deposit = round(total_broker_loss / (1.0 + cfg.broker_bonus_pct / 100.0), 2)
    own_capital = round(fee + broker_deposit, 2)

    return {
        "can_cycle": can_cycle,
        "dd_usd": round(dd_usd, 2),
        "dll_usd": round(dll_usd, 2),
        "eval_target_usd": round(eval_target_usd, 2),
        "cycle_target_usd": round(cycle_target_usd, 2),
        "payout_net_usd": round(payout_net_usd, 2),
        "base_shot_usd": base_shot,
        "cycles_to_free_risk": cycles_to_free_risk,
        "min_days": day,
        "free_risk_profit_usd": free_risk_profit,
        "gross_capital_usd": gross_capital,
        "broker_deposit_usd": broker_deposit,
        "own_capital_usd": own_capital,
        "probability_pct": round(prob * 100.0, 2),
        "auto_funded_val": auto_funded_val,
        "auto_eval_total_val": auto_eval_total_val,
        "nodes": nodes,
    }


def compute_next_shot(
    cfg: PlanConfig,
    progress: CopierProgress,
    live_prop_price: float = 26650.0,
) -> NextShotPlan:
    """Calcula el próximo tiro exacto a ejecutar (Prop + MT5 inverso) según el estado real."""
    dd_usd = cfg.account_size_usd * (cfg.dd_pct / 100.0)
    dll_usd = cfg.account_size_usd * (cfg.dll_pct / 100.0) if cfg.dll_pct > 0 else dd_usd
    eval_target_usd = cfg.account_size_usd * (cfg.eval_target_pct / 100.0) if cfg.has_eval else 0.0
    cycle_target_usd = cfg.account_size_usd * (cfg.cycle_target_pct / 100.0)
    base_shot = compute_base_shot(dd_usd, dll_usd, cfg.dll_pct)

    if progress.phase == "burned":
        return NextShotPlan(
            can_execute=False,
            blocked_reason="Cuenta marcada como QUEMADA. Reinicia el Roadmap para una nueva cuenta.",
            phase_label="QUEMADA",
        )

    if progress.active_pair is not None:
        return NextShotPlan(
            can_execute=False,
            blocked_reason="Ya tienes un par de cobertura ABIERTO. Cierra o registra su resultado antes del próximo tiro.",
            phase_label=progress.active_pair.phase_label,
            shot_number=progress.active_pair.shot_number,
        )

    if progress.lost_today_locked and cfg.dll_pct > 0:
        return NextShotPlan(
            can_execute=False,
            blocked_reason=(
                f"ESCUDO DLL ACTIVADO: Ya perdiste un tiro hoy (DLL -{dll_usd:.0f}). "
                "Espera al reset diario y pulsa 'Nuevo Día (Reset DLL)'."
            ),
            phase_label="Examen" if progress.phase == "exam" else f"Ciclo {progress.cycle_index}",
            shot_number=progress.shot_in_phase + 1,
        )

    # Determinar meta de la fase actual y ratio de cobertura
    if progress.phase == "exam":
        phase_label = "Examen"
        target_usd = eval_target_usd
        extra_sec = cfg.secured_eval_usd
        # Ratio constante de la fase de examen: (fee_total + extra_sec) / dd_usd
        fee_total = cfg.challenge_fee_usd + cfg.spread_pad_usd
        ratio = (fee_total + extra_sec) / dd_usd
        if_burn_net = extra_sec
    elif progress.phase == "free_risk":
        phase_label = f"Ciclo {progress.cycle_index} (FREE RISK 🚩)"
        target_usd = cycle_target_usd
        ratio = 0.0
        if_burn_net = round(-progress.pending_debt_usd, 2)
    else:
        phase_label = f"Ciclo {progress.cycle_index}"
        target_usd = cycle_target_usd
        extra_sec = cfg.secured_funded_usd if progress.cycle_index >= cfg.secured_from_cycle else 0.0
        # Deuda al inicio de la fase (estimada desde deuda actual ajustada por phase_pnl)
        remaining_dd = max(1.0, dd_usd + progress.phase_pnl_usd)
        ratio = max(0.0, (progress.pending_debt_usd + extra_sec) / remaining_dd)
        if_burn_net = extra_sec

    remaining_to_target = max(1.0, target_usd - progress.phase_pnl_usd)
    risk = base_shot
    # En examen, si ya vamos arriba >= base_shot y el DLL permite tiro doble sin riesgo de breach:
    if progress.phase == "exam" and progress.phase_pnl_usd >= base_shot:
        max_safe = (
            min(progress.phase_pnl_usd + base_shot, progress.phase_pnl_usd + dll_usd * 0.92)
            if cfg.dll_pct > 0
            else dd_usd
        )
        if remaining_to_target >= base_shot * 2 and max_safe >= base_shot * 2:
            risk = base_shot * 2

    risk = round(min(risk, remaining_to_target), 2)
    mt5_risk = round(risk * ratio, 2)
    mt5_lots = math.floor(mt5_risk / (cfg.stop_pts * cfg.broker_pt_value) * 100) / 100 if ratio > 0 else 0.0

    price_ref = live_prop_price if live_prop_price > 0 else 26650.0
    prop_notional = round((risk / cfg.stop_pts) * price_ref, 2)
    min_lev = round(prop_notional / max(1.0, cfg.account_size_usd), 2)
    lev_ok = min_lev <= cfg.prop_max_leverage

    # Candado de seguridad #1 y #2: verificar que el plan sea ciclable y quepa en el apalancamiento
    rm_check = compute_full_roadmap(cfg)
    can_exec = True
    blocked_msg = ""
    if ratio > 0 and mt5_lots < 0.01:
        can_exec = False
        blocked_msg = 'La cobertura calculada es menor que 0.01 lotes; ajusta el plan sin aumentar el riesgo automáticamente.'
    elif not rm_check["can_cycle"] and progress.phase != "free_risk":
        can_exec = False
        blocked_msg = (
            "CANDADO DE SEGURIDAD: Con este Costo de Examen / Split (%) la cuenta NO es ciclable "
            "(la cobertura supera el retiro). Corrige los parámetros antes de arriesgar capital real."
        )
    elif not lev_ok:
        can_exec = False
        blocked_msg = (
            f"CANDADO APALANCAMIENTO: Este tiro requiere {min_lev:.1f}x y {cfg.mfp_symbol} "
            f"solo permite {cfg.prop_max_leverage}x. Sube Stop (pts) antes de operar."
        )

    return NextShotPlan(
        can_execute=can_exec,
        blocked_reason=blocked_msg,
        phase_label=phase_label,
        shot_number=progress.shot_in_phase + 1,
        prop_risk_usd=risk,
        prop_notional_usd=prop_notional,
        stop_pts=cfg.stop_pts,
        hedge_ratio_pct=round(ratio * 100.0, 2),
        mt5_risk_usd=mt5_risk,
        mt5_lots=mt5_lots,
        if_prop_wins_acct_pnl=round(progress.phase_pnl_usd + risk, 2),
        if_prop_wins_pending=round(progress.pending_debt_usd + mt5_risk, 2),
        if_prop_loses_acct_pnl=round(progress.phase_pnl_usd - risk, 2),
        if_prop_loses_pending=round(progress.pending_debt_usd - mt5_risk, 2),
        if_burn_net_usd=round(if_burn_net, 2),
        min_leverage_needed=min_lev,
        leverage_ok=lev_ok,
        recommended_margin_mode="Cross",
        example_entry_price=round(price_ref, 1),
        long_tp_price=round(price_ref + cfg.stop_pts, 1),
        long_sl_price=round(price_ref - cfg.stop_pts, 1),
        short_tp_price=round(price_ref - cfg.stop_pts, 1),
        short_sl_price=round(price_ref + cfg.stop_pts, 1),
    )

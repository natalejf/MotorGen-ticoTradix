from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

CopierMode = Literal["dry_run", "live"]
TradeDirection = Literal["buy", "sell"]
AccountPhase = Literal["exam", "funded_cycle", "free_risk", "burned"]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class PlanConfig(BaseModel):
    model_config = {"allow_inf_nan": False}
    mt5_login: int = Field(default=0, ge=0)
    mt5_server: str = ""
    max_quote_age_sec: int = Field(default=15, ge=1, le=60)
    """Reglas de la cuenta Prop + Broker MT5 (idénticas a Calculadora de Balanza Perps MFP)."""

    mode: CopierMode = Field(
        default="dry_run",
        description="dry_run = simulador; live = API oficial MFP y terminal MT5",
    )
    account_name: str = Field(default="MyFundedPerps $5K Elite ($36)")
    account_size_usd: float = Field(default=5000.0, gt=0)
    challenge_fee_usd: float = Field(default=36.0, gt=0)
    spread_pad_usd: float = Field(default=0.0, ge=0)
    has_eval: bool = True
    eval_target_pct: float = Field(default=10.0, ge=0)
    dd_pct: float = Field(default=5.0, gt=0)
    dll_pct: float = Field(default=3.0, ge=0)
    split_pct: float = Field(default=80.0, gt=0, le=100)
    cycle_target_pct: float = Field(default=5.0, gt=0)

    # Ganancias aseguradas al quemar
    secured_eval_usd: float = Field(default=0.0, ge=0)
    secured_funded_usd: float = Field(default=0.0, ge=0)
    secured_from_cycle: int = Field(default=2, ge=1, le=5)

    # Ejecución operativa (MT5 Exness + MyFundedPerps)
    stop_pts: float = Field(default=125.0, gt=0)
    broker_pt_value: float = Field(default=1.0, gt=0, description="$1/pt por 1.00 lote en Exness USTEC")
    broker_bonus_pct: float = Field(default=0.0, ge=0)
    mt5_symbol: str = Field(default="USTECm", description="Símbolo Nasdaq en MT5 Exness (ej. USTECm, BTCUSDm)")
    mfp_symbol: str = Field(default="NAS100", description="Símbolo en MyFundedPerps")
    mfp_api_key: str = Field(default="", description="API Key oficial de MyFundedPerps (fp_live_... o fp_test_...)")
    mfp_account_id: str = Field(default="", description="ID de cuenta seleccionada en MyFundedPerps")
    cdp_url: str = Field(default="http://127.0.0.1:9222")
    mfp_url: str = Field(default="https://myfundedperpetuals.com/trade/NAS100?asset=tradfi")
    mt5_magic: int = Field(default=775501, ge=1, le=2147483647)
    max_slippage_pts: int = Field(default=30, ge=1)
    mirror_exact_prices: bool = Field(
        default=True,
        description="True = fuerza MT5 SL == Prop TP y MT5 TP == Prop SL al precio exacto",
    )
    allow_demo_preview: bool = Field(default=True)

    # Reglas oficiales de Cuenta Fondeada MyFundedPerps
    enforce_news_rule: bool = Field(
        default=True,
        description="Bloquea aperturas 10m antes a 2m después de noticias de alto impacto (solo Fondeadas)",
    )
    news_blackout_times_ny: list[str] = Field(
        default_factory=lambda: ["08:30", "10:00", "14:00"],
        description="Horarios NY (HH:MM o YYYY-MM-DD HH:MM) de noticias de carpeta roja",
    )
    enforce_weekend_rule: bool = Field(
        default=True,
        description="Bloquea índices/FX desde Viernes 16:35 NY hasta Domingo 18:05 NY (BTC/ETH 24/7)",
    )

    # Modo Autónomo VPS & Horario de Reset MyFundedPerps (00:00 America/New_York)
    operation_mode: Literal["auto_ema20", "manual_mirror"] = Field(
        default="manual_mirror",
        description="auto_ema20 = opera 100% automático según Precio vs EMA 20; manual_mirror = replica en MT5 tus aperturas/cierres manuales en MFP",
    )
    ema_period: int = Field(default=20, ge=5, le=200)
    ema_timeframe: Literal["M1", "M5", "M15"] = Field(default="M5")
    prop_max_leverage: int = Field(default=12, ge=1, le=100, description="Apalancamiento máximo en MyFundedPerps (NAS100 = 12x)")
    autopilot_enabled: bool = Field(
        default=False,
        description="True = el Copiador opera automáticamente 24/7 en VPS",
    )
    autopilot_side_mode: Literal["ema20", "buy", "sell", "alternate"] = Field(
        default="ema20",
        description="Dirección automática en Prop: ema20 | buy | sell | alternate",
    )
    autopilot_cooldown_sec: int = Field(default=15, ge=2, le=3600)
    reset_timezone: Literal["America/New_York"] = "America/New_York"
    reset_buffer_minutes: int = Field(
        default=5, ge=0, le=60, description="Minutos de margen tras 00:00 NY antes de desbloquear DLL"
    )


class NextShotPlan(BaseModel):
    can_execute: bool = True
    blocked_reason: str = ""
    phase_label: str = "Examen"
    shot_number: int = 1
    prop_risk_usd: float = 125.0
    prop_notional_usd: float = 0.0
    stop_pts: float = 125.0
    hedge_ratio_pct: float = 14.4
    mt5_risk_usd: float = 18.0
    mt5_lots: float = 0.14
    if_prop_wins_acct_pnl: float = 125.0
    if_prop_wins_pending: float = 54.0
    if_prop_loses_acct_pnl: float = -125.0
    if_prop_loses_pending: float = 18.0
    if_burn_net_usd: float = 0.0
    min_leverage_needed: float = 5.4
    leverage_ok: bool = True
    recommended_margin_mode: str = "Cross"
    example_entry_price: float = 26650.0
    long_tp_price: float = 26775.0
    long_sl_price: float = 26525.0
    short_tp_price: float = 26525.0
    short_sl_price: float = 26775.0


class ActiveHedgePair(BaseModel):
    prop_position_id: str = ""
    prop_size: float = 0.0
    pair_id: str
    opened_at: str = Field(default_factory=utc_now_iso)
    phase_label: str
    shot_number: int
    prop_symbol: str
    prop_side: TradeDirection
    prop_risk_usd: float
    prop_notional_usd: float
    prop_entry_price: float
    prop_sl_price: float
    prop_tp_price: float
    prop_order_ref: str = ""
    mt5_symbol: str
    mt5_side: TradeDirection
    mt5_lots: float
    mt5_risk_usd: float
    mt5_entry_price: float
    mt5_sl_price: float
    mt5_tp_price: float
    mt5_ticket: int = 0
    stop_pts: float = 125.0
    price_basis_pts: float = 0.0
    mirror_synced: bool = True


class ShotHistoryItem(BaseModel):
    timestamp: str = Field(default_factory=utc_now_iso)
    day_num: int
    phase_label: str
    shot_number: int
    prop_side: TradeDirection
    prop_risk_usd: float
    mt5_lots: float
    mt5_risk_usd: float
    outcome: Literal["prop_win", "prop_loss", "manual_close"]
    prop_pnl_usd: float
    mt5_pnl_usd: float
    pending_after_usd: float
    note: str = ""


class ConnectionHealth(BaseModel):
    mt5_connected: bool = False
    mt5_account: str = "Desconectado"
    mt5_balance: float = 0.0
    mt5_equity: float = 0.0
    mt5_symbol_resolved: str = ""
    mt5_price: float = 0.0
    mt5_error: str = ""

    mfp_connected: bool = False
    mfp_account: str = "Desconectado"
    mfp_account_id: str = ""
    mfp_accounts: list[dict[str, Any]] = Field(default_factory=list)
    mfp_balance: float = 0.0
    mfp_equity: float = 0.0
    mfp_symbol: str = "NAS100"
    mfp_price: float = 0.0
    mfp_ready_live: bool = False
    mfp_error: str = ""


class PendingUserAction(BaseModel):
    kind: Literal["payout_required", "exam_passed"]
    title: str
    message: str
    gross_amount_usd: float = 0.0
    net_payout_usd: float = 0.0
    next_phase_label: str = ""
    created_at: str = Field(default_factory=utc_now_iso)


class CopierProgress(BaseModel):
    day_num: int = 1
    trading_day_key: str = ""
    phase: AccountPhase = "exam"
    cycle_index: int = 0
    shot_in_phase: int = 0
    phase_pnl_usd: float = 0.0
    pending_debt_usd: float = 36.0
    total_mt5_pnl_usd: float = 0.0
    total_payouts_usd: float = 0.0
    lost_today_locked: bool = False
    locked_on_day_key: str = ""
    pending_action: Optional[PendingUserAction] = None
    active_pair: Optional[ActiveHedgePair] = None
    history: list[ShotHistoryItem] = Field(default_factory=list)


class CopierDashboardSnapshot(BaseModel):
    diagnostics: dict[str, Any] = Field(default_factory=dict)
    safety: dict[str, Any] = Field(default_factory=dict)
    config: PlanConfig
    progress: CopierProgress
    next_shot: NextShotPlan
    roadmap: dict[str, Any]
    connections: ConnectionHealth
    clock: dict[str, Any] = Field(default_factory=dict)
    ema_info: dict[str, Any] = Field(default_factory=dict)
    funded_rules: dict[str, Any] = Field(default_factory=dict)
    events: list[dict[str, str]] = Field(default_factory=list)

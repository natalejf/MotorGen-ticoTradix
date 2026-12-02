"""
Stratix RocketPass + SemiAuto Executor for MyFundedPerps Developer API v1.

Soporta dos modos de operación con la misma lógica exacta que RocketPass (Vote40 + Grid)
y SemiAutoSLTPStrategy.cs (Break-Even automático, TP fijo/dinámico, promediado simétrico):
  1. AUTO: Evalúa las últimas N velas cerradas (Vote40), entra automáticamente, despliega
     cuadrícula simétrica Limit (Contra) y Stop (Favor), gestiona SL/TP global en USD
     y Auto Break-Even (cancela Limits pendientes y mueve SL a Entry + buffer).
  2. SEMI_AUTO: No abre entradas por señal; espera una apertura manual (o comando buy/sell)
     y despliega automáticamente toda la gestión de cuadrícula, SL/TP global y Break-Even.

Modos de ejecución:
  - dry_run: Simulador local completo con cotizaciones/metadatos reales del catálogo MFP.
  - sandbox: Ejecución contra https://sandbox.myfundedperpetuals.com/v1 (key fp_test_...).
  - live:    Ejecución contra https://developers.myfundedperpetuals.com/v1 (key fp_live_...).
"""
from __future__ import annotations

import asyncio
import math
import uuid
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_FLOOR
from typing import Any, Literal, Optional

import aiohttp

from backend.perps.mfp_api_connector import SYMBOL_TO_MARKET_ID

OperatingMode = Literal["AUTO", "SEMI_AUTO"]
DirectionFilter = Literal["AUTO", "LONG", "SHORT"]
RunEnv = Literal["dry_run", "sandbox", "live"]


@dataclass
class RocketPassMFPConfig:
    symbol: str = "BTC"
    mode: OperatingMode = "AUTO"
    direction: DirectionFilter = "AUTO"
    env: RunEnv = "dry_run"
    api_key: str = ""
    account_id: str = ""
    trend_period: int = 40
    initial_usd: float = 10000.0
    sl_usd: float = 150.0
    tp_usd: float = 120.0
    limit_count: int = 3
    stop_count: int = 3
    grid_mult: float = 1.0
    use_fixed_tp: bool = False
    use_break_even: bool = True
    be_trigger_pct: float = 50.0
    be_buffer_ticks: int = 2
    leverage: int = 10
    max_notional_usd: float = 100000.0


@dataclass
class GridOrderState:
    order_id: str
    client_order_id: str
    kind: Literal["LIMIT", "STOP"]
    level_index: int
    side: Literal["buy", "sell"]
    price: float
    size: float
    status: Literal["working", "filled", "cancelled", "rejected"] = "working"


@dataclass
class BasketState:
    active: bool = False
    position_id: str = ""
    side: int = 0  # 1 = LONG, -1 = SHORT
    avg_price: float = 0.0
    total_size: float = 0.0
    initial_tp_price: float = 0.0
    current_sl_price: float = 0.0
    current_tp_price: float = 0.0
    be_triggered: bool = False
    grid_placed: bool = False
    grid_orders: dict[str, GridOrderState] = field(default_factory=dict)
    used_levels: set[str] = field(default_factory=set)
    realized_pnl_usd: float = 0.0


class RocketPassMath:
    """Lógica matemática idéntica a RocketMath.fragment.cs + SemiAutoSLTPStrategy.cs."""

    @staticmethod
    def vote_signal(candles: list[tuple[float, float]], direction: DirectionFilter = "AUTO", period: int = 40) -> int:
        if len(candles) < period:
            return 0
        window = candles[-period:]
        bull = sum(1 for o, c in window if c > o)
        bear = sum(1 for o, c in window if c < o)
        balance = bull - bear
        if balance > 0 and direction != "SHORT":
            return 1
        if balance < 0 and direction != "LONG":
            return -1
        return 0

    @staticmethod
    def protection(
        avg_price: float,
        quantity: float,
        point_value: float,
        loss_usd: float,
        profit_usd: float,
        side: int,
        tick: float,
    ) -> tuple[float, float]:
        if quantity <= 0 or point_value <= 0 or tick <= 0 or loss_usd <= 0 or profit_usd <= 0 or side not in (1, -1):
            raise ValueError("Parámetros de protección de cesta inválidos.")
        denom = quantity * point_value
        raw_sl = avg_price - side * (loss_usd / denom)
        raw_tp = avg_price + side * (profit_usd / denom)
        sl = math.ceil(raw_sl / tick) * tick if side == 1 else math.floor(raw_sl / tick) * tick
        tp = math.ceil(raw_tp / tick) * tick if side == 1 else math.floor(raw_tp / tick) * tick
        if side == 1:
            sl = max(tick, sl)
        else:
            tp = max(tick, tp)
        return round(sl, 10), round(tp, 10)

    @staticmethod
    def levels(entry: float, edge: float, tick: float, count: int) -> list[float]:
        if count < 0 or count > 10 or tick <= 0:
            raise ValueError("Configuración de cuadrícula inválida.")
        if count == 0:
            return []
        if abs(edge - entry) / tick < count + 1:
            return []
        low, high = min(entry, edge), max(entry, edge)
        out: list[float] = []
        for i in range(1, count + 1):
            px = round((entry + (edge - entry) * i / (count + 1)) / tick) * tick
            px = round(px, 10)
            if low < px < high and px not in out:
                out.append(px)
        return out if len(out) == count else []

    @staticmethod
    def quantize_size(notional_usd: float, price: float, size_step: float, min_size: float, contract_size: float = 1.0) -> float:
        if price <= 0 or size_step <= 0 or contract_size <= 0:
            raise ValueError("Metadatos de tamaño inválidos.")
        step = Decimal(str(size_step))
        raw = Decimal(str(notional_usd / (price * contract_size)))
        qty = float((raw / step).to_integral_value(rounding=ROUND_FLOOR) * step)
        if qty < min_size:
            raise ValueError(f"Tamaño calculado ({qty}) menor al mínimo permitido ({min_size}).")
        return qty


class RocketPassMFPExecutor:
    """Ejecutor RocketPass + SemiAuto para MyFundedPerps (Dry-Run / Sandbox / Live)."""

    def __init__(self, cfg: RocketPassMFPConfig) -> None:
        self.cfg = cfg
        self.basket = BasketState()
        self.market: dict[str, Any] = {
            "market_id": SYMBOL_TO_MARKET_ID.get(cfg.symbol.upper(), f"binance|{cfg.symbol.upper()}USDT"),
            "symbol": cfg.symbol.upper(),
            "tick_size": 0.1,
            "size_step": 0.001,
            "min_size": 0.001,
            "min_notional": 10.0,
            "contract_size": 1.0,
            "max_leverage": 20,
        }
        self._session: Optional[aiohttp.ClientSession] = None
        self.events: list[str] = []

    def _base_url(self) -> str:
        if self.cfg.env == "sandbox" or self.cfg.api_key.strip().startswith("fp_test_"):
            return "https://sandbox.myfundedperpetuals.com/v1"
        return "https://developers.myfundedperpetuals.com/v1"

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    async def _api(
        self,
        method: str,
        path: str,
        body: Optional[dict[str, Any]] = None,
        params: Optional[dict[str, Any]] = None,
        idempotency: str = "",
    ) -> dict[str, Any]:
        session = await self._get_session()
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if self.cfg.api_key.strip():
            headers["Authorization"] = f"Bearer {self.cfg.api_key.strip()}"
        if idempotency:
            headers["Idempotency-Key"] = idempotency
        url = f"{self._base_url()}{path}"
        async with session.request(method, url, headers=headers, json=body, params=params) as resp:
            data = await resp.json(content_type=None)
            if resp.status >= 400:
                raise RuntimeError(f"MFP API HTTP {resp.status}: {data}")
            return data if isinstance(data, dict) else {"data": data}

    async def sync_market_metadata(self) -> dict[str, Any]:
        """Carga metadatos reales (tick_size, size_step, min_size, max_leverage) del catálogo público MFP."""
        sym_u = self.cfg.symbol.upper().replace("-USD", "").replace("-PERP", "").strip()
        target_id = SYMBOL_TO_MARKET_ID.get(sym_u, f"binance|{sym_u}USDT")
        res = await self._api("GET", "/markets")
        items = res.get("data") or res.get("markets") or []
        for item in items:
            if not isinstance(item, dict):
                continue
            if str(item.get("market_id", "")) == target_id or str(item.get("symbol", "")).upper() == sym_u:
                self.market = {
                    "market_id": str(item.get("market_id", target_id)),
                    "symbol": str(item.get("symbol", sym_u)),
                    "tick_size": float(item.get("tick_size") or 0.1),
                    "size_step": float(item.get("size_step") or 0.001),
                    "min_size": float(item.get("min_size") or 0.001),
                    "min_notional": float(item.get("min_notional") or 10.0),
                    "contract_size": float(item.get("contract_size") or 1.0),
                    "max_leverage": int(item.get("max_leverage") or 20),
                }
                return self.market
        raise RuntimeError(f"Mercado {self.cfg.symbol} no encontrado en catálogo MFP.")

    def _log(self, msg: str) -> None:
        self.events.append(msg)

    async def _submit_order(
        self,
        order_type: Literal["market", "limit", "stop_market"],
        side: Literal["buy", "sell"],
        size: float,
        price: Optional[float] = None,
        sl: Optional[float] = None,
        tp: Optional[float] = None,
        tag: str = "rp",
    ) -> dict[str, Any]:
        coid = f"{tag}-{uuid.uuid4().hex[:10]}"
        if self.cfg.env == "dry_run":
            return {"id": f"sim-{coid}", "client_order_id": coid, "status": "filled" if order_type == "market" else "working", "fill_price": price or 0.0}
        payload: dict[str, Any] = {
            "account_id": self.cfg.account_id,
            "market_id": self.market["market_id"],
            "type": order_type,
            "side": side,
            "size": size,
            "leverage": min(self.cfg.leverage, int(self.market["max_leverage"])),
            "margin_mode": "cross",
            "client_order_id": coid,
        }
        if order_type == "limit" and price is not None:
            payload["price"] = price
        elif order_type == "stop_market" and price is not None:
            payload["trigger_price"] = price
        if sl is not None:
            payload["stop_loss_price"] = sl
        if tp is not None:
            payload["take_profit_price"] = tp
        res = await self._api("POST", "/orders", body=payload, idempotency=coid)
        return res.get("data", res)

    async def _cancel_order(self, order_id: str) -> None:
        if self.cfg.env == "dry_run":
            return
        await self._api("DELETE", f"/orders/{order_id}")

    async def _update_position_sl_tp(self, sl: float, tp: float) -> None:
        self.basket.current_sl_price = sl
        self.basket.current_tp_price = tp
        if self.cfg.env == "dry_run" or not self.basket.position_id:
            return
        await self._api(
            "PATCH",
            f"/positions/{self.basket.position_id}",
            body={"stop_loss_price": sl, "take_profit_price": tp},
        )

    async def open_basket(self, side: int, current_price: float, manual_position_id: str = "", existing_size: float = 0.0) -> BasketState:
        """Abre una cesta nueva (AUTO o SEMI_AUTO) o toma control de una posición manual abierta."""
        if self.basket.active:
            return self.basket
        if side not in (1, -1):
            raise ValueError("side debe ser 1 (LONG) o -1 (SHORT).")

        tick = float(self.market["tick_size"])
        pt_val = float(self.market["contract_size"])
        qty = existing_size if existing_size > 0 else RocketPassMath.quantize_size(
            self.cfg.initial_usd, current_price, float(self.market["size_step"]), float(self.market["min_size"]), pt_val
        )
        sl, tp = RocketPassMath.protection(current_price, qty, pt_val, self.cfg.sl_usd, self.cfg.tp_usd, side, tick)

        if not manual_position_id:
            ord_side: Literal["buy", "sell"] = "buy" if side == 1 else "sell"
            res = await self._submit_order("market", ord_side, qty, price=current_price, sl=sl, tp=tp, tag="rp-init")
            fill_px = float(res.get("fill_price") or current_price)
            pos_id = str(res.get("position_id") or res.get("id") or f"pos-{uuid.uuid4().hex[:8]}")
        else:
            fill_px = current_price
            pos_id = manual_position_id

        sl, tp = RocketPassMath.protection(fill_px, qty, pt_val, self.cfg.sl_usd, self.cfg.tp_usd, side, tick)
        self.basket = BasketState(
            active=True,
            position_id=pos_id,
            side=side,
            avg_price=fill_px,
            total_size=qty,
            initial_tp_price=tp,
            current_sl_price=sl,
            current_tp_price=tp,
            be_triggered=False,
            grid_placed=False,
        )
        self._log(f"OPEN {'LONG' if side == 1 else 'SHORT'} qty={qty} @ {fill_px} | SL={sl} TP={tp}")
        await self._place_initial_grid(qty)
        return self.basket

    async def _place_initial_grid(self, init_qty: float) -> None:
        if not self.basket.active or self.basket.grid_placed:
            return
        tick = float(self.market["tick_size"])
        step = float(self.market["size_step"])
        min_sz = float(self.market["min_size"])
        lvl_qty = float((Decimal(str(init_qty * self.cfg.grid_mult)) / Decimal(str(step))).to_integral_value(rounding=ROUND_FLOOR) * Decimal(str(step)))
        lvl_qty = max(min_sz, lvl_qty)
        ord_side: Literal["buy", "sell"] = "buy" if self.basket.side == 1 else "sell"

        # Contra Limits (entre entrada y SL)
        limit_prices = RocketPassMath.levels(self.basket.avg_price, self.basket.current_sl_price, tick, self.cfg.limit_count)
        for idx, px in enumerate(limit_prices, start=1):
            key = f"RL_{idx}"
            if (self.basket.total_size + lvl_qty) * px > self.cfg.max_notional_usd:
                continue
            res = await self._submit_order("limit", ord_side, lvl_qty, price=px, tag=f"rp-lim{idx}")
            self.basket.grid_orders[key] = GridOrderState(
                order_id=str(res.get("id", key)),
                client_order_id=str(res.get("client_order_id", key)),
                kind="LIMIT",
                level_index=idx,
                side=ord_side,
                price=px,
                size=lvl_qty,
            )

        # Favor Stops (entre entrada y TP)
        stop_prices = RocketPassMath.levels(self.basket.avg_price, self.basket.current_tp_price, tick, self.cfg.stop_count)
        for idx, px in enumerate(stop_prices, start=1):
            key = f"RS_{idx}"
            if (self.basket.total_size + lvl_qty) * px > self.cfg.max_notional_usd:
                continue
            res = await self._submit_order("stop_market", ord_side, lvl_qty, price=px, tag=f"rp-stp{idx}")
            self.basket.grid_orders[key] = GridOrderState(
                order_id=str(res.get("id", key)),
                client_order_id=str(res.get("client_order_id", key)),
                kind="STOP",
                level_index=idx,
                side=ord_side,
                price=px,
                size=lvl_qty,
            )

        self.basket.grid_placed = True
        self._log(f"GRID placed: {len(limit_prices)} Limits + {len(stop_prices)} Stops")

    async def cancel_contra_limits(self) -> int:
        cancelled = 0
        for key, ord_st in self.basket.grid_orders.items():
            if ord_st.kind == "LIMIT" and ord_st.status == "working":
                await self._cancel_order(ord_st.order_id)
                ord_st.status = "cancelled"
                self.basket.used_levels.add(key)
                cancelled += 1
        if cancelled:
            self._log(f"BE cancelled {cancelled} resting Contra Limit orders")
        return cancelled

    async def cancel_all_grid(self) -> int:
        cancelled = 0
        for key, ord_st in self.basket.grid_orders.items():
            if ord_st.status == "working":
                await self._cancel_order(ord_st.order_id)
                ord_st.status = "cancelled"
                self.basket.used_levels.add(key)
                cancelled += 1
        return cancelled

    async def on_price_tick(self, price: float, candles: Optional[list[tuple[float, float]]] = None) -> dict[str, Any]:
        """Procesa un tick o cierre de vela en dry_run/monitor: entradas AUTO, fills de grid, BE y SL/TP global."""
        tick = float(self.market["tick_size"])
        pt_val = float(self.market["contract_size"])

        # 1. Entrada automática (solo modo AUTO estando flat)
        if not self.basket.active:
            if self.cfg.mode == "AUTO" and candles is not None:
                sig = RocketPassMath.vote_signal(candles, self.cfg.direction, self.cfg.trend_period)
                if sig != 0:
                    await self.open_basket(sig, price)
                    return {"action": "opened", "side": sig, "avg_price": self.basket.avg_price}
            return {"action": "idle"}

        side = self.basket.side

        # 2. En dry_run, verificar si algún nivel de la cuadrícula se ejecutó
        if self.cfg.env == "dry_run":
            for key, ord_st in self.basket.grid_orders.items():
                if ord_st.status != "working":
                    continue
                hit = False
                if ord_st.kind == "LIMIT":
                    hit = (side == 1 and price <= ord_st.price) or (side == -1 and price >= ord_st.price)
                elif ord_st.kind == "STOP":
                    hit = (side == 1 and price >= ord_st.price) or (side == -1 and price <= ord_st.price)
                if hit:
                    ord_st.status = "filled"
                    self.basket.used_levels.add(key)
                    new_total = self.basket.total_size + ord_st.size
                    self.basket.avg_price = (self.basket.avg_price * self.basket.total_size + ord_st.price * ord_st.size) / new_total
                    self.basket.total_size = new_total
                    self._log(f"FILL {key} ({ord_st.kind}) @ {ord_st.price} -> avg={self.basket.avg_price:.2f} qty={self.basket.total_size:.4f}")
                    await self._recalculate_protection()

        # 3. Auto Break-Even check (SemiAutoSLTPStrategy)
        if self.cfg.use_break_even and not self.basket.be_triggered:
            tp_dist = abs(self.basket.current_tp_price - self.basket.avg_price)
            trigger_dist = tp_dist * (self.cfg.be_trigger_pct / 100.0)
            hit_be = (side == 1 and price >= self.basket.avg_price + trigger_dist) or (side == -1 and price <= self.basket.avg_price - trigger_dist)
            if trigger_dist > 0 and hit_be:
                self.basket.be_triggered = True
                await self.cancel_contra_limits()
                be_sl = round((self.basket.avg_price + side * self.cfg.be_buffer_ticks * tick) / tick) * tick
                await self._update_position_sl_tp(round(be_sl, 10), self.basket.current_tp_price)
                self._log(f"BREAK-EVEN triggered @ {price} -> SL={self.basket.current_sl_price}")

        # 4. Verificar cierre por TP o SL global en dry_run
        if self.cfg.env == "dry_run":
            hit_tp = (side == 1 and price >= self.basket.current_tp_price) or (side == -1 and price <= self.basket.current_tp_price)
            hit_sl = (side == 1 and price <= self.basket.current_sl_price) or (side == -1 and price >= self.basket.current_sl_price)
            if hit_tp or hit_sl:
                exit_px = self.basket.current_tp_price if hit_tp else self.basket.current_sl_price
                pnl = (exit_px - self.basket.avg_price) * side * self.basket.total_size * pt_val
                reason = "TP" if hit_tp else ("BE" if self.basket.be_triggered else "SL")
                await self.cancel_all_grid()
                self.basket.active = False
                self.basket.realized_pnl_usd += pnl
                self._log(f"CLOSE {reason} @ {exit_px} | PnL=${pnl:.2f}")
                return {"action": "closed", "reason": reason, "exit_price": exit_px, "pnl_usd": round(pnl, 2)}

        return {"action": "managing", "sl": self.basket.current_sl_price, "tp": self.basket.current_tp_price, "be": self.basket.be_triggered}

    async def _recalculate_protection(self) -> None:
        tick = float(self.market["tick_size"])
        pt_val = float(self.market["contract_size"])
        calc_sl, calc_tp = RocketPassMath.protection(
            self.basket.avg_price, self.basket.total_size, pt_val, self.cfg.sl_usd, self.cfg.tp_usd, self.basket.side, tick
        )
        new_tp = self.basket.initial_tp_price if (self.cfg.use_fixed_tp and self.basket.initial_tp_price > 0) else calc_tp
        if self.basket.be_triggered:
            be_sl = round((self.basket.avg_price + self.basket.side * self.cfg.be_buffer_ticks * tick) / tick) * tick
            new_sl = round(be_sl, 10)
        else:
            new_sl = calc_sl
        await self._update_position_sl_tp(new_sl, new_tp)

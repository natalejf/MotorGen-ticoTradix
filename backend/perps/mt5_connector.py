from __future__ import annotations

import asyncio
import random
import math
import time
from decimal import Decimal, ROUND_FLOOR
from typing import Any, Optional

from backend.perps.models import PlanConfig, TradeDirection


class MT5Connector:
    """Conector MetaTrader 5 (Exness) con soporte Live real y Simulador Dry-Run."""

    def __init__(self) -> None:
        self._sim_price: float = 26655.0
        self._sim_balance: float = 1000.0
        self._sim_ticket_seq: int = 10000
        self._sim_price_history: list[float] = [26640.0 + i * 0.6 for i in range(25)]
        self._cached_symbol: dict[str, str] = {}

    def _ensure_mt5(self, mt5: Any) -> bool:
        if mt5.terminal_info() is not None:
            return True
        return bool(mt5.initialize())

    def sync_sim_state(self, price: float, balance: float) -> None:
        self._sim_price = round(price, 1)
        self._sim_balance = round(balance, 2)
        self._sim_price_history.append(self._sim_price)
        if len(self._sim_price_history) > 120:
            self._sim_price_history = self._sim_price_history[-120:]

    @staticmethod
    def compute_ema(values: list[float], period: int) -> float:
        if not values:
            return 0.0
        k = 2.0 / (period + 1)
        ema = values[0]
        for v in values[1:]:
            ema = v * k + ema * (1.0 - k)
        return round(ema, 2)

    async def get_ema_signal(self, cfg: PlanConfig) -> dict[str, Any]:
        """Calcula EMA (por defecto EMA 20 en M5) y devuelve señal buy si precio > EMA, sell si precio < EMA."""
        if cfg.mode == "dry_run":
            ema = self.compute_ema(self._sim_price_history, cfg.ema_period)
            side: TradeDirection = "buy" if self._sim_price >= ema else "sell"
            return {
                "price": self._sim_price,
                "ema": ema,
                "period": cfg.ema_period,
                "timeframe": cfg.ema_timeframe,
                "signal": side,
                "source": "sim_ema",
            }
        try:
            return await asyncio.to_thread(self._get_ema_signal_sync, cfg)
        except ImportError:
            return {"price": 0, "ema": 0, "signal": "", "source": "mt5_missing"}

    def _get_ema_signal_sync(self, cfg: PlanConfig) -> dict[str, Any]:
        import MetaTrader5 as mt5

        if not mt5.initialize():
            return {"price": 0.0, "ema": 0.0, "period": cfg.ema_period, "timeframe": cfg.ema_timeframe, "signal": "buy", "source": "mt5_offline"}
        sym = self._resolve_symbol_sync(mt5, cfg.mt5_symbol)
        if not sym:
            return {"price": 0.0, "ema": 0.0, "period": cfg.ema_period, "timeframe": cfg.ema_timeframe, "signal": "buy", "source": "symbol_missing"}

        tf_map = {"M1": mt5.TIMEFRAME_M1, "M5": mt5.TIMEFRAME_M5, "M15": mt5.TIMEFRAME_M15}
        tf = tf_map.get(cfg.ema_timeframe, mt5.TIMEFRAME_M5)
        rates = mt5.copy_rates_from_pos(sym, tf, 0, max(cfg.ema_period * 3, 60))
        tick = mt5.symbol_info_tick(sym)
        if rates is None or len(rates) < cfg.ema_period or not tick:
            return {"price": 0.0, "ema": 0.0, "period": cfg.ema_period, "timeframe": cfg.ema_timeframe, "signal": "buy", "source": "no_rates"}

        closes = [float(r["close"]) for r in rates]
        ema = self.compute_ema(closes, cfg.ema_period)
        px = round(float(tick.bid), 2)
        side: TradeDirection = "buy" if px >= ema else "sell"
        return {
            "price": px,
            "ema": ema,
            "period": cfg.ema_period,
            "timeframe": cfg.ema_timeframe,
            "signal": side,
            "source": f"mt5_{sym}_{cfg.ema_timeframe}",
        }

    async def check_health(self, cfg: PlanConfig) -> dict[str, Any]:
        if cfg.mode == "dry_run":
            return {
                "connected": True,
                "account": "Exness MT5 (Simulador Dry-Run)",
                "balance": self._sim_balance,
                "equity": self._sim_balance,
                "symbol_resolved": cfg.mt5_symbol,
                "price": self._sim_price,
                "error": "",
            }
        return await asyncio.to_thread(self._check_health_sync, cfg)

    def _resolve_symbol_sync(self, mt5: Any, requested: str) -> Optional[str]:
        info = mt5.symbol_info(requested)
        if info is None:
            return None
        if not info.visible and not mt5.symbol_select(requested, True):
            return None
        return requested

    def _validate_account(self, mt5: Any, cfg: PlanConfig) -> None:
        acc, terminal = mt5.account_info(), mt5.terminal_info()
        if not acc or not terminal or not terminal.connected:
            raise RuntimeError("MT5 desconectado.")
        if not cfg.mt5_login or not cfg.mt5_server:
            raise RuntimeError("Configura el login y servidor MT5 esperados.")
        if acc.login != cfg.mt5_login or acc.server != cfg.mt5_server:
            raise RuntimeError("La cuenta MT5 activa no coincide con la configurada.")
        if not acc.trade_allowed or not acc.trade_expert or not terminal.trade_allowed:
            raise RuntimeError("Activa Algo Trading y los permisos de trading MT5.")
        if acc.margin_mode != mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING:
            raise RuntimeError("Se requiere cuenta MT5 hedging para aislar las posiciones del copiador.")
        if acc.currency != "USD":
            raise RuntimeError("El roadmap requiere una cuenta MT5 denominada en USD.")

    def _check_health_sync(self, cfg: PlanConfig) -> dict[str, Any]:
        try:
            import MetaTrader5 as mt5
        except ImportError:
            return {"connected": False, "error": "Paquete MetaTrader5 no instalado."}

        if not self._ensure_mt5(mt5):
            return {
                "connected": False,
                "error": f"MT5 no conectado (abre tu terminal Exness MT5). Error: {mt5.last_error()}",
            }

        acc = mt5.account_info()
        if acc is None:
            return {"connected": False, "error": "No hay cuenta logueada en MetaTrader 5."}

        try:
            self._validate_account(mt5, cfg)
        except RuntimeError as exc:
            return {"connected": False, "error": str(exc)}
        resolved = self._resolve_symbol_sync(mt5, cfg.mt5_symbol)
        if not resolved:
            return {
                "connected": True,
                "account": f"MT5 #{acc.login} ({acc.server})",
                "balance": float(acc.balance),
                "equity": float(acc.equity),
                "symbol_resolved": "",
                "price": 0.0,
                "error": f"No se encontró el símbolo '{cfg.mt5_symbol}' (ni USTEC/USTECm) en Market Watch.",
            }

        tick = mt5.symbol_info_tick(resolved)
        info = mt5.symbol_info(resolved)
        if not tick or tick.bid <= 0 or tick.ask <= 0 or time.time() - tick.time > cfg.max_quote_age_sec:
            return {"connected": False, "error": "MT5 sin cotización reciente para el símbolo configurado."}
        px = float(tick.bid) if tick else 0.0
        return {
            "connected": True,
            "account": f"MT5 #{acc.login} ({acc.server})",
            "balance": round(float(acc.balance), 2),
            "equity": round(float(acc.equity), 2),
            "symbol_resolved": resolved,
            "price": round(px, 2),
            "contract_size": float(getattr(info, "trade_contract_size", 1.0)) if info else 1.0,
            "volume_min": float(getattr(info, "volume_min", 0.01)) if info else 0.01,
            "error": "",
        }

    async def open_hedge_order(
        self,
        cfg: PlanConfig,
        side: TradeDirection,
        lots: float,
        stop_pts: float,
        comment: str = "BalanzaMFP",
        sl_override: Optional[float] = None,
        tp_override: Optional[float] = None,
    ) -> dict[str, Any]:
        if lots <= 0:
            return {"ok": True, "ticket": 0, "entry": 0.0, "sl": 0.0, "tp": 0.0, "symbol": cfg.mt5_symbol}

        if cfg.mode == "dry_run":
            self._sim_ticket_seq += 1
            entry = self._sim_price
            sl = round(sl_override, 1) if sl_override is not None else round(entry - stop_pts if side == "buy" else entry + stop_pts, 1)
            tp = round(tp_override, 1) if tp_override is not None else round(entry + stop_pts if side == "buy" else entry - stop_pts, 1)
            return {
                "ok": True,
                "ticket": self._sim_ticket_seq,
                "entry": entry,
                "sl": sl,
                "tp": tp,
                "symbol": cfg.mt5_symbol,
            }

        return await asyncio.to_thread(
            self._open_hedge_order_sync, cfg, side, lots, stop_pts, comment, sl_override, tp_override
        )

    def _open_hedge_order_sync(
        self,
        cfg: PlanConfig,
        side: TradeDirection,
        lots: float,
        stop_pts: float,
        comment: str,
        sl_override: Optional[float] = None,
        tp_override: Optional[float] = None,
        preflight: bool = False,
    ) -> dict[str, Any]:
        import MetaTrader5 as mt5

        if not mt5.initialize():
            raise RuntimeError(f"MT5 no inicializado: {mt5.last_error()}")

        sym = self._resolve_symbol_sync(mt5, cfg.mt5_symbol)
        if not sym:
            raise RuntimeError(f"Símbolo MT5 '{cfg.mt5_symbol}' no disponible en Market Watch.")

        info = mt5.symbol_info(sym)
        tick = mt5.symbol_info_tick(sym)
        if not info or not tick:
            raise RuntimeError(f"Sin cotización activa para {sym} en MT5.")

        self._validate_account(mt5, cfg)
        if time.time() - tick.time > cfg.max_quote_age_sec or tick.bid <= 0 or tick.ask <= 0:
            raise RuntimeError("Cotización MT5 vencida o inválida.")
        step = Decimal(str(info.volume_step))
        vol = float((Decimal(str(lots)) / step).to_integral_value(rounding=ROUND_FLOOR) * step)
        if not math.isfinite(vol) or vol < info.volume_min or vol > info.volume_max:
            raise RuntimeError("Volumen fuera de límites MT5; no se incrementa ni recorta automáticamente.")

        price = float(tick.ask if side == "buy" else tick.bid)
        digits = int(info.digits)
        default_sl = round(price - stop_pts if side == "buy" else price + stop_pts, digits)
        default_tp = round(price + stop_pts if side == "buy" else price - stop_pts, digits)

        # Validar que sl_override / tp_override estén del lado correcto del precio actual
        sl = round(sl_override, digits) if sl_override is not None else default_sl
        tp = round(tp_override, digits) if tp_override is not None else default_tp
        if side == "buy" and (sl >= price or tp <= price):
            raise RuntimeError("Niveles espejo incompatibles con el precio MT5.")
        elif side == "sell" and (sl <= price or tp >= price):
            raise RuntimeError("Niveles espejo incompatibles con el precio MT5.")

        min_distance = info.trade_stops_level * info.point
        if min(abs(price - sl), abs(price - tp)) < min_distance:
            raise RuntimeError("SL/TP demasiado próximos para el broker.")
        order_type = mt5.ORDER_TYPE_BUY if side == "buy" else mt5.ORDER_TYPE_SELL
        loss = mt5.order_calc_profit(order_type, sym, vol, price, sl)
        budget = lots * cfg.broker_pt_value * stop_pts
        if loss is None or not math.isfinite(float(loss)) or loss >= 0:
            raise RuntimeError('MT5 no pudo calcular el riesgo de la cobertura.')
        if abs(float(loss)) > budget + 0.01:
            raw = Decimal(str(vol * budget / abs(float(loss))))
            vol = float((raw / step).to_integral_value(rounding=ROUND_FLOOR) * step)
            if vol < info.volume_min:
                raise RuntimeError('El lote mínimo MT5 supera el presupuesto de riesgo.')
        # Elegir solo el/los filling modes soportados por el símbolo (evita intentos fallidos y 10030)
        fm = int(getattr(info, "filling_mode", 0))
        fillings: list[int] = []
        if fm & 2:
            fillings.append(mt5.ORDER_FILLING_IOC)
        if fm & 1:
            fillings.append(mt5.ORDER_FILLING_FOK)
        if not fillings:
            fillings = [mt5.ORDER_FILLING_FOK, mt5.ORDER_FILLING_IOC, mt5.ORDER_FILLING_RETURN]

        errors: list[str] = []
        for filling in fillings:
            req = {
                "action": mt5.TRADE_ACTION_DEAL,
                "symbol": sym,
                "volume": vol,
                "type": order_type,
                "price": price,
                "sl": sl,
                "tp": tp,
                "deviation": cfg.max_slippage_pts,
                "magic": cfg.mt5_magic,
                "comment": comment[:28],
                "type_time": mt5.ORDER_TIME_GTC,
                "type_filling": filling,
            }
            check = mt5.order_check(req)
            if check is None or check.retcode != 0:
                errors.append("order_check rechazado")
                continue
            if preflight:
                return {"ok": True, "volume": vol}
            res = mt5.order_send(req)
            if res and res.retcode == mt5.TRADE_RETCODE_DONE:
                deals = mt5.history_deals_get(ticket=int(res.deal)) if res.deal else None
                position_id = int(deals[0].position_id) if deals else int(res.order)
                positions = mt5.positions_get(ticket=position_id)
                if positions is None or not positions or positions[0].magic != cfg.mt5_magic:
                    raise RuntimeError("MT5 ejecutó pero no confirmó el ID de posición; reconciliar sin reenviar.")
                return {
                    "ok": True,
                    "ticket": position_id,
                    "entry": float(res.price or price),
                    "sl": sl,
                    "tp": tp,
                    "symbol": sym,
                    "volume": vol,
                }
            if res is None or res.retcode != mt5.TRADE_RETCODE_INVALID_FILL:
                raise RuntimeError("Respuesta MT5 incierta/rechazada; no se reenvía. Reconciliar historial.")
            errors.append(f"retcode={getattr(res, 'retcode', None)} ({getattr(res, 'comment', '')})")

        raise RuntimeError(f"MT5 rechazó la orden en {sym} ({vol} lotes): {' | '.join(errors)}")

    async def close_ticket(self, cfg: PlanConfig, ticket: int, symbol: str) -> bool:
        if ticket <= 0 or cfg.mode == "dry_run":
            return True
        return await asyncio.to_thread(self._close_ticket_sync, cfg, ticket, symbol)

    async def verify_flat(self, cfg: PlanConfig) -> bool:
        def check():
            import MetaTrader5 as mt5
            if not self._ensure_mt5(mt5):
                raise RuntimeError('MT5 sin conexión durante reconciliación.')
            self._validate_account(mt5, cfg)
            positions, orders = mt5.positions_get(), mt5.orders_get()
            if positions is None or orders is None:
                raise RuntimeError('MT5 no confirmó posiciones y órdenes.')
            return not any(p.magic == cfg.mt5_magic for p in (*positions, *orders))
        return cfg.mode == 'dry_run' or await asyncio.to_thread(check)

    async def discover(self):
        """Read the open terminal; never log in, change accounts, enable trading or place an order."""
        def read():
            try:
                import MetaTrader5 as mt5
            except ImportError:
                return {'connected': False, 'error': 'Instala MetaTrader5 en el Python que ejecuta Stratix.'}
            if not self._ensure_mt5(mt5):
                return {'connected': False, 'error': 'No se pudo conectar con el terminal MT5 abierto.'}
            acc, terminal = mt5.account_info(), mt5.terminal_info()
            if acc is None or terminal is None:
                return {'connected': False, 'error': 'MT5 no tiene una cuenta iniciada.'}
            symbols = mt5.symbols_get()
            return {'connected': bool(terminal.connected), 'login': int(acc.login), 'server': acc.server,
                    'currency': acc.currency, 'hedging': acc.margin_mode == mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING,
                    'algo_trading': bool(terminal.trade_allowed and acc.trade_allowed and acc.trade_expert and not terminal.tradeapi_disabled),
                    'demo': acc.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO,
                    'symbols': [s.name for s in symbols or [] if s.visible or any(k in s.name.upper() for k in ('USTEC', 'NAS100', 'BTCUSD', 'ETHUSD', 'US500'))], 'error': ''}
        return await asyncio.to_thread(read)

    async def check_ticket_closed_profit(self, cfg: PlanConfig, ticket: int) -> Optional[float]:
        """Devuelve el profit cerrado en USD si el ticket ya cerró en MT5; None si sigue abierto."""
        if ticket <= 0 or cfg.mode == "dry_run":
            return None
        return await asyncio.to_thread(self._check_ticket_closed_profit_sync, cfg, ticket)

    def _check_ticket_closed_profit_sync(self, cfg: PlanConfig, ticket: int) -> Optional[float]:
        import MetaTrader5 as mt5

        if not mt5.initialize():
            raise RuntimeError('MT5 desconectado; no se supone que el ticket está cerrado.')
        self._validate_account(mt5, cfg)
        open_pos = mt5.positions_get(ticket=ticket)
        if open_pos is None:
            raise RuntimeError("MT5 no pudo consultar la posición.")
        if open_pos:
            if open_pos[0].magic != cfg.mt5_magic or open_pos[0].symbol != cfg.mt5_symbol:
                raise RuntimeError('Ticket MT5 ajeno al copiador.')
            return None  # Sigue abierta
        deals = mt5.history_deals_get(position=ticket)
        if not deals:
            return None
        if not any(d.magic == cfg.mt5_magic and d.symbol == cfg.mt5_symbol for d in deals):
            raise RuntimeError('Historial MT5 ajeno al copiador.')
        total_profit = sum(float(d.profit) + float(d.commission) + float(d.swap) for d in deals)
        return round(total_profit, 2)

    def _close_ticket_sync(self, cfg: PlanConfig, ticket: int, symbol: str) -> bool:
        import MetaTrader5 as mt5

        if not mt5.initialize():
            return False
        positions = mt5.positions_get(ticket=ticket)
        if positions is None:
            return False
        if not positions:
            return bool(mt5.history_deals_get(position=ticket))
        self._validate_account(mt5, cfg)
        pos = positions[0]
        if pos.magic != cfg.mt5_magic or pos.symbol != symbol:
            raise RuntimeError("La posición MT5 no pertenece al copiador.")
        tick = mt5.symbol_info_tick(pos.symbol)
        if not tick:
            return False
        close_type = mt5.ORDER_TYPE_SELL if pos.type == mt5.ORDER_TYPE_BUY else mt5.ORDER_TYPE_BUY
        price = float(tick.bid if close_type == mt5.ORDER_TYPE_SELL else tick.ask)
        for filling in (mt5.ORDER_FILLING_IOC, mt5.ORDER_FILLING_FOK, mt5.ORDER_FILLING_RETURN):
            req = {
                "action": mt5.TRADE_ACTION_DEAL,
                "symbol": pos.symbol,
                "position": pos.ticket,
                "volume": pos.volume,
                "type": close_type,
                "price": price,
                "deviation": cfg.max_slippage_pts,
                "magic": cfg.mt5_magic,
                "comment": "CloseBalanza",
                "type_time": mt5.ORDER_TIME_GTC,
                "type_filling": filling,
            }
            res = mt5.order_send(req)
            if res and res.retcode == mt5.TRADE_RETCODE_DONE:
                remaining = mt5.positions_get(ticket=ticket)
                return remaining is not None and len(remaining) == 0
            if res is None or res.retcode != mt5.TRADE_RETCODE_INVALID_FILL:
                return False
        return False

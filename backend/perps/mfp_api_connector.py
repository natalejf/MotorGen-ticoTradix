from __future__ import annotations

import asyncio
import json
import math
import urllib.parse
import uuid
from decimal import Decimal, ROUND_FLOOR
from typing import Any, Optional

import aiohttp

from backend.perps.models import PlanConfig, TradeDirection

SYMBOL_TO_MARKET_ID: dict[str, str] = {
    "NAS100": "composite|XYZ100",
    "XYZ100": "composite|XYZ100",
    "SP500": "hyperliquid|xyz:SP500",
    "BTC": "binance|BTCUSDT",
    "BTCUSD": "binance|BTCUSDT",
    "BTCUSDT": "binance|BTCUSDT",
    "ETH": "binance|ETHUSDT",
    "ETHUSD": "binance|ETHUSDT",
    "ETHUSDT": "binance|ETHUSDT",
}


class MFPApiConnector:
    """
    Conector Oficial REST + WebSocket para MyFundedPerps Developer API v1:
    - Live: https://developers.myfundedperpetuals.com/v1 (keys fp_live_...)
    - Sandbox: https://sandbox.myfundedperpetuals.com/v1 (keys fp_test_...)
    - Cero dependencia de Chrome/Playwright, 100% permitido por ToS de MFP.
    """

    def __init__(self) -> None:
        self._session: Optional[aiohttp.ClientSession] = None
        self._markets_cache: dict[str, dict[str, Any]] = {}
        self._sim_price: float = 26655.0
        self._sim_balance: float = 5000.0
        self._cached_accounts: list[dict[str, Any]] = []
        self._cached_policy: dict[str, Any] = {}

    def sync_sim_state(self, price: float, balance: float) -> None:
        self._sim_price = round(price, 1)
        self._sim_balance = round(balance, 2)

    @staticmethod
    def _base_url(api_key: str) -> str:
        if api_key.strip().startswith("fp_test_"):
            return "https://sandbox.myfundedperpetuals.com/v1"
        return "https://developers.myfundedperpetuals.com/v1"

    def _headers(self, api_key: str, idempotency: str = "") -> dict[str, str]:
        h = {
            "Authorization": f"Bearer {api_key.strip()}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "CopiadorPerps/2.0",
        }
        if idempotency:
            h["Idempotency-Key"] = idempotency
        return h

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=10)
            self._session = aiohttp.ClientSession(timeout=timeout)
        return self._session

    async def disconnect(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    async def _request(
        self,
        method: str,
        url: str,
        api_key: str = "",
        json_body: Optional[dict[str, Any]] = None,
        params: Optional[dict[str, Any]] = None,
        idempotency: str = "",
    ) -> dict[str, Any]:
        session = await self._get_session()
        headers = self._headers(api_key, idempotency=idempotency) if api_key else {"Accept": "application/json"}
        async with session.request(method, url, headers=headers, json=json_body, params=params) as resp:
            text = await resp.text()
            try:
                data = json.loads(text) if text else {}
            except Exception:
                data = {"raw": text}
            if resp.status >= 400:
                err_msg = (
                    data.get("error", {}).get("message")
                    if isinstance(data.get("error"), dict)
                    else data.get("message") or data.get("detail") or text[:240]
                )
                raise RuntimeError(f"MFP API HTTP {resp.status}: {err_msg}")
            return data if isinstance(data, dict) else {"data": data}

    async def resolve_market(self, cfg: PlanConfig) -> dict[str, Any]:
        sym_u = cfg.mfp_symbol.upper().replace("-USD", "").replace("-PERP", "").strip()
        target_id = SYMBOL_TO_MARKET_ID.get(sym_u, f"binance|{sym_u}USDT")

        if not self._markets_cache:
            base = self._base_url(cfg.mfp_api_key)
            res = await self._request("GET", f"{base}/markets")
            items = res.get("data") or res.get("markets") or []
            for item in items:
                if isinstance(item, dict) and item.get("market_id"):
                    self._markets_cache[str(item["market_id"])] = item

        if target_id in self._markets_cache:
            return self._markets_cache[target_id]

        # Buscar por campo symbol
        for m in self._markets_cache.values():
            if str(m.get("symbol", "")).upper() == sym_u:
                return m

        raise RuntimeError("Mercado MFP no encontrado en el catálogo oficial. Revisa el símbolo.")

    async def list_accounts(self, cfg: PlanConfig) -> list[dict[str, Any]]:
        if cfg.mode == "dry_run" or not cfg.mfp_api_key.strip():
            return []
        base = self._base_url(cfg.mfp_api_key)
        res = await self._request("GET", f"{base}/accounts", api_key=cfg.mfp_api_key)
        raw = res.get("data") or res.get("accounts") or []
        self._cached_accounts = [a for a in raw if isinstance(a, dict)]
        return self._cached_accounts

    def _pick_account_id(self, cfg: PlanConfig, accounts: list[dict[str, Any]]) -> str:
        if cfg.mfp_account_id:
            for a in accounts:
                aid = str(a.get("id") or a.get("account_id") or "")
                if aid == cfg.mfp_account_id:
                    return aid
        return ""

    async def get_live_quote_price(self, cfg: PlanConfig, market: dict[str, Any]) -> float:
        if cfg.mode == "dry_run":
            return self._sim_price
        base = self._base_url(cfg.mfp_api_key)
        mid_enc = urllib.parse.quote(str(market["market_id"]), safe="")
        min_sz = float(market.get("min_size") or 0.001)
        try:
            res = await self._request(
                "GET",
                f"{base}/markets/{mid_enc}/quote",
                api_key=cfg.mfp_api_key,
                params={"side": "buy", "size": str(min_sz)},
            )
            q = res.get("data") if isinstance(res.get("data"), dict) else res
            for k in ("mid", "mid_price", "mark_price", "estimated_fill_price", "price", "reference_price"):
                if q.get(k):
                    return float(q[k])
        except Exception:
            pass
        return 0.0

    async def check_health(self, cfg: PlanConfig) -> dict[str, Any]:
        if cfg.mode == "dry_run":
            return {
                "connected": True,
                "account": f"MyFundedPerps (Simulador {cfg.account_name})",
                "account_id": "SIM-MFP",
                "accounts": [],
                "balance": self._sim_balance,
                "equity": self._sim_balance,
                "symbol": cfg.mfp_symbol,
                "market_id": SYMBOL_TO_MARKET_ID.get(cfg.mfp_symbol.upper(), "composite|XYZ100"),
                "market_max_leverage": cfg.prop_max_leverage,
                "price": self._sim_price,
                "ready_live": True,
                "policy": {},
                "error": "",
            }

        if cfg.mode == "hybrid_mt5_live":
            px = self._sim_price
            max_lev = cfg.prop_max_leverage
            mid = SYMBOL_TO_MARKET_ID.get(cfg.mfp_symbol.upper(), "composite|XYZ100")
            try:
                market = await self.resolve_market(cfg)
                mid = str(market.get("market_id", mid))
                max_lev = int(market.get("max_leverage", max_lev))
                if cfg.mfp_api_key.strip():
                    live_px = await self.get_live_quote_price(cfg, market)
                    if live_px > 0:
                        px = round(live_px, 2)
            except Exception:
                pass
            return {
                "connected": True,
                "account": f"MFP Híbrido (Precio Real · Sim {cfg.account_name})",
                "account_id": "HYBRID-MFP",
                "accounts": [],
                "balance": self._sim_balance,
                "equity": self._sim_balance,
                "symbol": cfg.mfp_symbol.upper(),
                "market_id": mid,
                "market_max_leverage": max_lev,
                "price": px,
                "ready_live": True,
                "policy": {},
                "error": "",
            }

        if not cfg.mfp_api_key.strip():
            return {
                "connected": False,
                "account": "Falta API Key",
                "account_id": "",
                "accounts": [],
                "balance": 0.0,
                "equity": 0.0,
                "symbol": cfg.mfp_symbol,
                "price": 0.0,
                "ready_live": False,
                "policy": {},
                "error": "Pega tu API Key oficial de MyFundedPerps (fp_live_... o fp_test_...).",
            }

        try:
            market = await self.resolve_market(cfg)
            accounts = await self.list_accounts(cfg)
            px = await self.get_live_quote_price(cfg, market)
            acc_id = self._pick_account_id(cfg, accounts)

            if not acc_id:
                return {
                    "connected": True,
                    "account": "API conectada · selecciona cuenta" if accounts else "API conectada · sin cuentas",
                    "account_id": "",
                    "accounts": accounts,
                    "balance": 0.0,
                    "equity": 0.0,
                    "symbol": str(market.get("symbol", cfg.mfp_symbol)),
                    "market_id": str(market.get("market_id", "")),
                    "market_max_leverage": int(market.get("max_leverage", cfg.prop_max_leverage)),
                    "price": round(px, 2),
                    "ready_live": False,
                    "policy": {},
                    "error": "Selecciona explícitamente una de las cuentas detectadas." if accounts else "La clave funciona, pero no tiene cuentas activas accesibles en este entorno.",
                }

            base = self._base_url(cfg.mfp_api_key)
            acc_snap = await self._request("GET", f"{base}/accounts/{acc_id}", api_key=cfg.mfp_api_key)
            acc_data = acc_snap.get("data") if isinstance(acc_snap.get("data"), dict) else acc_snap

            try:
                pol_res = await self._request("GET", f"{base}/accounts/{acc_id}/trading-policy", api_key=cfg.mfp_api_key)
                self._cached_policy = pol_res.get("data") if isinstance(pol_res.get("data"), dict) else pol_res
            except Exception as exc:
                raise RuntimeError("No se pudo verificar trading-policy") from exc

            equity = float(acc_data.get("equity") or acc_data.get("account_equity") or acc_data.get("balance") or 0.0)
            balance = float(acc_data.get("balance") or acc_data.get("available_balance") or equity)
            label = str(acc_data.get("name") or acc_data.get("plan_name") or f"MFP {acc_id[:8]}")

            return {
                "connected": True,
                "account": label,
                "account_id": acc_id,
                "accounts": accounts,
                "balance": round(balance, 2),
                "equity": round(equity, 2),
                "symbol": str(market.get("symbol", cfg.mfp_symbol)),
                "market_id": str(market.get("market_id", "")),
                "market_max_leverage": int(market.get("max_leverage", cfg.prop_max_leverage)),
                "price": round(px, 2),
                "ready_live": px > 0 and bool(acc_data.get("marks_complete", True)),
                "policy": self._cached_policy,
                "error": "",
            }
        except Exception as exc:
            return {
                "connected": False,
                "account": "Error API MFP",
                "account_id": "",
                "accounts": [],
                "balance": 0.0,
                "equity": 0.0,
                "symbol": cfg.mfp_symbol,
                "price": 0.0,
                "ready_live": False,
                "policy": {},
                "error": str(exc),
            }

    async def open_prop_order(
        self,
        cfg: PlanConfig,
        side: TradeDirection,
        notional_usd: float,
        stop_pts: float,
        client_order_id: str = "",
        take_profit_distance: Optional[float] = None,
        sizing_plan: Optional[dict] = None,
    ) -> dict[str, Any]:
        from backend.position_sizing import PreflightRejected
        try:
            take_distance = stop_pts if take_profit_distance is None else take_profit_distance
            if not math.isfinite(take_distance) or take_distance <= 0:
                raise ValueError('Distancia TP inválida.')
            if cfg.mode == "dry_run":
                entry = self._sim_price
                sl = round(entry - stop_pts if side == "buy" else entry + stop_pts, 1)
                tp = round(entry + take_distance if side == "buy" else entry - take_distance, 1)
                return {"ok": True, "ref": f"SIM-MFP-{side.upper()}", "entry": entry, "sl": sl, "tp": tp}

            if cfg.mode == "hybrid_mt5_live":
                entry = self._sim_price
                try:
                    if cfg.mfp_api_key.strip():
                        market = await self.resolve_market(cfg)
                        qpx = await self.get_live_quote_price(cfg, market)
                        if qpx > 0:
                            entry = round(qpx, 2)
                except Exception:
                    pass
                sl = round(entry - stop_pts if side == "buy" else entry + stop_pts, 1)
                tp = round(entry + stop_pts if side == "buy" else entry - stop_pts, 1)
                return {"ok": True, "ref": f"HYBRID-MFP-{side.upper()}", "entry": entry, "sl": sl, "tp": tp}

            market = await self.resolve_market(cfg)
            accounts = self._cached_accounts or await self.list_accounts(cfg)
            acc_id = self._pick_account_id(cfg, accounts)
            if not acc_id:
                raise RuntimeError("No hay cuenta activa seleccionada en MyFundedPerps API.")

            entry = await self.get_live_quote_price(cfg, market)
            if entry <= 0:
                raise RuntimeError(f"No se pudo obtener cotización en vivo para {market['market_id']}.")

            if market.get('trading_enabled') is False or market.get('reduce_only'):
                raise RuntimeError('El mercado MFP no permite nuevas posiciones.')
            if any(market.get(k) is None for k in ('size_step', 'min_size', 'min_notional', 'max_leverage', 'tick_size')):
                raise RuntimeError('Metadatos de mercado MFP incompletos; no se inventan límites.')
            step = Decimal(str(market['size_step']))
            min_sz = float(market['min_size'])
            contract = float(market.get('contract_size') or 1)
            raw_qty = Decimal(str(notional_usd / (entry * contract)))
            if step <= 0:
                raise RuntimeError('Paso de tamaño MFP inválido.')
            qty = float((raw_qty / step).to_integral_value(rounding=ROUND_FLOOR) * step)
            if not sizing_plan and qty < min_sz:
                raise RuntimeError("El tamaño calculado está por debajo del mínimo MFP; no se aumenta el riesgo automáticamente.")
            if not sizing_plan and qty * entry * contract < float(market['min_notional']):
                raise RuntimeError('El importe MFP calculado no alcanza el mínimo oficial.')

            max_lev = int(market.get("max_leverage") or cfg.prop_max_leverage)
            lev = min(cfg.prop_max_leverage, max_lev)
            tick = Decimal(str(market['tick_size']))
            if tick <= 0:
                raise RuntimeError('Tick de precio MFP inválido.')
            sl = float((Decimal(str(entry - stop_pts if side == 'buy' else entry + stop_pts)) / tick).to_integral_value(rounding=ROUND_FLOOR) * tick)
            tp = float((Decimal(str(entry + take_distance if side == 'buy' else entry - take_distance)) / tick).to_integral_value(rounding=ROUND_FLOOR) * tick)
            if sl <= 0 or tp <= 0:
                raise RuntimeError('Los niveles SL/TP MFP deben ser positivos.')
            if sizing_plan:
                from backend.position_sizing import quantity
                qty=quantity(sizing_plan,abs(entry-sl)*contract,entry*contract,float(step),min_sz,
                    sizing_plan['max_notional']/(entry*contract))
                if qty*entry*contract<float(market['min_notional']):
                    raise RuntimeError('El importe calculado no alcanza el mínimo oficial MFP.')

            client_oid = client_order_id or f"cp-{uuid.uuid4().hex[:12]}"
            payload = {
                "account_id": acc_id,
                "market_id": str(market["market_id"]),
                "type": "market",
                "side": side,
                "size": qty,
                "leverage": lev,
                "margin_mode": "cross",
                "expected_price": entry,
                "take_profit_price": tp,
                "stop_loss_price": sl,
                "client_order_id": client_oid,
            }

            base = self._base_url(cfg.mfp_api_key)
        except Exception as exc:
            raise PreflightRejected(str(exc)) from None
        res = await self._request("POST", f"{base}/orders", api_key=cfg.mfp_api_key, json_body=payload, idempotency=client_oid)
        odata = res.get("data") if isinstance(res.get("data"), dict) else res
        oid = str(odata.get("id") or "")
        if not oid:
            raise RuntimeError("MFP no devolvió ID de orden; requiere reconciliación.")
        for _ in range(20):
            if odata.get("status") == "filled":
                fill_px = float(odata.get("fill_price") or 0)
                if fill_px <= 0:
                    raise RuntimeError("MFP: fill sin precio confirmado.")
                position = await self.get_open_prop_position(cfg)
                if position is None:
                    raise RuntimeError("MFP: fill confirmado sin posición visible; reconciliar.")
                return {"ok": True, "ref": oid, "entry": fill_px, "sl": sl, "tp": tp,
                        "position_id": position["position_id"], "size": position["size"], "contract_size": contract,
                        "leverage":lev,"notional_usd":position['size']*fill_px*contract,
                        "risk_usd":position['size']*abs(fill_px-sl)*contract}
            if odata.get("status") in ("rejected", "canceled", "cancelled"):
                raise RuntimeError("MFP rechazó/canceló la orden.")
            await asyncio.sleep(0.5)
            data = await self._request("GET", f"{base}/orders/{oid}", api_key=cfg.mfp_api_key)
            odata = data.get("data", data)
        raise RuntimeError("MFP: orden pendiente; no reenviar. Reconciliar por client_order_id.")

    async def get_open_prop_position(self, cfg: PlanConfig) -> Optional[dict[str, Any]]:
        """Consulta oficial GET /v1/positions para detectar aperturas/cierres manuales en MFP."""
        if cfg.mode == "dry_run" or not cfg.mfp_api_key.strip():
            return None
        accounts = self._cached_accounts or await self.list_accounts(cfg)
        acc_id = self._pick_account_id(cfg, accounts)
        if not acc_id:
            return None

        try:
            market = await self.resolve_market(cfg)
            target_mid = str(market["market_id"])
            base = self._base_url(cfg.mfp_api_key)
            res = await self._request(
                "GET",
                f"{base}/positions",
                api_key=cfg.mfp_api_key,
                params={"account_id": acc_id, "status": "open"},
            )
            if res.get("has_more"):
                raise RuntimeError("MFP devolvió posiciones paginadas; no se puede garantizar una única posición.")
            items = res.get("data") or res.get("positions") or []
            matches = [p for p in items if isinstance(p, dict) and str(p.get("market_id", "")) == target_mid and float(p.get("size", 0)) > 0]
            if len(matches) > 1:
                raise RuntimeError("Más de una posición MFP en el mercado; reconciliar.")
            for p in matches:
                if not isinstance(p, dict):
                    continue
                if str(p.get("market_id", "")) == target_mid or str(p.get("symbol", "")).upper() == cfg.mfp_symbol.upper():
                    raw_side = str(p.get("side") or "").lower()
                    if raw_side not in ("buy", "long", "sell", "short"):
                        raise RuntimeError("Dirección MFP desconocida.")
                    side: TradeDirection = "buy" if raw_side in ("buy", "long") else "sell"
                    entry = float(p.get("entry_price") or p.get("avg_entry_price") or 0.0)
                    sz = abs(float(p.get("size") or 0.0))
                    notional = float(p.get("notional_usd") or p.get("notional") or (sz * entry))
                    if sz > 0:
                        return {
                            "position_id": str(p.get("id") or p.get("position_id") or ""),
                            "symbol": cfg.mfp_symbol.upper(),
                            "side": side,
                            "entry": entry,
                            "size": sz,
                            "status": p.get("status", "open"),
                            "notional_usd": round(notional, 2),
                        }
        except Exception:
            raise
        return None

    async def get_position(self, cfg: PlanConfig, position_id: str) -> dict[str, Any]:
        res = await self._request("GET", f"{self._base_url(cfg.mfp_api_key)}/positions/{urllib.parse.quote(position_id, safe='')}", api_key=cfg.mfp_api_key)
        return res.get("data", res)

    async def close_position(self, cfg: PlanConfig, position_id: str, client_id: str) -> bool:
        if cfg.mode != "live":
            return True
        if not position_id:
            raise RuntimeError("Falta position_id; cierre de toda la cuenta prohibido.")
        url = f"{self._base_url(cfg.mfp_api_key)}/positions/{urllib.parse.quote(position_id, safe='')}/close"
        await self._request("POST", url, api_key=cfg.mfp_api_key,
                            json_body={"client_order_id": client_id, "type": "market"}, idempotency=client_id)
        for _ in range(20):
            p = await self.get_position(cfg, position_id)
            if p.get("status") == "closed" or float(p.get("size", 0)) == 0:
                return True
            await asyncio.sleep(0.5)
        return False

    async def close_all_positions(self, cfg: PlanConfig) -> bool:
        if cfg.mode == "dry_run":
            return True
        raise RuntimeError("Cierre global bloqueado: utiliza el ID de posición del par.")

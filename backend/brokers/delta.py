# free signals: https://194-242-56-10.sslip.io/m/gh
"""Delta Exchange adapter: perpetual futures (long + short), exchange-held bracket SL/TP. See docs/brokers/delta.md."""
from __future__ import annotations

import hashlib
import hmac
import logging
import time
import urllib.parse
from typing import Any, Callable, Optional

import httpx

from ..core.instruments import CatalogEntry
from .base import BrokerAdapter, Capabilities, OrderRequest, OrderResult, TF_SECONDS, catalog_entry_from, position_dict
from .http import BrokerHTTPError, HttpClient, NetworkError, compact, decimals_of, drop_forming, fmt_price

log = logging.getLogger("quantpilot.delta")

HOSTS = {
    ("india", False): "https://api.india.delta.exchange",
    ("india", True): "https://cdn-ind.testnet.deltaex.org",
    ("global", False): "https://api.delta.exchange",
    ("global", True): "https://testnet-api.delta.exchange",
}
RESOLUTION = {"M1": "1m", "M5": "5m", "M15": "15m", "M30": "30m", "H1": "1h", "H4": "4h", "D1": "1d"}
TRIGGER = "last_traded_price"


def sign(secret: str, message: str) -> str:
    return hmac.new(secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()


def query_string(params: Optional[dict]) -> str:
    if not params:
        return ""
    return "?" + "&".join(f"{k}={urllib.parse.quote_plus(str(v))}" for k, v in params.items())


class DeltaAdapter(BrokerAdapter):
    kind = "delta"
    caps = Capabilities(can_short=True, native_sl_tp=True, partial_close=True, position_mode="netting", has_testnet=True,
                        timeframes=("M1", "M5", "M15", "M30", "H1", "H4"), products="Perpetual futures")

    def __init__(self, account: dict, secrets: dict, db: Any, emit: Optional[Callable[[str, dict], None]] = None,
                 transport: Optional[httpx.BaseTransport] = None) -> None:
        super().__init__(account, secrets, db, emit)
        self.region = str(self.config.get("region") or "india").lower()
        self.testnet = bool(self.config.get("testnet", True))
        self.http = HttpClient(HOSTS[(self.region if self.region in ("india", "global") else "india", self.testnet)], transport)
        self._products: dict[str, dict] = {}

    # ------------------------------------------------------------------ transport
    @property
    def has_keys(self) -> bool:
        return bool(self.secrets.get("api_key") and self.secrets.get("api_secret"))

    def _public(self, path: str, params: Optional[dict] = None) -> Any:
        data = self.http.request("GET", path, params=params)
        return self._unwrap(data)

    def _private(self, method: str, path: str, params: Optional[dict] = None, body: Optional[dict] = None,
                 retries: Optional[int] = None) -> Any:
        if not self.has_keys:
            raise BrokerHTTPError("Delta API key and secret are not set for this account.", 401, "no_api_key")
        qs = query_string(params)
        payload = compact(body) if body is not None else ""
        ts = str(int(self.http.now()))
        sig = sign(self.secrets["api_secret"], method + ts + path + qs + payload)
        headers = {"api-key": self.secrets["api_key"], "timestamp": ts, "signature": sig}
        data = self.http.request(method, path + qs, content=payload or None, headers=headers, retries=retries)
        return self._unwrap(data)

    @staticmethod
    def _unwrap(data: Any) -> Any:
        if isinstance(data, dict) and "success" in data:
            if not data["success"]:
                err = data.get("error") or {}
                code = err.get("code") if isinstance(err, dict) else str(err)
                raise BrokerHTTPError(f"Delta: {code}", 400, str(code), data)
            return data.get("result")
        return data

    # ------------------------------------------------------------------ connection
    def connect(self) -> bool:
        try:
            self.refresh_catalog()
            self.connected = True
        except BrokerHTTPError as exc:
            log.warning("Delta connect failed: %s", exc)
            self.connected = False
        return self.connected

    def health(self) -> dict:
        issues: list[dict] = []
        out: dict[str, Any] = {"available": True, "connected": self.connected, "issues": issues, "checked_at": time.time(),
                               "host": self.http.base_url}
        env = "testnet" if self.testnet else "live"
        if not self.connected and not self.connect():
            issues.append(self.issue("network", f"Cannot reach Delta Exchange ({self.http.base_url}).",
                                     "Check the internet connection and the region (India / Global) of this account."))
            self.last_health = out
            return out
        out["connected"] = True
        if not self.has_keys:
            issues.append(self.issue("api_key", "No API key: market data only.",
                                     "Add an API key and secret with Read Data and Trading permissions in Settings > Accounts."))
        else:
            try:
                wallets = self._private("GET", "/v2/wallet/balances") or []
                usd = next((w for w in wallets if str(w.get("asset_symbol")) in ("USD", "USDT")), None)
                bal = float((usd or {}).get("balance") or 0.0)
                avail = float((usd or {}).get("available_balance") or 0.0)
                unreal = sum(float(p.get("unrealized_pnl") or 0.0) for p in self._raw_positions())
                out["account"] = {"name": self.label, "balance": round(bal, 2), "equity": round(bal + unreal, 2),
                                  "margin_free": round(avail, 2), "currency": (usd or {}).get("asset_symbol", "USD"),
                                  "environment": env, "server": self.http.base_url}
            except BrokerHTTPError as exc:
                fix = {"invalid_api_key": "The key belongs to another environment: India keys only work on the India host, "
                                          "demo-account keys only on testnet.",
                       "ip_not_whitelisted_for_api_key": "Whitelist this PC's public IP address for the API key on Delta.",
                       "Signature Mismatch": "Check the API secret (copy it again) and the PC clock."}.get(exc.code, str(exc))
                issues.append(self.issue("auth", f"Delta rejected the API key ({exc.code or exc}).", fix))
        out.setdefault("account", {"environment": env, "name": self.label})
        self.last_health = out
        return out

    def environment(self) -> Optional[str]:
        return "testnet" if self.testnet else "live"

    def is_ready(self) -> bool:
        h = self.last_health
        return bool(h.get("connected")) and self.has_keys and not any(i.get("blocking", True) for i in h.get("issues", []))

    # ------------------------------------------------------------------ instruments
    def fetch_catalog(self) -> list[CatalogEntry]:
        rows = self._public("/v2/products", {"contract_types": "perpetual_futures", "states": "live"}) or []
        out = []
        for p in rows:
            sym = p.get("symbol")
            if not sym or p.get("contract_type") != "perpetual_futures":
                continue
            self._products[sym] = p
            tick = float(p.get("tick_size") or 0.5)
            cv = float(p.get("contract_value") or 1.0)
            base = (p.get("underlying_asset") or {}).get("symbol", "")
            quote = (p.get("quoting_asset") or {}).get("symbol", "USD")
            out.append(catalog_entry_from(sym, base=base, quote=quote, hint="crypto", description=p.get("description") or sym,
                                          digits=decimals_of(tick), point=tick, contract_size=cv, volume_min=1, volume_step=1,
                                          volume_max=float(p.get("position_size_limit") or 100000),
                                          tradable=p.get("trading_status", "operational") == "operational",
                                          note=f"Perpetual · 1 contract = {cv:g} {p.get('contract_unit_currency') or base}"))
        return out

    def _product(self, instrument: str) -> dict:
        sym = self.symbol(instrument)
        if sym not in self._products:
            self.refresh_catalog()
        if sym not in self._products:
            raise BrokerHTTPError(f"{sym} is not a live Delta perpetual.", 404, "unknown_product")
        return self._products[sym]

    # ------------------------------------------------------------------ data
    def candles(self, instrument: str, timeframe: str, n: int) -> list[dict]:
        tf = TF_SECONDS.get(timeframe, 300)
        now = self.http.now()
        out: list[dict] = []
        end = int(now)
        need = n + 2
        try:
            while need > 0:  # max 2000 per call
                chunk = min(need, 2000)
                start = end - chunk * tf
                rows = self._public("/v2/history/candles", {"resolution": RESOLUTION.get(timeframe, "5m"),
                                                            "symbol": self.symbol(instrument), "start": start, "end": end}) or []
                bars = [{"time": int(r["time"]), "open": float(r["open"]), "high": float(r["high"]), "low": float(r["low"]),
                         "close": float(r["close"]), "volume": float(r.get("volume") or 0.0)} for r in rows]
                out = bars + out
                if len(rows) < chunk * 0.5:
                    break
                need -= chunk
                end = start
        except BrokerHTTPError as exc:
            log.warning("Delta candles %s: %s", instrument, exc)
            return []
        uniq = {b["time"]: b for b in out}
        bars = drop_forming(sorted(uniq.values(), key=lambda b: b["time"]), tf, now)
        return bars[-n:]

    def snapshot(self, instrument: str) -> Optional[dict]:
        try:
            t = self._public(f"/v2/tickers/{self.symbol(instrument)}")
        except BrokerHTTPError:
            return None
        q = (t or {}).get("quotes") or {}
        bid, ask = float(q.get("best_bid") or 0) or None, float(q.get("best_ask") or 0) or None
        spec = self.spec(instrument)
        return {"bid": bid, "ask": ask, "spread_price": (ask - bid) if bid and ask else 0.0, "point": spec.point,
                "digits": spec.digits, "volume_min": spec.volume_min, "volume_step": spec.volume_step,
                "volume_max": spec.volume_max, "contract_size": spec.contract_size,
                "tick_value": spec.point * spec.contract_size, "tick_size": spec.point, "stops_level": 0,
                "last": float(t.get("close") or 0) if t else None, "tick_time_utc": int(time.time())}

    # ------------------------------------------------------------------ trading
    def _client_id(self, signal_id: str) -> str:
        return "qp" + hashlib.sha1(f"{self.id}:{signal_id}".encode()).hexdigest()[:28]

    def place_order(self, req: OrderRequest) -> OrderResult:
        try:
            prod = self._product(req.instrument)
        except BrokerHTTPError as exc:
            return OrderResult(False, str(exc))
        size = int(req.volume)
        if size < 1:
            return OrderResult(False, f"Size {req.volume} is below one contract.")
        tick = float(prod.get("tick_size") or 0.5)
        cid = self._client_id(req.signal_id)
        body = {"product_id": prod["id"], "size": size, "side": "buy" if req.direction == "LONG" else "sell",
                "order_type": "market_order", "client_order_id": cid,
                "bracket_stop_loss_price": fmt_price(req.sl, tick), "bracket_take_profit_price": fmt_price(req.tp2, tick),
                "bracket_stop_trigger_method": TRIGGER}
        try:
            order = self._private("POST", "/v2/orders", body=body, retries=1)
        except NetworkError:
            # unknown outcome: look the order up by its client id instead of re-sending it
            try:
                order = self._private("GET", f"/v2/orders/client_order_id/{cid}")
            except BrokerHTTPError as exc:
                return OrderResult(False, f"Delta did not answer and the order could not be found ({exc}). Check the exchange.")
        except BrokerHTTPError as exc:
            return OrderResult(False, f"Delta refused the order: {exc}")
        order = order or {}
        oid = str(order.get("id") or "")
        price = float(order.get("average_fill_price") or 0) or (self.price(req.instrument) or req.entry)
        pid = f"{prod['symbol']}:{oid}"
        has_bracket = bool(order.get("bracket_order") or order.get("bracket_stop_loss_price"))
        if not has_bracket and not self._position_bracket(prod, req.sl, req.tp2).ok:
            self._flatten(prod, size, req.direction)
            return OrderResult(False, "Delta filled the entry but did not accept the stop-loss: the position was closed at once.")
        self.save_meta(pid, {"signal_id": req.signal_id, "instrument": req.instrument, "symbol": prod["symbol"],
                             "direction": req.direction, "entry": price, "initial_sl": req.sl, "sl": req.sl, "tp1": req.tp1,
                             "tp2": req.tp2, "initial_volume": size, "be": False, "tp1_hit": False, "opened_ts": time.time(),
                             "order_id": oid, "deployment_id": req.deployment_id, "strategy": req.strategy,
                             **(req.extra_meta or {})})
        return OrderResult(True, f"Delta order #{oid} filled", position_id=pid, price=price, volume=size, symbol=prod["symbol"])

    def _position_bracket(self, prod: dict, sl: float, tp: float) -> OrderResult:
        tick = float(prod.get("tick_size") or 0.5)
        body = {"product_id": prod["id"], "stop_loss_order": {"order_type": "market_order", "stop_price": fmt_price(sl, tick)},
                "take_profit_order": {"order_type": "market_order", "stop_price": fmt_price(tp, tick)},
                "bracket_stop_trigger_method": TRIGGER}
        try:
            self._private("POST", "/v2/orders/bracket", body=body)
            return OrderResult(True, "Bracket set")
        except BrokerHTTPError as exc:
            return OrderResult(False, f"Bracket refused: {exc}")

    def _flatten(self, prod: dict, size: int, direction: str) -> OrderResult:
        body = {"product_id": prod["id"], "size": int(size), "side": "sell" if direction == "LONG" else "buy",
                "order_type": "market_order", "reduce_only": True}
        try:
            self._private("POST", "/v2/orders", body=body, retries=1)
            return OrderResult(True, "Closed")
        except BrokerHTTPError as exc:
            log.error("Delta flatten failed: %s", exc)
            return OrderResult(False, f"Close failed: {exc}")

    def modify_stops(self, position_id: str, sl: float, tp: float, reason: str = "") -> OrderResult:
        sym, _, oid = position_id.partition(":")
        prod = self._products.get(sym)
        if prod is None:
            return OrderResult(False, f"Unknown product {sym}")
        tick = float(prod.get("tick_size") or 0.5)
        if oid:
            try:
                self._private("PUT", "/v2/orders/bracket", body={"id": int(oid), "product_id": prod["id"],
                                                                "bracket_stop_loss_price": fmt_price(sl, tick),
                                                                "bracket_take_profit_price": fmt_price(tp, tick),
                                                                "bracket_stop_trigger_method": TRIGGER})
                return OrderResult(True, reason or "Stops updated", position_id=position_id)
            except BrokerHTTPError:
                pass  # entry order already closed: set the position-level bracket instead
        r = self._position_bracket(prod, sl, tp)
        return OrderResult(r.ok, reason if r.ok else r.message, position_id=position_id)

    def _raw_positions(self) -> list[dict]:
        try:
            return [p for p in (self._private("GET", "/v2/positions/margined") or []) if int(p.get("size") or 0) != 0]
        except BrokerHTTPError as exc:
            log.warning("Delta positions: %s", exc)
            return []

    def positions(self) -> list[dict]:
        if not self.has_keys:
            return []
        metas = self.meta()
        out = []
        for p in self._raw_positions():
            sym = p.get("product_symbol") or ""
            size = int(p.get("size") or 0)
            pid, meta = next(((k, m) for k, m in metas.items() if m.get("symbol") == sym), (f"ext:{sym}", None))
            out.append(position_dict(id=pid, instrument=self.instrument_for(sym), symbol=sym,
                                     direction="LONG" if size > 0 else "SHORT", volume=abs(size),
                                     entry_price=float(p.get("entry_price") or 0), price_current=float(p.get("mark_price") or 0),
                                     sl=float((meta or {}).get("sl") or 0), tp=float((meta or {}).get("tp2") or 0),
                                     profit=float(p.get("unrealized_pnl") or 0), ours=meta is not None,
                                     opened_at=float((meta or {}).get("opened_ts") or time.time()), meta=meta,
                                     account_id=self.id, venue="delta"))
        return out

    def close_position(self, position_id: str, volume: Optional[float] = None, reason: str = "Close") -> OrderResult:
        sym = position_id.split(":", 1)[-1] if position_id.startswith("ext:") else position_id.partition(":")[0]
        pos = next((p for p in self._raw_positions() if p.get("product_symbol") == sym), None)
        if pos is None:
            return OrderResult(False, f"No open {sym} position.", position_id=position_id)
        prod = self._products.get(sym) or {"id": pos.get("product_id"), "symbol": sym}
        size = int(abs(int(pos["size"])) if not volume else min(abs(int(pos["size"])), int(volume)))
        r = self._flatten(prod, size, "LONG" if int(pos["size"]) > 0 else "SHORT")
        return OrderResult(r.ok, f"{reason}: {r.message}", position_id=position_id, volume=size, symbol=sym)

    def realized(self, position_id: str, m: dict) -> tuple[float, float, str]:
        sym = m.get("symbol", "")
        prod = self._products.get(sym) or {}
        try:
            fills = self._private("GET", "/v2/fills", params={"product_ids": prod.get("id", ""),
                                                             "start_time": int(float(m.get("opened_ts", 0)) * 1_000_000)}) or []
        except BrokerHTTPError:
            return super().realized(position_id, m)
        close_side = "sell" if m["direction"] == "LONG" else "buy"
        exits = [f for f in fills if f.get("side") == close_side]
        qty = sum(float(f.get("size") or 0) for f in exits)
        if not qty:
            return super().realized(position_id, m)
        px = sum(float(f["price"]) * float(f["size"]) for f in exits) / qty
        fees = sum(float(f.get("commission") or 0) for f in fills)
        sign_ = 1 if m["direction"] == "LONG" else -1
        cv = float(prod.get("contract_value") or self.spec(m["instrument"]).contract_size)
        pnl = (px - float(m["entry"])) * sign_ * qty * cv - fees
        reason = "Stop loss" if abs(px - float(m.get("sl", m["initial_sl"]))) < abs(px - float(m["tp2"])) else "Take profit"
        return px, pnl, reason

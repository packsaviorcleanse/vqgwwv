# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Coinbase Advanced Trade adapter: spot, LONG only, entry with an attached TP/SL bracket. See docs/brokers/coinbase.md.

Shorting is impossible on spot, so AEGIS vetoes SHORT setups here ("Venue can short"). A position is never left
without a stop: if the attached bracket is missing after the fill, the filled size is sold immediately.
"""
from __future__ import annotations

import logging
import secrets as pysecrets
import time
import uuid
from typing import Any, Callable, Optional

import httpx

from ..core.instruments import CatalogEntry, USD_LIKE
from .base import BrokerAdapter, Capabilities, OrderRequest, OrderResult, TF_SECONDS, catalog_entry_from, floor_step, position_dict
from .http import BrokerHTTPError, HttpClient, NetworkError, compact, decimals_of, drop_forming, fmt_price, resample_bars

log = logging.getLogger("quantpilot.coinbase")

HOST = "api.coinbase.com"
BASE_PATH = "/api/v3/brokerage"
# H4 has no granularity enum value: it is built from H1 bars.
GRANULARITY = {"M1": "ONE_MINUTE", "M5": "FIVE_MINUTE", "M15": "FIFTEEN_MINUTE", "M30": "THIRTY_MINUTE", "H1": "ONE_HOUR"}


def build_jwt(key_name: str, private_key_pem: str, method: str, path: str) -> str:
    """ES256 JWT for one REST request (official recipe: sub/iss/nbf/exp/uri claims, kid + nonce headers)."""
    import jwt  # PyJWT
    from cryptography.hazmat.primitives import serialization

    key = serialization.load_pem_private_key(private_key_pem.replace("\\n", "\n").encode("utf-8"), password=None)
    now = int(time.time())
    payload = {"sub": key_name, "iss": "cdp", "nbf": now, "exp": now + 120, "uri": f"{method} {HOST}{path}"}
    return jwt.encode(payload, key, algorithm="ES256", headers={"kid": key_name, "nonce": pysecrets.token_hex()})


class CoinbaseAdapter(BrokerAdapter):
    kind = "coinbase"
    caps = Capabilities(can_short=False, native_sl_tp=True, partial_close=False, position_mode="netting", has_testnet=False,
                        timeframes=("M1", "M5", "M15", "M30", "H1", "H4"), products="Spot (long only)")

    def __init__(self, account: dict, secrets: dict, db: Any, emit: Optional[Callable[[str, dict], None]] = None,
                 transport: Optional[httpx.BaseTransport] = None) -> None:
        super().__init__(account, secrets, db, emit)
        self.http = HttpClient(f"https://{HOST}{BASE_PATH}", transport)
        self._products: dict[str, dict] = {}

    @property
    def has_keys(self) -> bool:
        return bool(self.secrets.get("key_name") and self.secrets.get("private_key"))

    def _auth(self, method: str, path: str, params: Optional[dict] = None, body: Optional[dict] = None,
              retries: Optional[int] = None) -> Any:
        if not self.has_keys:
            raise BrokerHTTPError("Coinbase API key name and private key are not set for this account.", 401, "no_api_key")
        token = build_jwt(self.secrets["key_name"], self.secrets["private_key"], method, BASE_PATH + path)
        return self.http.request(method, path, params=params, content=compact(body) if body is not None else None,
                                 headers={"Authorization": f"Bearer {token}"}, retries=retries)

    def _public(self, path: str, params: Optional[dict] = None) -> Any:
        return self.http.request("GET", "/market" + path, params=params)

    # ------------------------------------------------------------------ connection
    def connect(self) -> bool:
        try:
            self.refresh_catalog()
            self.connected = True
        except BrokerHTTPError as exc:
            log.warning("Coinbase connect failed: %s", exc)
            self.connected = False
        return self.connected

    def _accounts(self) -> list[dict]:
        out, cursor = [], None
        for _ in range(10):
            params = {"limit": 250, **({"cursor": cursor} if cursor else {})}
            data = self._auth("GET", "/accounts", params=params) or {}
            out += data.get("accounts", [])
            if not data.get("has_next"):
                break
            cursor = data.get("cursor")
        return out

    def health(self) -> dict:
        issues: list[dict] = []
        out: dict[str, Any] = {"available": True, "connected": self.connected, "issues": issues, "checked_at": time.time()}
        if not self.connected and not self.connect():
            issues.append(self.issue("network", "Cannot reach Coinbase.", "Check the internet connection."))
            self.last_health = out
            return out
        out["connected"] = True
        if not self.has_keys:
            issues.append(self.issue("api_key", "No API key: market data only.",
                                     "Create a CDP API key (ES256) with View and Trade permissions and add it in Settings > Accounts."))
        else:
            try:
                cash, held = 0.0, 0.0
                for a in self._accounts():
                    qty = float((a.get("available_balance") or {}).get("value") or 0) + float((a.get("hold") or {}).get("value") or 0)
                    cur = str(a.get("currency") or "")
                    if not qty:
                        continue
                    if cur in USD_LIKE:
                        cash += qty
                    elif f"{cur}USD" in self._catalog:
                        held += qty * (self.price(f"{cur}USD") or 0.0)
                out["account"] = {"name": self.label, "balance": round(cash, 2), "equity": round(cash + held, 2),
                                  "margin_free": round(cash, 2), "currency": "USD", "environment": "live"}
            except BrokerHTTPError as exc:
                issues.append(self.issue("auth", f"Coinbase rejected the API key ({exc}).",
                                         "Use a CDP key (organizations/.../apiKeys/...) with an ES256 (ECDSA) private key."))
        out.setdefault("account", {"environment": "live", "name": self.label})
        self.last_health = out
        return out

    def environment(self) -> Optional[str]:
        return "live"

    def is_ready(self) -> bool:
        h = self.last_health
        return bool(h.get("connected")) and self.has_keys and not any(i.get("blocking", True) for i in h.get("issues", []))

    # ------------------------------------------------------------------ instruments
    def fetch_catalog(self) -> list[CatalogEntry]:
        data = self._public("/products", {"product_type": "SPOT"}) or {}
        out = []
        for p in data.get("products", []):
            quote = str(p.get("quote_currency_id") or "")
            if quote not in USD_LIKE or p.get("trading_disabled") or p.get("is_disabled"):
                continue
            pid = p["product_id"]
            self._products[pid] = p
            tick = float(p.get("price_increment") or p.get("quote_increment") or 0.01)
            step = float(p.get("base_increment") or 0.00000001)
            out.append(catalog_entry_from(pid, base=p.get("base_currency_id", ""), quote=quote, hint="crypto",
                                          description=f"{p.get('base_name') or p.get('base_currency_id')} / {quote} spot",
                                          digits=decimals_of(tick), point=tick, contract_size=1.0,
                                          volume_min=max(step, float(p.get("base_min_size") or step)), volume_step=step,
                                          volume_max=float(p.get("base_max_size") or 1e12),
                                          note=f"Spot, long only{' · ' + quote + '-quoted' if quote != 'USD' else ''}"))
        out.sort(key=lambda e: (e.canonical, 0 if e.broker_symbol.endswith("-USD") else 1))
        return out

    # ------------------------------------------------------------------ data
    def candles(self, instrument: str, timeframe: str, n: int) -> list[dict]:
        pid = self.symbol(instrument)
        base_tf = timeframe if timeframe in GRANULARITY else "H1"
        mult = TF_SECONDS[timeframe] // TF_SECONDS[base_tf]
        tf = TF_SECONDS[base_tf]
        want = n * mult + mult + 2
        now = self.http.now()
        bars: dict[int, dict] = {}
        end = int(now)
        try:
            while want > 0:
                chunk = min(want, 350)
                start = end - chunk * tf
                data = self._public(f"/products/{pid}/candles", {"start": str(start), "end": str(end),
                                                                "granularity": GRANULARITY[base_tf], "limit": chunk}) or {}
                rows = data.get("candles", [])
                for r in rows:
                    t = int(r["start"])
                    bars[t] = {"time": t, "open": float(r["open"]), "high": float(r["high"]), "low": float(r["low"]),
                               "close": float(r["close"]), "volume": float(r.get("volume") or 0)}
                if len(rows) < chunk * 0.5:
                    break
                want -= chunk
                end = start
        except BrokerHTTPError as exc:
            log.warning("Coinbase candles %s: %s", instrument, exc)
            return []
        closed = drop_forming(sorted(bars.values(), key=lambda b: b["time"]), tf, now)
        if mult > 1:
            closed = resample_bars(closed, TF_SECONDS[timeframe])
        return closed[-n:]

    def snapshot(self, instrument: str) -> Optional[dict]:
        pid = self.symbol(instrument)
        spec = self.spec(instrument)
        bid = ask = None
        try:
            if self.has_keys:
                pb = (self._auth("GET", "/best_bid_ask", params={"product_ids": pid}) or {}).get("pricebooks", [])
                if pb:
                    bid = float(pb[0]["bids"][0]["price"]) if pb[0].get("bids") else None
                    ask = float(pb[0]["asks"][0]["price"]) if pb[0].get("asks") else None
            if bid is None or ask is None:
                p = self._public(f"/products/{pid}") or {}
                bid = float(p.get("best_bid_price") or p.get("price") or 0) or None
                ask = float(p.get("best_ask_price") or p.get("price") or 0) or None
        except BrokerHTTPError:
            return None
        return {"bid": bid, "ask": ask, "spread_price": (ask - bid) if bid and ask else 0.0, "point": spec.point,
                "digits": spec.digits, "volume_min": spec.volume_min, "volume_step": spec.volume_step,
                "volume_max": spec.volume_max, "contract_size": 1.0, "tick_value": spec.point, "tick_size": spec.point,
                "stops_level": 0, "tick_time_utc": int(time.time())}

    # ------------------------------------------------------------------ trading
    def _order(self, order_id: str) -> dict:
        return (self._auth("GET", f"/orders/historical/{order_id}") or {}).get("order") or {}

    def _market_sell(self, pid: str, size: float, step: float) -> OrderResult:
        body = {"client_order_id": str(uuid.uuid4()), "product_id": pid, "side": "SELL",
                "order_configuration": {"market_market_ioc": {"base_size": fmt_price(size, step)}}}
        try:
            res = self._auth("POST", "/orders", body=body, retries=1) or {}
        except BrokerHTTPError as exc:
            return OrderResult(False, f"Sell refused: {exc}")
        if not res.get("success"):
            return OrderResult(False, f"Sell refused: {(res.get('error_response') or {}).get('message', 'unknown')}")
        return OrderResult(True, "Sold", position_id=(res.get("success_response") or {}).get("order_id"))

    def place_order(self, req: OrderRequest) -> OrderResult:
        if req.direction != "LONG":
            return OrderResult(False, "Coinbase spot cannot sell short.")
        pid = self.symbol(req.instrument)
        spec = self.spec(req.instrument)
        size = floor_step(req.volume, spec.volume_step)
        if size < spec.volume_min:
            return OrderResult(False, f"Size {req.volume} is below the minimum {spec.volume_min} for {pid}.")
        cid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"qp:{self.id}:{req.signal_id}"))  # same signal -> same id (Coinbase dedupes)
        body = {"client_order_id": cid, "product_id": pid, "side": "BUY",
                "order_configuration": {"market_market_ioc": {"base_size": fmt_price(size, spec.volume_step)}},
                "attached_order_configuration": {"trigger_bracket_gtc": {"limit_price": fmt_price(req.tp2, spec.point),
                                                                         "stop_trigger_price": fmt_price(req.sl, spec.point)}}}
        try:
            res = self._auth("POST", "/orders", body=body, retries=1) or {}
        except NetworkError:
            res = {}
            try:  # re-sending the same client_order_id returns the existing order instead of a new one
                res = self._auth("POST", "/orders", body=body, retries=1) or {}
            except BrokerHTTPError as exc:
                return OrderResult(False, f"Coinbase did not answer ({exc}). Check the exchange before retrying.")
        except BrokerHTTPError as exc:
            return OrderResult(False, f"Coinbase refused the order: {exc}")
        if not res.get("success"):
            err = res.get("error_response") or {}
            return OrderResult(False, f"Coinbase refused the order: {err.get('message') or err.get('new_order_failure_reason') or err}")
        oid = (res.get("success_response") or {}).get("order_id", "")
        order: dict = {}
        for _ in range(10):
            try:
                order = self._order(oid)
            except BrokerHTTPError:
                order = {}
            if order.get("status") in ("FILLED", "CANCELLED", "EXPIRED", "FAILED"):
                break
            time.sleep(0.4)
        filled = float(order.get("filled_size") or 0)
        if filled <= 0:
            return OrderResult(False, f"Coinbase order {oid} was not filled ({order.get('status', 'unknown')}).")
        child = order.get("attached_order_id")
        if not child:
            self._market_sell(pid, filled, spec.volume_step)
            return OrderResult(False, "Coinbase filled the buy without its TP/SL bracket: the position was sold at once.")
        price = float(order.get("average_filled_price") or 0) or req.entry
        pos_id = f"{pid}:{oid}"
        self.save_meta(pos_id, {"signal_id": req.signal_id, "instrument": req.instrument, "symbol": pid, "direction": "LONG",
                                "entry": price, "initial_sl": req.sl, "sl": req.sl, "tp1": req.tp1, "tp2": req.tp2,
                                "initial_volume": filled, "volume": filled, "be": False, "tp1_hit": False,
                                "opened_ts": time.time(), "order_id": oid, "bracket_id": child,
                                "fees": float(order.get("total_fees") or 0), "deployment_id": req.deployment_id,
                                "strategy": req.strategy, **(req.extra_meta or {})})
        return OrderResult(True, f"Coinbase order filled ({filled} @ {price})", position_id=pos_id, price=price, volume=filled,
                           symbol=pid)

    def modify_stops(self, position_id: str, sl: float, tp: float, reason: str = "") -> OrderResult:
        m = self.meta().get(position_id)
        if not m or not m.get("bracket_id"):
            return OrderResult(False, "Bracket order not found.")
        spec = self.spec(m["instrument"])
        body = {"order_id": m["bracket_id"], "price": fmt_price(tp, spec.point), "size": fmt_price(float(m["volume"]), spec.volume_step),
                "stop_price": fmt_price(sl, spec.point)}
        try:
            res = self._auth("POST", "/orders/edit", body=body) or {}
        except BrokerHTTPError as exc:
            return OrderResult(False, f"Edit refused: {exc}")
        ok = bool(res.get("success"))
        return OrderResult(ok, reason if ok else f"Edit refused: {res.get('errors')}", position_id=position_id)

    def _bracket_state(self, m: dict) -> dict:
        try:
            return self._order(m["bracket_id"])
        except BrokerHTTPError:
            return {}

    def positions(self) -> list[dict]:
        if not self.has_keys:
            return []
        out = []
        for pid, m in self.meta().items():
            b = self._bracket_state(m)
            if b.get("status") in ("FILLED", "CANCELLED", "EXPIRED", "FAILED") and not m.get("closing"):
                continue  # bracket done: the position is closed (journaled by reconciliation)
            px = self.price(m["instrument"]) or float(m["entry"])
            out.append(position_dict(id=pid, instrument=m["instrument"], symbol=m["symbol"], direction="LONG",
                                     volume=float(m["volume"]), entry_price=float(m["entry"]), price_current=px,
                                     sl=float(m.get("sl") or m["initial_sl"]), tp=float(m["tp2"]),
                                     profit=(px - float(m["entry"])) * float(m["volume"]), ours=True,
                                     opened_at=float(m["opened_ts"]), meta=m, account_id=self.id, venue="coinbase"))
        return out

    def close_position(self, position_id: str, volume: Optional[float] = None, reason: str = "Close") -> OrderResult:
        m = self.meta().get(position_id)
        if not m:
            return OrderResult(False, "Position not found.", position_id=position_id)
        spec = self.spec(m["instrument"])
        if volume and volume < float(m["volume"]):
            return OrderResult(False, "Partial closes are not supported on Coinbase spot brackets.", position_id=position_id)
        try:
            self._auth("POST", "/orders/batch_cancel", body={"order_ids": [m["bracket_id"]]})
        except BrokerHTTPError as exc:
            return OrderResult(False, f"{reason}: could not cancel the bracket ({exc})", position_id=position_id)
        r = self._market_sell(m["symbol"], float(m["volume"]), spec.volume_step)
        if r.ok:
            m["closing"], m["close_order_id"], m["close_reason"] = False, r.position_id, reason
            self.save_meta(position_id, m)
        return OrderResult(r.ok, f"{reason}: {r.message}", position_id=position_id, symbol=m["symbol"], volume=float(m["volume"]))

    def realized(self, position_id: str, m: dict) -> tuple[float, float, str]:
        exit_order = m.get("close_order_id") or m.get("bracket_id")
        try:
            o = self._order(exit_order) if exit_order else {}
        except BrokerHTTPError:
            o = {}
        px = float(o.get("average_filled_price") or 0)
        if not px:
            return super().realized(position_id, m)
        fees = float(m.get("fees") or 0) + float(o.get("total_fees") or 0)
        pnl = (px - float(m["entry"])) * float(m["volume"]) - fees
        reason = m.get("close_reason") or ("Stop loss" if abs(px - float(m.get("sl", m["initial_sl"]))) < abs(px - float(m["tp2"]))
                                           else "Take profit")
        return px, pnl, reason

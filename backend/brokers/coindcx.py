# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""CoinDCX adapter: USDT-margined perpetual futures (long + short), exchange-held TP/SL. See docs/brokers/coindcx.md.

CoinDCX has no testnet, so a CoinDCX account is always a live (real-money) account: orders are refused until live
trading is unlocked; until then it is a real-price data source for paper trading.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

import httpx

from ..core.instruments import CatalogEntry
from .base import BrokerAdapter, Capabilities, OrderRequest, OrderResult, TF_SECONDS, catalog_entry_from, floor_step, position_dict
from .http import BrokerHTTPError, HttpClient, NetworkError, compact, decimals_of, drop_forming, fmt_price, resample_bars

log = logging.getLogger("quantpilot.coindcx")

API = "https://api.coindcx.com"
PUBLIC = "https://public.coindcx.com"
FUT = "/exchange/v1/derivatives/futures"
NATIVE_RES = {"M1": ("1", 60), "M5": ("5", 300), "H1": ("60", 3600), "D1": ("1D", 86400)}
BUILD_FROM = {"M15": "M5", "M30": "M5", "H4": "H1"}


def sign(secret: str, body_json: str) -> str:
    return hmac.new(secret.encode("utf-8"), body_json.encode("utf-8"), hashlib.sha256).hexdigest()


class CoinDCXAdapter(BrokerAdapter):
    kind = "coindcx"
    caps = Capabilities(can_short=True, native_sl_tp=True, partial_close=True, position_mode="netting", has_testnet=False,
                        timeframes=("M1", "M5", "M15", "M30", "H1", "H4"), products="USDT perpetual futures")

    def __init__(self, account: dict, secrets: dict, db: Any, emit: Optional[Callable[[str, dict], None]] = None,
                 transport: Optional[httpx.BaseTransport] = None) -> None:
        super().__init__(account, secrets, db, emit)
        self.http = HttpClient(API, transport)
        self.leverage = max(1, int(self.config.get("leverage") or 1))
        self._details: dict[str, dict] = {}
        self._leverage_set: set[str] = set()

    @property
    def has_keys(self) -> bool:
        return bool(self.secrets.get("api_key") and self.secrets.get("api_secret"))

    def _signed(self, method: str, path: str, body: Optional[dict] = None, retries: Optional[int] = None) -> Any:
        if not self.has_keys:
            raise BrokerHTTPError("CoinDCX API key and secret are not set for this account.", 401, "no_api_key")
        payload = dict(body or {})
        payload["timestamp"] = int(self.http.now() * 1000)
        js = compact(payload)
        headers = {"X-AUTH-APIKEY": self.secrets["api_key"], "X-AUTH-SIGNATURE": sign(self.secrets["api_secret"], js)}
        return self.http.request(method, path, content=js, headers=headers, retries=retries)

    # ------------------------------------------------------------------ connection
    def connect(self) -> bool:
        try:
            self.refresh_catalog()
            self.connected = True
        except BrokerHTTPError as exc:
            log.warning("CoinDCX connect failed: %s", exc)
            self.connected = False
        return self.connected

    def health(self) -> dict:
        issues: list[dict] = []
        out: dict[str, Any] = {"available": True, "connected": self.connected, "issues": issues, "checked_at": time.time()}
        if not self.connected and not self.connect():
            issues.append(self.issue("network", "Cannot reach CoinDCX.", "Check the internet connection."))
            self.last_health = out
            return out
        out["connected"] = True
        if not self.has_keys:
            issues.append(self.issue("api_key", "No API key: market data only.",
                                     "Add a CoinDCX API key and secret with futures trading permission in Settings > Accounts."))
        else:
            try:
                wallets = self._signed("GET", f"{FUT}/wallets") or []
                usdt = next((w for w in wallets if w.get("currency_short_name") == "USDT"), {}) if isinstance(wallets, list) else {}
                bal = float(usdt.get("balance") or 0) + float(usdt.get("locked_balance") or 0)
                unreal = 0.0
                for p in self._raw_positions():
                    px = self.price(self.instrument_for(p["pair"])) or float(p.get("avg_price") or 0)
                    unreal += (px - float(p.get("avg_price") or 0)) * float(p.get("active_pos") or 0)
                out["account"] = {"name": self.label, "balance": round(bal, 2), "equity": round(bal + unreal, 2),
                                  "margin_free": float(usdt.get("balance") or 0), "currency": "USDT", "environment": "live"}
            except BrokerHTTPError as exc:
                issues.append(self.issue("auth", f"CoinDCX rejected the API key ({exc}).",
                                         "Check the key and secret, that futures trading is enabled for the key, and the PC clock."))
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
        pairs = self.http.request("GET", f"{FUT}/data/active_instruments", params={"margin_currency_short_name[]": "USDT"}) or []
        out = []
        for pair in pairs:
            if not isinstance(pair, str):
                continue
            d = self._details.get(pair, {})
            step = float(d.get("quantity_increment") or 0.001)
            tick = float(d.get("price_increment") or 0.01)
            out.append(catalog_entry_from(pair, hint="crypto", description=f"{pair} perpetual (USDT margined)",
                                          digits=decimals_of(tick), point=tick, contract_size=1.0,
                                          volume_min=float(d.get("min_quantity") or step), volume_step=step,
                                          volume_max=float(d.get("max_quantity") or 1e9), note="USDT-quoted perpetual"))
        return out

    def details(self, instrument: str) -> dict:
        """Exact contract details (tick, quantity step, min size), fetched once per pair on first use."""
        pair = self.symbol(instrument)
        if pair not in self._details:
            d = self.http.request("GET", f"{FUT}/data/instrument", params={"pair": pair, "margin_currency_short_name": "USDT"})
            self._details[pair] = (d or {}).get("instrument") or {}
            if self._raw:
                self._set_catalog(self.fetch_catalog_cached())
        return self._details[pair]

    def fetch_catalog_cached(self) -> list[CatalogEntry]:
        out = []
        for e in self._raw:
            d = self._details.get(e.broker_symbol)
            if d:
                step, tick = float(d.get("quantity_increment") or 0.001), float(d.get("price_increment") or 0.01)
                e = catalog_entry_from(e.broker_symbol, hint="crypto", description=e.description, digits=decimals_of(tick),
                                       point=tick, contract_size=1.0, volume_min=float(d.get("min_quantity") or step),
                                       volume_step=step, volume_max=float(d.get("max_quantity") or 1e9), note=e.note,
                                       tradable=d.get("status", "active") == "active")
            out.append(e)
        return out

    # ------------------------------------------------------------------ data
    def _native(self, pair: str, timeframe: str, n: int) -> list[dict]:
        res, tf = NATIVE_RES[timeframe]
        now = self.http.now()
        rows = self.http.request("GET", "/market_data/candlesticks", base=PUBLIC,
                                 params={"pair": pair, "from": int(now - (n + 2) * tf), "to": int(now), "resolution": res, "pcode": "f"})
        data = (rows or {}).get("data", []) if isinstance(rows, dict) else []
        bars = [{"time": int(float(r["time"]) / 1000), "open": float(r["open"]), "high": float(r["high"]), "low": float(r["low"]),
                 "close": float(r["close"]), "volume": float(r.get("volume") or 0)} for r in data]
        uniq = {b["time"]: b for b in bars}
        return drop_forming(sorted(uniq.values(), key=lambda b: b["time"]), tf, now)

    def candles(self, instrument: str, timeframe: str, n: int) -> list[dict]:
        pair = self.symbol(instrument)
        try:
            if timeframe in NATIVE_RES:
                return self._native(pair, timeframe, n)[-n:]
            base = BUILD_FROM.get(timeframe, "M5")
            mult = TF_SECONDS[timeframe] // TF_SECONDS[base]
            return resample_bars(self._native(pair, base, n * mult + mult), TF_SECONDS[timeframe])[-n:]
        except BrokerHTTPError as exc:
            log.warning("CoinDCX candles %s: %s", instrument, exc)
            return []

    def snapshot(self, instrument: str) -> Optional[dict]:
        pair = self.symbol(instrument)
        try:
            ob = self.http.request("GET", f"/market_data/v3/orderbook/{pair}-futures/10", base=PUBLIC) or {}
            d = self.details(instrument)
        except BrokerHTTPError:
            return None
        bids = [float(k) for k in (ob.get("bids") or {})]
        asks = [float(k) for k in (ob.get("asks") or {})]
        bid, ask = (max(bids) if bids else None), (min(asks) if asks else None)
        tick = float(d.get("price_increment") or self.spec(instrument).point)
        step = float(d.get("quantity_increment") or self.spec(instrument).volume_step)
        return {"bid": bid, "ask": ask, "spread_price": (ask - bid) if bid and ask else 0.0, "point": tick,
                "digits": decimals_of(tick), "volume_min": float(d.get("min_quantity") or step), "volume_step": step,
                "volume_max": float(d.get("max_quantity") or 1e9), "contract_size": 1.0, "tick_value": tick, "tick_size": tick,
                "min_notional": float(d.get("min_notional") or 0), "stops_level": 0, "tick_time_utc": int(time.time())}

    # ------------------------------------------------------------------ trading
    def _raw_positions(self) -> list[dict]:
        try:
            rows = self._signed("POST", f"{FUT}/positions", {"page": "1", "size": "100", "margin_currency_short_name": ["USDT"]}) or []
        except BrokerHTTPError as exc:
            log.warning("CoinDCX positions: %s", exc)
            return []
        return [p for p in rows if isinstance(p, dict) and float(p.get("active_pos") or 0) != 0]

    def _set_leverage(self, pair: str) -> None:
        if pair in self._leverage_set:
            return
        try:
            self._signed("POST", f"{FUT}/positions/update_leverage", {"leverage": str(self.leverage), "pair": pair,
                                                                       "margin_currency_short_name": "USDT"})
        except BrokerHTTPError as exc:
            log.info("CoinDCX leverage for %s unchanged: %s", pair, exc)
        self._leverage_set.add(pair)

    def _tpsl(self, position_id: str, sl: float, tp: float, tick: float) -> tuple[bool, str]:
        body = {"id": position_id, "stop_loss": {"stop_price": fmt_price(sl, tick), "order_type": "stop_market"},
                "take_profit": {"stop_price": fmt_price(tp, tick), "order_type": "take_profit_market"}}
        try:
            res = self._signed("POST", f"{FUT}/positions/create_tpsl", body) or {}
        except BrokerHTTPError as exc:
            return False, str(exc)
        sl_res = res.get("stop_loss") if isinstance(res, dict) else None
        if isinstance(sl_res, dict) and sl_res.get("success") is False:
            return False, str(sl_res.get("error") or "stop loss refused")
        return True, "TP/SL set"

    def place_order(self, req: OrderRequest) -> OrderResult:
        pair = self.symbol(req.instrument)
        try:
            d = self.details(req.instrument)
        except BrokerHTTPError as exc:
            return OrderResult(False, f"CoinDCX instrument details unavailable: {exc}")
        step = float(d.get("quantity_increment") or 0.001)
        tick = float(d.get("price_increment") or 0.01)
        qty = floor_step(req.volume, step)
        if qty < float(d.get("min_quantity") or step):
            return OrderResult(False, f"Quantity {req.volume} is below the minimum {d.get('min_quantity')} for {pair}.")
        self._set_leverage(pair)
        side = "buy" if req.direction == "LONG" else "sell"
        body = {"order": {"side": side, "pair": pair, "order_type": "market_order", "total_quantity": qty,
                          "leverage": self.leverage, "notification": "no_notification", "margin_currency_short_name": "USDT"}}
        try:
            res = self._signed("POST", f"{FUT}/orders/create", body, retries=1)
        except NetworkError:
            res = None  # outcome unknown: check positions below rather than sending again
        except BrokerHTTPError as exc:
            return OrderResult(False, f"CoinDCX refused the order: {exc}")
        oid = str((res[0] if isinstance(res, list) and res else {}).get("id") or "")
        pos = None
        for _ in range(8):  # the position appears after the fill
            pos = next((p for p in self._raw_positions() if p.get("pair") == pair), None)
            if pos:
                break
            time.sleep(0.4)
        if pos is None:
            return OrderResult(False, "CoinDCX did not confirm a filled position for the order. Check the exchange.")
        ok, msg = self._tpsl(str(pos["id"]), req.sl, req.tp2, tick)
        if not ok:
            self.close_position(f"{pair}:{oid}", None, "No stop-loss accepted")
            return OrderResult(False, f"CoinDCX filled the entry but refused the stop-loss ({msg}): the position was closed at once.")
        price = float(pos.get("avg_price") or 0) or req.entry
        pid = f"{pair}:{oid or pos['id']}"
        self.save_meta(pid, {"signal_id": req.signal_id, "instrument": req.instrument, "symbol": pair, "position": str(pos["id"]),
                             "direction": req.direction, "entry": price, "initial_sl": req.sl, "sl": req.sl, "tp1": req.tp1,
                             "tp2": req.tp2, "initial_volume": qty, "be": False, "tp1_hit": False, "opened_ts": time.time(),
                             "order_id": oid, "deployment_id": req.deployment_id, "strategy": req.strategy, "tick": tick,
                             **(req.extra_meta or {})})
        return OrderResult(True, f"CoinDCX order {oid[:8]} filled", position_id=pid, price=price, volume=qty, symbol=pair)

    def modify_stops(self, position_id: str, sl: float, tp: float, reason: str = "") -> OrderResult:
        m = self.meta().get(position_id) or {}
        pos_id = m.get("position")
        if not pos_id:
            return OrderResult(False, "Position metadata missing.")
        tick = float(m.get("tick") or 0.01)
        ok, msg = self._tpsl(pos_id, sl, tp, tick)
        if not ok and "exist" in msg.lower():  # replace the existing pair: cancel, then set both again at once
            try:
                self._signed("POST", f"{FUT}/positions/cancel_all_open_orders_for_position", {"id": pos_id})
            except BrokerHTTPError as exc:
                return OrderResult(False, f"Could not replace TP/SL: {exc}")
            ok, msg = self._tpsl(pos_id, sl, tp, tick)
        return OrderResult(ok, reason if ok else msg, position_id=position_id)

    def positions(self) -> list[dict]:
        if not self.has_keys:
            return []
        metas = self.meta()
        out = []
        for p in self._raw_positions():
            pair = p.get("pair", "")
            qty = float(p.get("active_pos") or 0)
            pid, meta = next(((k, m) for k, m in metas.items() if m.get("symbol") == pair), (f"ext:{pair}", None))
            inst = self.instrument_for(pair)
            px = float(p.get("mark_price") or 0) or (self.price(inst) or 0)
            entry = float(p.get("avg_price") or 0)
            out.append(position_dict(id=pid, instrument=inst, symbol=pair, direction="LONG" if qty > 0 else "SHORT",
                                     volume=abs(qty), entry_price=entry, price_current=px,
                                     sl=float(p.get("stop_loss_trigger") or (meta or {}).get("sl") or 0),
                                     tp=float(p.get("take_profit_trigger") or (meta or {}).get("tp2") or 0),
                                     profit=(px - entry) * qty, ours=meta is not None,
                                     opened_at=float((meta or {}).get("opened_ts") or time.time()), meta=meta,
                                     account_id=self.id, venue="coindcx") | {"position": str(p.get("id"))})
        return out

    def close_position(self, position_id: str, volume: Optional[float] = None, reason: str = "Close") -> OrderResult:
        pair = position_id.split(":", 1)[1] if position_id.startswith("ext:") else position_id.partition(":")[0]
        pos = next((p for p in self._raw_positions() if p.get("pair") == pair), None)
        if pos is None:
            return OrderResult(False, f"No open {pair} position.", position_id=position_id)
        qty = abs(float(pos["active_pos"]))
        try:
            if not volume or volume >= qty:
                self._signed("POST", f"{FUT}/positions/exit", {"id": pos["id"]}, retries=1)
            else:
                side = "sell" if float(pos["active_pos"]) > 0 else "buy"
                self._signed("POST", f"{FUT}/orders/create", {"order": {"side": side, "pair": pair, "order_type": "market_order",
                                                                        "total_quantity": volume, "leverage": self.leverage,
                                                                        "notification": "no_notification",
                                                                        "margin_currency_short_name": "USDT"}}, retries=1)
        except BrokerHTTPError as exc:
            return OrderResult(False, f"{reason}: CoinDCX refused ({exc})", position_id=position_id)
        return OrderResult(True, f"{reason}: sent", position_id=position_id, volume=volume or qty, symbol=pair)

    def realized(self, position_id: str, m: dict) -> tuple[float, float, str]:
        day = datetime.fromtimestamp(float(m.get("opened_ts", time.time())), tz=timezone.utc).strftime("%Y-%m-%d")
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        try:
            fills = self._signed("POST", f"{FUT}/trades", {"pair": m["symbol"], "from_date": day, "to_date": today, "page": "1",
                                                          "size": "100", "margin_currency_short_name": ["USDT"]}) or []
        except BrokerHTTPError:
            return super().realized(position_id, m)
        opened_ms = float(m.get("opened_ts", 0)) * 1000
        close_side = "sell" if m["direction"] == "LONG" else "buy"
        after = [f for f in fills if float(f.get("timestamp") or 0) >= opened_ms - 5000]
        exits = [f for f in after if f.get("side") == close_side]
        qty = sum(float(f.get("quantity") or 0) for f in exits)
        if not qty:
            return super().realized(position_id, m)
        px = sum(float(f["price"]) * float(f["quantity"]) for f in exits) / qty
        fees = sum(float(f.get("fee_amount") or 0) for f in after)
        sign_ = 1 if m["direction"] == "LONG" else -1
        pnl = (px - float(m["entry"])) * sign_ * qty - fees
        reason = "Stop loss" if abs(px - float(m.get("sl", m["initial_sl"]))) < abs(px - float(m["tp2"])) else "Take profit"
        return px, pnl, reason

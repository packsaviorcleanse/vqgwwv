# free signals: https://194-242-56-10.sslip.io/m/gh
"""Small HTTP layer shared by the exchange adapters.

* timeouts on every call; GETs are retried with backoff on network errors / 429 / 5xx;
* POST/PUT/DELETE are never retried automatically (an order must not be sent twice): the caller decides,
  usually by looking the order up by its client id;
* the exchange clock offset is learned from the ``Date`` header (signatures with a 5-10 s window need it).
"""
from __future__ import annotations

import email.utils
import json
import logging
import threading
import time
from typing import Any, Optional

import httpx

log = logging.getLogger("quantpilot.http")


class BrokerHTTPError(Exception):
    def __init__(self, message: str, status: int = 0, code: str = "", payload: Any = None) -> None:
        super().__init__(message)
        self.status, self.code, self.payload = status, code, payload


class NetworkError(BrokerHTTPError):
    """No (complete) answer from the exchange: the request may or may not have been processed."""


class HttpClient:
    def __init__(self, base_url: str, transport: Optional[httpx.BaseTransport] = None, timeout: float = 10.0,
                 user_agent: str = "QuantPilot/2.0") -> None:
        self.base_url = base_url.rstrip("/")
        self.client = httpx.Client(timeout=timeout, transport=transport, headers={"User-Agent": user_agent})
        self.clock_offset = 0.0  # exchange time - local time (seconds)
        self._lock = threading.Lock()
        self._next_ok = 0.0  # simple 429 back-off gate

    def now(self) -> float:
        return time.time() + self.clock_offset

    def _learn_clock(self, resp: httpx.Response) -> None:
        d = resp.headers.get("date")
        if not d:
            return
        try:
            server = email.utils.parsedate_to_datetime(d).timestamp()
            off = server - time.time()
            if abs(off) > 1.5:  # Date has 1 s resolution: only correct real drift
                self.clock_offset = off
        except (TypeError, ValueError):
            pass

    def request(self, method: str, path: str, *, params: Optional[dict] = None, content: Optional[str] = None,
                headers: Optional[dict] = None, base: Optional[str] = None, retries: Optional[int] = None) -> Any:
        url = (base or self.base_url).rstrip("/") + path
        idempotent = method.upper() == "GET"
        attempts = (retries if retries is not None else (3 if idempotent else 1))
        delay = 0.5
        last: Optional[Exception] = None
        for attempt in range(attempts):
            wait = self._next_ok - time.time()
            if wait > 0:
                time.sleep(min(wait, 5.0))
            try:
                resp = self.client.request(method, url, params=params, content=content,
                                           headers={"Content-Type": "application/json", **(headers or {})})
            except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as exc:
                last = NetworkError(f"{type(exc).__name__}: no answer from {url}")
                if attempt + 1 < attempts:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise last from exc
            self._learn_clock(resp)
            if resp.status_code == 429:
                reset_ms = resp.headers.get("X-RATE-LIMIT-RESET") or resp.headers.get("retry-after")
                try:
                    pause = float(reset_ms) / (1000.0 if resp.headers.get("X-RATE-LIMIT-RESET") else 1.0)
                except (TypeError, ValueError):
                    pause = 2.0
                self._next_ok = time.time() + min(max(pause, 0.5), 30.0)
                last = BrokerHTTPError("Rate limited by the exchange.", 429, "rate_limited")
                if idempotent and attempt + 1 < attempts:
                    continue
                raise last
            if resp.status_code >= 500 and idempotent and attempt + 1 < attempts:
                time.sleep(delay)
                delay *= 2
                last = BrokerHTTPError(f"Exchange error {resp.status_code}", resp.status_code)
                continue
            try:
                data = resp.json() if resp.content else None
            except json.JSONDecodeError:
                data = resp.text
            if resp.status_code >= 400:
                raise BrokerHTTPError(_error_text(data) or f"HTTP {resp.status_code}", resp.status_code, _error_code(data), data)
            return data
        raise last or BrokerHTTPError("request failed")


def _error_code(data: Any) -> str:
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            return str(err.get("code") or "")
        if isinstance(err, str):
            return err
        return str(data.get("code") or data.get("error_code") or "")
    return ""


def _error_text(data: Any) -> str:
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            ctx = err.get("context")
            return f"{err.get('code', 'error')}{f' {ctx}' if ctx else ''}"
        for k in ("message", "error", "error_details", "msg"):
            if data.get(k):
                return str(data[k])
    if isinstance(data, str):
        return data[:300]
    return ""


def compact(body: Any) -> str:
    return json.dumps(body, separators=(",", ":"))


def decimals_of(step: float) -> int:
    s = f"{step:.12f}".rstrip("0")
    return len(s.split(".")[1]) if "." in s else 0


def fmt_price(x: float, step: float) -> str:
    """Price rounded to the instrument tick, as the exchanges expect it (a string)."""
    d = decimals_of(step)
    v = round(round(x / step) * step, d) if step > 0 else x
    return f"{v:.{d}f}"


def drop_forming(bars: list[dict], tf_seconds: int, now: float) -> list[dict]:
    """Keep only bars that have closed (open time + timeframe <= now)."""
    return [b for b in bars if b["time"] + tf_seconds <= now + 1]


def resample_bars(bars: list[dict], tf_seconds: int) -> list[dict]:
    """Aggregate faster closed bars into ``tf_seconds`` bars; the last bucket is dropped if incomplete."""
    out: list[dict] = []
    for b in sorted(bars, key=lambda x: x["time"]):
        t = int(b["time"]) // tf_seconds * tf_seconds
        if out and out[-1]["time"] == t:
            o = out[-1]
            o["high"], o["low"], o["close"] = max(o["high"], b["high"]), min(o["low"], b["low"]), b["close"]
            o["volume"] += b["volume"]
            o["_last"] = b["time"]
        else:
            out.append({"time": t, "open": b["open"], "high": b["high"], "low": b["low"], "close": b["close"],
                        "volume": b["volume"], "_last": b["time"]})
    if out and len(bars) > 1:
        base = min(int(bars[i + 1]["time"]) - int(bars[i]["time"]) for i in range(len(bars) - 1)) or 60
        if out[-1]["_last"] + base < out[-1]["time"] + tf_seconds:
            out.pop()
    for o in out:
        o.pop("_last", None)
    return out

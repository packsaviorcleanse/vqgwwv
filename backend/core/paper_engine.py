"""Paper trading engine with break-even at 1R, 50% partial at TP1 and trailing toward TP2.

The book (balance, open positions) is persisted through ``on_change`` after every change, and restored with
``restore``, so a restart never loses paper trades. P/L is converted from the instrument's quote currency to the
account currency (USD) with ``rate(instrument)`` (USDJPY, EURGBP, ... need it; USD-quoted symbols use 1.0).
"""
from __future__ import annotations

import logging
import time
import uuid
from typing import Callable, Optional

from .instruments import SPECS, InstrumentSpec
from .models import Position
from .risk import normalize_volume

log = logging.getLogger("quantpilot.paper")


class PaperEngine:
    """Simulated broker. Fills market orders at the given price; manages exits candle by candle."""

    def __init__(self, starting_balance: float, rate: Optional[Callable[[str], float]] = None,
                 spec: Optional[Callable[[str], InstrumentSpec]] = None,
                 on_change: Optional[Callable[["PaperEngine"], None]] = None,
                 on_equity: Optional[Callable[[int, float], None]] = None,
                 on_close: Optional[Callable[[Position], None]] = None) -> None:
        self.starting_balance = starting_balance
        self.balance = starting_balance
        self.positions: dict[str, Position] = {}
        self.closed: list[Position] = []
        self.equity_curve: list[dict] = [{"time": int(time.time()), "equity": starting_balance}]
        self._rate = rate or (lambda instrument: 1.0)
        self._spec = spec or (lambda instrument: SPECS[instrument])
        self.on_change = on_change or (lambda engine: None)
        self.on_equity = on_equity or (lambda ts, eq: None)
        self.on_close = on_close or (lambda pos: None)

    # ------------------------------------------------------------ persistence
    def snapshot(self) -> dict:
        return {"starting_balance": self.starting_balance, "balance": round(self.balance, 6),
                "positions": [p.model_dump() for p in self.positions.values()]}

    def restore(self, data: Optional[dict], equity_curve: Optional[list[dict]] = None) -> None:
        if not data:
            return
        self.starting_balance = float(data.get("starting_balance", self.starting_balance))
        self.balance = float(data.get("balance", self.balance))
        self.positions = {}
        for d in data.get("positions", []):
            try:
                p = Position(**d)
                self.positions[p.id] = p
            except Exception:  # noqa: BLE001 - a corrupt row must not stop the desk
                log.exception("could not restore paper position %s", d.get("id"))
        if equity_curve:
            self.equity_curve = list(equity_curve)

    def _changed(self) -> None:
        try:
            self.on_change(self)
        except Exception:  # noqa: BLE001
            log.exception("paper book persistence failed")

    # ------------------------------------------------------------ queries
    def open_positions(self, instrument: Optional[str] = None) -> list[Position]:
        return [p for p in self.positions.values() if instrument is None or p.instrument == instrument]

    def equity(self) -> float:
        return round(self.balance + sum(p.unrealized_pnl for p in self.positions.values()), 2)

    def open_risk(self) -> float:
        total = 0.0
        for p in self.positions.values():
            spec = self._spec(p.instrument)
            loss = (p.entry_price - p.stop_loss) if p.direction == "LONG" else (p.stop_loss - p.entry_price)
            total += max(0.0, loss) * p.volume * spec.contract_size * self._safe_rate(p.instrument)
        return round(total, 2)

    def _safe_rate(self, instrument: str) -> float:
        try:
            return float(self._rate(instrument))
        except Exception:  # noqa: BLE001 - display only
            return 1.0

    # ------------------------------------------------------------ orders
    def open(self, *, signal_id: str, instrument: str, direction: str, volume: float, price: float,
             sl: float, tp1: float, tp2: float, ts: Optional[float] = None, account_id: Optional[str] = None,
             deployment_id: Optional[str] = None, strategy: Optional[str] = None) -> Position:
        pos = Position(
            id=uuid.uuid4().hex[:10], signal_id=signal_id, instrument=instrument, direction=direction,  # type: ignore[arg-type]
            volume=volume, initial_volume=volume, entry_price=price, stop_loss=sl, initial_stop=sl,
            take_profit_1=tp1, take_profit_2=tp2, opened_at=ts or time.time(), account_id=account_id,
            deployment_id=deployment_id, strategy=strategy,
        )
        self.positions[pos.id] = pos
        log.info("PAPER open %s %s %s @ %s SL %s TP1 %s TP2 %s", instrument, direction, volume, price, sl, tp1, tp2)
        self._changed()
        return pos

    def _pnl(self, pos: Position, price: float, volume: float) -> float:
        sign = 1 if pos.direction == "LONG" else -1
        return (price - pos.entry_price) * sign * volume * self._spec(pos.instrument).contract_size * self._safe_rate(pos.instrument)

    def _close(self, pos: Position, price: float, reason: str, ts: float) -> None:
        pnl = self._pnl(pos, price, pos.volume)
        self.balance += pnl
        pos.realized_pnl = round(pos.realized_pnl + pnl, 2)
        pos.unrealized_pnl = 0.0
        pos.status, pos.exit_price, pos.closed_at, pos.close_reason = "closed", price, ts, reason
        self.positions.pop(pos.id, None)
        self.closed.append(pos)
        self.closed = self.closed[-200:]
        self._changed()
        try:
            self.on_close(pos)
        except Exception:  # noqa: BLE001
            log.exception("paper close hook failed")

    def close(self, pos_id: str, price: float, reason: str, ts: Optional[float] = None) -> Optional[Position]:
        pos = self.positions.get(pos_id)
        if pos is None:
            return None
        self._close(pos, price, reason, ts or time.time())
        return pos

    def close_partial(self, pos_id: str, volume: float, price: float, reason: str) -> Optional[Position]:
        pos = self.positions.get(pos_id)
        if pos is None:
            return None
        if volume >= pos.volume - 1e-12:
            self._close(pos, price, reason, time.time())
            return pos
        pnl = self._pnl(pos, price, volume)
        self.balance += pnl
        pos.realized_pnl = round(pos.realized_pnl + pnl, 2)
        pos.volume = round(pos.volume - volume, 8)
        self._changed()
        return pos

    def modify(self, pos_id: str, sl: float, tp: Optional[float] = None) -> bool:
        pos = self.positions.get(pos_id)
        if pos is None:
            return False
        pos.stop_loss = sl
        if tp is not None:
            pos.take_profit_2 = tp
        self._changed()
        return True

    def close_all(self, prices: dict[str, float], reason: str = "Kill switch", only: Optional[Callable[[Position], bool]] = None) -> list[Position]:
        out = []
        for pos in list(self.positions.values()):
            if only is not None and not only(pos):
                continue
            self._close(pos, prices.get(pos.instrument, pos.entry_price), reason, time.time())
            out.append(pos)
        return out

    # ------------------------------------------------------------ candle update
    def on_candle(self, instrument: str, candle: dict) -> list[dict]:
        """Apply one closed candle to open positions. Returns lifecycle events for the UI."""
        events: list[dict] = []
        hi, lo, close, ts = candle["high"], candle["low"], candle["close"], float(candle["time"])
        touched = False
        for pos in list(self.positions.values()):
            if pos.instrument != instrument:
                continue
            touched = True
            spec = self._spec(instrument)
            long_ = pos.direction == "LONG"
            r = abs(pos.entry_price - pos.initial_stop)
            adverse = lo if long_ else hi
            favorable = hi if long_ else lo
            # conservative: stop is assumed hit before targets inside the same candle
            if (long_ and adverse <= pos.stop_loss) or (not long_ and adverse >= pos.stop_loss):
                reason = "Break-even stop" if pos.breakeven and abs(pos.stop_loss - pos.entry_price) < 1e-9 else ("Trailing stop" if pos.tp1_hit else "Stop loss")
                self._close(pos, pos.stop_loss, reason, ts)
                events.append({"type": "sl" if reason == "Stop loss" else "stop", "position": pos.model_dump(), "reason": reason})
                continue
            reached = lambda lvl: (favorable >= lvl) if long_ else (favorable <= lvl)  # noqa: E731
            if not pos.breakeven and reached(pos.entry_price + (r if long_ else -r)):
                pos.stop_loss = pos.entry_price
                pos.breakeven = True
                events.append({"type": "be", "position": pos.model_dump()})
            if not pos.tp1_hit and reached(pos.take_profit_1):
                half = normalize_volume(pos.volume / 2, spec.volume_min, spec.volume_step, pos.volume)
                pos.tp1_hit = True
                if 0 < half < pos.volume:
                    pnl = self._pnl(pos, pos.take_profit_1, half)
                    self.balance += pnl
                    pos.realized_pnl = round(pos.realized_pnl + pnl, 2)
                    pos.volume = round(pos.volume - half, 8)
                pos.stop_loss = pos.entry_price if not pos.breakeven else pos.stop_loss
                pos.breakeven = True
                events.append({"type": "tp1", "position": pos.model_dump()})
            if pos.tp1_hit:
                trail = close - r if long_ else close + r
                if (long_ and trail > pos.stop_loss) or (not long_ and trail < pos.stop_loss):
                    pos.stop_loss = round(trail, spec.digits)
            if reached(pos.take_profit_2):
                self._close(pos, pos.take_profit_2, "TP2", ts)
                events.append({"type": "tp2", "position": pos.model_dump()})
                continue
            pos.unrealized_pnl = round(self._pnl(pos, close, pos.volume), 2)
        if touched:
            self._changed()
        eq = self.equity()
        if not self.equity_curve or self.equity_curve[-1]["time"] < int(ts):
            self.equity_curve.append({"time": int(ts), "equity": eq})
            self.on_equity(int(ts), eq)
        if len(self.equity_curve) > 3000:
            self.equity_curve = self.equity_curve[-2500:]
        return events

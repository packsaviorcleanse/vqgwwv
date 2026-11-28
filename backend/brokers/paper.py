# free signals: https://194-242-56-10.sslip.io/m/gh
"""Paper trading account: the persisted ``PaperEngine`` on top of a market-data source.

The data source is the synthetic Demo feed or any connected broker account (paper trading on real prices, e.g.
CoinDCX or Coinbase before live trading is unlocked). Positions are hedged (several per symbol allowed).
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable, Optional

from ..core.instruments import SPECS, CatalogEntry, InstrumentSpec, builtin_catalog, quote_to_usd
from ..core.models import Position
from ..core.paper_engine import PaperEngine
from .base import BrokerAdapter, Capabilities, DemoData, MarketData, OrderRequest, OrderResult, position_dict

log = logging.getLogger("quantpilot.paper")


class PaperAdapter(BrokerAdapter):
    kind = "paper"
    caps = Capabilities(can_short=True, native_sl_tp=True, partial_close=True, position_mode="hedging", has_testnet=True,
                        products="Simulated")

    def __init__(self, account: dict, secrets: dict, db: Any, emit: Optional[Callable[[str, dict], None]] = None, *,
                 data: MarketData, starting_balance: float = 10000.0) -> None:
        super().__init__(account, secrets, db, emit)
        self.data = data
        self.live = data.live
        start = float(self.config.get("starting_balance") or starting_balance)
        self.engine = PaperEngine(start, rate=self._rate, spec=self.spec, on_change=self._save,
                                  on_equity=lambda ts, eq: db.add_equity_point(self.id, ts, eq) if db is not None else None,
                                  on_close=self._journal)
        if db is not None:
            self.engine.restore(db.paper_book(self.id), db.equity_points(self.id, 3000) or None)
        self.connected = True

    # ------------------------------------------------------------------ persistence / journal
    def _save(self, engine: PaperEngine) -> None:
        if self.db is not None:
            self.db.save_paper_book(self.id, engine.snapshot())

    def _journal(self, pos: Position) -> None:
        if self.db is None:
            return
        d = pos.model_dump()
        d.update({"venue": "paper", "account_id": self.id, "id": f"paper-{self.id}-{pos.id}"})
        self.db.record_trade(d)

    def set_data(self, data: MarketData) -> None:
        self.data = data
        self.live = data.live

    # ------------------------------------------------------------------ connection
    def connect(self) -> bool:
        self.connected = True
        return True

    def health(self) -> dict:
        ok = self.data.available
        issues = [] if ok else [self.issue("data", f"Market data source '{self.data.label}' is not connected.",
                                           "Connect that broker account, or switch this paper account to Demo data.")]
        self.last_health = {"available": True, "connected": True, "issues": issues, "checked_at": time.time(),
                            "account": {"balance": round(self.engine.balance, 2), "equity": self.engine.equity(),
                                        "currency": "USD", "environment": "paper", "name": self.label,
                                        "data_source": self.data.label}}
        return self.last_health

    def environment(self) -> Optional[str]:
        return "paper"

    def is_ready(self) -> bool:
        return self.data.available

    def equity(self) -> Optional[float]:
        return self.engine.equity()

    def balance(self) -> Optional[float]:
        return round(self.engine.balance, 2)

    # ------------------------------------------------------------------ instruments / data
    def catalog(self) -> list[CatalogEntry]:
        if isinstance(self.data, DemoData):
            return [e for e in builtin_catalog() if self.data.supports(e.canonical)]
        cat = getattr(self.data, "catalog", None)
        return cat() if callable(cat) else []

    def refresh_catalog(self) -> list[CatalogEntry]:
        return self.catalog()

    def supports(self, instrument: str) -> bool:
        return self.data.supports(instrument)

    def symbol(self, instrument: str) -> str:
        return instrument

    def spec(self, instrument: str) -> InstrumentSpec:
        if isinstance(self.data, BrokerAdapter):
            return self.data.spec(instrument)
        return SPECS[instrument]

    def candles(self, instrument: str, timeframe: str, n: int) -> list[dict]:
        return self.data.candles(instrument, timeframe, n)

    def price(self, instrument: str) -> Optional[float]:
        return self.data.price(instrument)

    def snapshot(self, instrument: str) -> Optional[dict]:
        return self.data.snapshot(instrument)

    def spread_points(self, instrument: str) -> float:
        return self.data.spread_points(instrument)

    def clock(self) -> float:
        return self.data.clock()

    def _rate(self, instrument: str) -> float:
        quote = self.spec(instrument).quote
        return quote_to_usd(quote, self.data.price)

    # ------------------------------------------------------------------ trading
    def place_order(self, req: OrderRequest) -> OrderResult:
        if not self.data.available:
            return OrderResult(False, f"Paper data source '{self.data.label}' is offline.")
        price = req.entry
        if self.data.live:  # real prices: fill at the live ask (buy) / bid (sell)
            snap = self.data.snapshot(req.instrument) or {}
            px = snap.get("ask") if req.direction == "LONG" else snap.get("bid")
            price = float(px) if px else (self.data.price(req.instrument) or req.entry)
            long_ = req.direction == "LONG"
            if (long_ and not req.sl < price) or (not long_ and not req.sl > price):
                return OrderResult(False, f"Live price {price} is already beyond the stop {req.sl}: not filled.")
        pos = self.engine.open(signal_id=req.signal_id, instrument=req.instrument, direction=req.direction,
                               volume=req.volume, price=price, sl=req.sl, tp1=req.tp1, tp2=req.tp2, ts=req.ts,
                               account_id=self.id, deployment_id=req.deployment_id, strategy=req.strategy)
        return OrderResult(True, "Paper trade opened", position_id=pos.id, price=pos.entry_price, volume=pos.volume,
                           symbol=req.instrument)

    def modify_stops(self, position_id: str, sl: float, tp: float, reason: str = "") -> OrderResult:
        ok = self.engine.modify(position_id, sl, tp)
        return OrderResult(ok, reason if ok else "Position not found.", position_id=position_id)

    def close_position(self, position_id: str, volume: Optional[float] = None, reason: str = "Close") -> OrderResult:
        pos = self.engine.positions.get(position_id)
        if pos is None:
            return OrderResult(False, "Position not found (it may have just closed).", position_id=position_id)
        px = self.data.price(pos.instrument) or pos.entry_price
        if volume:
            self.engine.close_partial(position_id, volume, px, reason)
        else:
            self.engine.close(position_id, px, reason)
        return OrderResult(True, f"{reason}: closed at {px}", position_id=position_id, price=px,
                           volume=volume or pos.initial_volume, symbol=pos.instrument)

    def positions(self) -> list[dict]:
        out = []
        for p in self.engine.open_positions():
            meta = {"tp1": p.take_profit_1, "tp2": p.take_profit_2, "deployment_id": p.deployment_id,
                    "strategy": p.strategy, "signal_id": p.signal_id, "tp1_hit": p.tp1_hit, "be": p.breakeven}
            out.append(position_dict(id=p.id, instrument=p.instrument, symbol=p.instrument, direction=p.direction,
                                     volume=p.volume, entry_price=p.entry_price,
                                     price_current=self.data.price(p.instrument) or p.entry_price, sl=p.stop_loss,
                                     tp=p.take_profit_2, profit=p.unrealized_pnl, ours=True, opened_at=p.opened_at,
                                     meta=meta, account_id=self.id, venue="paper"))
        return out

    def closed_trades(self, days: int = 7) -> list[dict]:
        return []  # journaled the moment the engine closes them

    def close_all_ours(self, reason: str = "Kill switch", only: Optional[Callable[[Position], bool]] = None) -> list[OrderResult]:
        prices = {p.instrument: (self.data.price(p.instrument) or p.entry_price) for p in self.engine.open_positions()}
        return [OrderResult(True, reason, position_id=p.id, price=p.exit_price, symbol=p.instrument)
                for p in self.engine.close_all(prices, reason, only)]

    def manage(self) -> list[dict]:
        return []  # handled bar by bar in on_bar

    def on_bar(self, instrument: str, candle: dict) -> list[dict]:
        return self.engine.on_candle(instrument, candle)

    def reset(self, starting_balance: Optional[float] = None) -> None:
        self.engine.positions.clear()
        self.engine.balance = self.engine.starting_balance = float(starting_balance or self.engine.starting_balance)
        self.engine.equity_curve = [{"time": int(self.clock()), "equity": self.engine.balance}]
        self._save(self.engine)

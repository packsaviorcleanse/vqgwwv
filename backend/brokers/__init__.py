"""Broker adapters. ``build_adapter`` creates the right one for an account record."""
from __future__ import annotations

from typing import Any, Callable, Optional

from .base import (REAL_MONEY_ENVS, BrokerAdapter, Capabilities, DemoData, MarketData, OrderRequest, OrderResult,
                   position_dict)

BROKERS: dict[str, dict] = {
    "paper": {"label": "Paper trading", "fields": [], "secrets": [], "products": "Simulated (any instrument of its data source)"},
    "mt5": {"label": "MetaTrader 5", "fields": ["login", "server", "path"], "secrets": ["password"],
            "products": "CFDs: forex, metals, crypto, indices (whatever your broker offers)"},
    "delta": {"label": "Delta Exchange", "fields": ["region", "testnet"], "secrets": ["api_key", "api_secret"],
              "products": "Perpetual futures (long and short)"},
    "coindcx": {"label": "CoinDCX", "fields": [], "secrets": ["api_key", "api_secret"],
                "products": "USDT-margined perpetual futures (long and short)"},
    "coinbase": {"label": "Coinbase Advanced", "fields": [], "secrets": ["key_name", "private_key"],
                 "products": "Spot (long only)"},
}


def build_adapter(account: dict, secrets: dict, db: Any, emit: Optional[Callable[[str, dict], None]] = None, **kw) -> BrokerAdapter:
    kind = account["broker"]
    if kind == "paper":
        from .paper import PaperAdapter
        return PaperAdapter(account, secrets, db, emit, data=kw["data"], starting_balance=kw.get("starting_balance", 10000.0))
    if kind == "mt5":
        from .mt5 import MT5Adapter
        return MT5Adapter(account, secrets, db, emit, bridge=kw["bridge"], fallback_password=kw.get("fallback_password", ""))
    if kind == "delta":
        from .delta import DeltaAdapter
        return DeltaAdapter(account, secrets, db, emit, transport=kw.get("transport"))
    if kind == "coindcx":
        from .coindcx import CoinDCXAdapter
        return CoinDCXAdapter(account, secrets, db, emit, transport=kw.get("transport"))
    if kind == "coinbase":
        from .coinbase import CoinbaseAdapter
        return CoinbaseAdapter(account, secrets, db, emit, transport=kw.get("transport"))
    raise ValueError(f"Unknown broker {kind!r}")


__all__ = ["BROKERS", "build_adapter", "BrokerAdapter", "Capabilities", "DemoData", "MarketData", "OrderRequest",
           "OrderResult", "position_dict", "REAL_MONEY_ENVS"]

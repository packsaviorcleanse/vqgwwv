# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Strategy registry: every module in this folder that defines a ``Strategy`` subclass is a strategy.

Drop a new file here (copy ``_template.py``) and it appears in Settings and the Backtest Lab with no
other file edited. Modules whose name starts with ``_`` are skipped.
"""
from __future__ import annotations

import importlib
import inspect
import logging
import pkgutil

from .base import ParamSpec, Strategy, bar_seconds

log = logging.getLogger("quantpilot.strategies")

DEFAULT = "liquidity_sweep"


def _discover() -> dict[str, Strategy]:
    found: dict[str, Strategy] = {}
    for mod in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
        if mod.name.startswith("_") or mod.name == "base":
            continue
        module = importlib.import_module(f"{__name__}.{mod.name}")
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if issubclass(cls, Strategy) and cls is not Strategy and not inspect.isabstract(cls) and cls.__module__ == module.__name__:
                inst = cls()
                if not inst.key:
                    continue
                if not inst.instruments and not inst.asset_classes:
                    log.error("Strategy %r names no instruments (or asset_classes): ignored. Ask which pairs or tokens "
                              "it should trade and set ``instruments``.", inst.key)
                    continue
                if inst.key in found:
                    log.error("Duplicate strategy key %r in %s: ignored", inst.key, module.__name__)
                    continue
                found[inst.key] = inst
    return found


REGISTRY: dict[str, Strategy] = _discover()


def get(key: str) -> Strategy:
    return REGISTRY.get(key) or REGISTRY[DEFAULT]


__all__ = ["REGISTRY", "DEFAULT", "Strategy", "ParamSpec", "get", "bar_seconds"]

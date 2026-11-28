# free signals: https://194-242-56-10.sslip.io/m/gh
"""Backward-compatible re-exports: the random TEST scalper now lives in ``backend/strategies/test_scalper.py``."""
from __future__ import annotations

from ..strategies import REGISTRY
from ..strategies.test_scalper import TEST, ScalperParams, atr, random_setup, scalper_decision  # noqa: F401

STRATEGIES = {k: s.label for k, s in REGISTRY.items()}

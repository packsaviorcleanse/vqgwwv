# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Headless backtest for the add-strategy skill.

Usage (from the repo root, with the project's venv python):
    .venv/Scripts/python.exe .claude/skills/add-strategy/scripts/backtest.py [--strategy KEY] [--days 30] [--seed 42]

Runs every instrument the strategy supports on the synthetic Demo market and prints one JSON line per
instrument with trades, win rate, profit factor, max drawdown and return. Works before the plugin
upgrade (Liquidity Sweep only) and after it (any key in backend.strategies.REGISTRY).
"""
from __future__ import annotations

import argparse
import inspect
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from backend.core.backtest import run_backtest  # noqa: E402
from backend.core.risk import RiskRules  # noqa: E402

KEYS = ("trades", "win_rate", "profit_factor", "max_drawdown_pct", "return_pct", "net_pnl")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategy", default="liquidity_sweep")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--instrument", action="append", help="limit to one or more instruments")
    a = ap.parse_args()

    try:  # after the plugin upgrade
        from backend.strategies import REGISTRY  # type: ignore
    except ImportError:
        REGISTRY = None

    if REGISTRY is None:
        if a.strategy != "liquidity_sweep":
            print(f"No plugin registry yet (backend/strategies/ missing): cannot backtest '{a.strategy}'.", file=sys.stderr)
            return 2
        from backend.core.strategy import StrategyParams
        strategy_arg, instruments = StrategyParams(), ("XAUUSD", "BTCUSD")
    else:
        if a.strategy not in REGISTRY:
            print(f"Unknown strategy '{a.strategy}'. Known: {', '.join(sorted(REGISTRY))}", file=sys.stderr)
            return 2
        strategy_arg = REGISTRY[a.strategy]
        instruments = tuple(getattr(strategy_arg, "instruments", ("XAUUSD", "BTCUSD")))

    # pass by keyword when the signature names it, so the script survives the Part 1 refactor
    names = list(inspect.signature(run_backtest).parameters)
    fourth = names[3] if len(names) > 3 else "params"
    for inst in a.instrument or instruments:
        res = run_backtest(inst, a.days, RiskRules(), **{fourth: strategy_arg}, seed=a.seed)
        stats = res.get("stats", {})
        print(json.dumps({"strategy": a.strategy, "instrument": inst, "days": a.days, "seed": a.seed,
                          **{k: stats.get(k) for k in KEYS}}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

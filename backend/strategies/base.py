# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Strategy plugin interface. A strategy is only rules that turn candles into a ``Setup``.

It never places orders and cannot skip AEGIS: every setup still goes through the Analyst,
the Guardian (``core/risk.py``) and the Executioner, exactly like the Liquidity Sweep.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from typing import Any, Optional

import pandas as pd

from ..core.models import AnalystDecision, Setup, SweepDetails, TradePlan

TIMEFRAME_SECONDS: dict[str, int] = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400}
PANDAS_RULE: dict[str, str] = {"M1": "1min", "M5": "5min", "M15": "15min", "M30": "30min", "H1": "1h", "H4": "4h"}


@dataclass
class ParamSpec:
    """One setting shown as a slider in Settings, with safe bounds."""

    default: float
    min: float
    max: float
    step: float
    label: str
    help: str = ""
    integer: bool = False
    basic: bool = False  # shown in Beginner mode

    def to_dict(self) -> dict:
        return asdict(self)


class Strategy(ABC):
    """Base class every strategy in ``backend/strategies/`` derives from."""

    key: str = ""                       # unique id, snake_case: "ema_pullback"
    label: str = ""                     # shown in Settings: "EMA Pullback (15-minute)"
    description: str = ""               # one or two plain-English sentences
    timeframe: str = "M5"               # M1 | M5 | M15 | H1: the bar the strategy closes on
    # REQUIRED: the canonical symbols this strategy is written for ("XAUUSD", "EURUSD", "ETHUSD"...). Users can only
    # activate it on these. A generic strategy (distances in ATR or %, no symbol-specific numbers) may instead list
    # whole asset classes in ``asset_classes``: "forex", "metal", "crypto", "index". The registry rejects a strategy
    # that names neither.
    instruments: tuple[str, ...] = ()
    asset_classes: tuple[str, ...] = ()
    history_bars: int = 300             # bars needed before detect() can fire
    load_bars: int = 3000               # bars the Scout loads from MT5 on the strategy's timeframe
    warmup_days: int = 0                # extra synthetic history the backtester rolls before the test window
    prepare_every: int = 24             # backtest: re-run prepare() every N bars (and whenever it returned nothing)
    demo_only: bool = False             # True = refused on REAL accounts
    uses_ai_judge: bool = True          # False = skip the Analyst (e.g. purely mechanical systems)
    fixed_lot_test: bool = False        # only the random test scalper: its own minimum-lot, demo-only Guardian gate
    params: dict[str, ParamSpec] = {}

    def supports_instrument(self, instrument: str) -> bool:
        """True if users may activate this strategy on ``instrument`` (canonical symbol)."""
        if instrument in self.instruments:
            return True
        if self.asset_classes:
            from ..core.instruments import asset_class_of
            return asset_class_of(instrument) in self.asset_classes
        return False

    # ------------------------------------------------------------------ parameters
    def default_params(self) -> dict[str, float]:
        return {k: (int(s.default) if s.integer else float(s.default)) for k, s in self.params.items()}

    def coerce(self, values: dict) -> dict[str, float]:
        """Defaults overlaid with known keys from ``values`` (unknown keys are ignored)."""
        out = self.default_params()
        for k, v in (values or {}).items():
            if k in self.params:
                out[k] = int(round(float(v))) if self.params[k].integer else float(v)
        return out

    def validate_params(self, values: dict, rules: Any = None) -> list[str]:
        """Bounds check for every ParamSpec, then the strategy's own cross-field rules."""
        errs: list[str] = []
        for k, v in (values or {}).items():
            spec = self.params.get(k)
            if spec is None:
                continue
            try:
                x = float(v)
            except (TypeError, ValueError):
                errs.append(f"{spec.label} must be a number.")
                continue
            if not spec.min - 1e-9 <= x <= spec.max + 1e-9:
                errs.append(f"{spec.label} must be between {spec.min:g} and {spec.max:g}.")
        if errs:
            return errs
        return self.check_params(self.coerce(values), rules)

    def check_params(self, p: dict, rules: Any = None) -> list[str]:
        """Cross-field validation (e.g. min below max). Override when needed."""
        return []

    # ------------------------------------------------------------------ rules
    def prepare(self, df: pd.DataFrame, i: int, instrument: str, p: dict, mode: str = "live") -> dict:
        """Optional context (levels, zones, indicator series) for bar ``i``. Called before detect().

        ``mode`` is "live" or "backtest". Only rows ``0..i`` may influence the result.
        """
        return {}

    @abstractmethod
    def detect(self, df: pd.DataFrame, i: int, instrument: str, p: dict, ctx: dict) -> list[Setup]:
        """Return setups whose signal candle is bar ``i``. Must use bars <= i only (no look-ahead)."""

    def rank(self, setup: Setup) -> Any:
        """Sort key to pick the best of several setups on the same bar (higher is better)."""
        return setup.features.get("score", 0)

    def describe(self, setup: Setup) -> tuple[str, float]:
        """One-line Hunter summary and a 0..1 confidence shown in the agent trace."""
        return (f"{setup.direction} candidate @ {setup.entry_price} · SL {setup.stop_loss} · "
                f"TP1 {setup.take_profit_1} · TP2 {setup.take_profit_2}", float(setup.features.get("confidence", 0.5)))

    def scan_message(self) -> str:
        return f"Scanning: no {self.label} setup on the last close."

    # ------------------------------------------------------------------ judge
    def explain(self, setup: Setup) -> str:
        """Plain-English reason used when no AI key is set (the rule-based judge)."""
        return f"{self.label}: {setup.direction} signal."

    def judge_prompt(self) -> str:
        """Extra instructions for the AI judge: what a good vs. weak signal looks like."""
        return ""

    def rule_decision(self, setup: Setup) -> AnalystDecision:
        """Deterministic judge used without an AI key, in backtests and when ``uses_ai_judge`` is False."""
        conf = int(max(1, min(10, round(float(setup.features.get("confidence_score", 7))))))
        return AnalystDecision(
            instrument=setup.instrument, bias="BULLISH_SWEEP_LONG" if setup.direction == "LONG" else "BEARISH_SWEEP_SHORT",
            confidence_score=conf, htf_level_targeted=f"{setup.level.name} @ {setup.level.price:.2f}",
            sweep_details=SweepDetails(extension_depth="n/a", displacement_quality=str(setup.features.get("trigger", "n/a"))),
            trade_plan=TradePlan(entry_price=setup.entry_price, stop_loss=setup.stop_loss, take_profit_1=setup.take_profit_1,
                                 take_profit_2=setup.take_profit_2, risk_reward_ratio=setup.risk_reward_ratio),
            reasoning=self.explain(setup), invalidation_conditions=self.invalidation(setup),
        )

    def invalidation(self, setup: Setup) -> list[str]:
        return [f"Stop-loss {setup.stop_loss} hit", "High-impact news"]

    # ------------------------------------------------------------------ execution hints
    def order_meta(self, p: dict) -> tuple[Optional[dict], float]:
        """(extra metadata stored with an MT5 order, per-signal cooldown seconds for the bridge)."""
        return None, 60.0

    def info(self, values: Optional[dict] = None) -> dict:
        """What the API serves to the UI."""
        return {"key": self.key, "label": self.label, "description": self.description, "timeframe": self.timeframe,
                "instruments": list(self.instruments), "asset_classes": list(self.asset_classes), "demo_only": self.demo_only, "uses_ai_judge": self.uses_ai_judge,
                "params": {k: s.to_dict() for k, s in self.params.items()},
                "values": self.coerce(values or {})}


def bar_seconds(timeframe: str) -> int:
    return TIMEFRAME_SECONDS.get(timeframe, 300)


def resample_closed(df: pd.DataFrame, timeframe: str, base_seconds: int = 300) -> pd.DataFrame:
    """Resample a base-timeframe frame to ``timeframe`` and keep only bars that have fully closed.

    The last bucket is dropped while it is still forming, so a resampled frame never contains a bar whose
    close lies in the future of the newest base bar. ``time`` is the bucket's open time (unix seconds).
    """
    tf = bar_seconds(timeframe)
    if tf <= base_seconds or df.empty:
        return df
    out = df.resample(PANDAS_RULE[timeframe], label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna()
    epoch = pd.Timestamp(0, tz="UTC")
    out.insert(0, "time", ((out.index - epoch) // pd.Timedelta(seconds=1)).astype("int64"))
    last_base = int(df["time"].iloc[-1])
    if len(out) and last_base + base_seconds < int(out["time"].iloc[-1]) + tf:
        out = out.iloc[:-1]
    return out

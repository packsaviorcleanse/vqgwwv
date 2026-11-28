"""TEMPLATE: copy this file to ``backend/strategies/<your_key>.py`` and fill it in.

Files whose name starts with "_" are ignored by the registry, so this template never runs.
Once copied (and renamed), the strategy appears in Settings and the Backtest Lab with no other file edited.

Rules every strategy must follow (see docs/ADDING_STRATEGIES.md, "AI checklist"):
- detect(df, i, ...) reads rows 0..i only. Use causal indicators (ewm(adjust=False), rolling windows ending at i).
- Every Setup has exact entry, SL, TP1 and TP2 rounded to SPECS[instrument].digits, with valid geometry
  (LONG: SL < entry < TP1 <= TP2; SHORT mirrored). Return [] rather than a broken setup.
- ``instruments`` is REQUIRED: the canonical symbols this strategy trades (ask the user "which pairs or tokens?").
  A generic strategy may instead set ``asset_classes`` (forex, metal, crypto, index), but then every distance
  must be in ATR or percent. The registry refuses a strategy that names neither.
- Distances: XAUUSD in pips (SPECS["XAUUSD"].pip_size) or ATR; crypto in percent or ATR; forex in pips
  (get_spec(instrument).pip_size) or ATR. Never a raw price distance that only fits one instrument.
- signal_id = f"{key}-{instrument}-{signal_bar_time}" so AEGIS's duplicate check works.
- Tunable numbers go in ``params`` as ParamSpec with safe bounds. No magic numbers in the logic.
- Never place orders here and never touch core/risk.py: every Setup still goes through AEGIS.
"""
from __future__ import annotations

import pandas as pd

from ..core.indicators import SPECS, session_for
from ..core.models import LiquidityLevel, Setup
from .base import ParamSpec, Strategy


class MyStrategy(Strategy):
    key = "my_strategy"                       # unique, snake_case; also the file name
    label = "My Strategy (15-minute)"
    description = "One or two plain-English sentences: what it trades and why."
    timeframe = "M15"                         # M1 | M5 | M15 | H1 (Demo data is 5M; slower bars are built from it)
    instruments = ("XAUUSD", "BTCUSD")       # REQUIRED: canonical symbols, e.g. ("EURUSD", "GBPUSD") or ("ETHUSD",)
    # asset_classes = ("forex",)              # alternative to a fixed list: any instrument of these classes
    history_bars = 250                        # bars needed before detect() can fire
    load_bars = 1500                          # bars the Scout loads on MT5 (and the Demo feed provides)
    warmup_days = 0                           # extra history the backtester rolls before the test window
    params = {
        "ema_len": ParamSpec(50, 10, 200, 1, "EMA length", "Trend EMA on close.", integer=True, basic=True),
        "sl_atr": ParamSpec(1.0, 0.2, 3.0, 0.1, "SL buffer (ATR)", "Stop distance beyond the signal candle."),
        "tp1_r": ParamSpec(2.0, 1.0, 5.0, 0.1, "TP1 (R)", "Must be at or above AEGIS's minimum RR."),
        "tp2_r": ParamSpec(3.0, 1.0, 8.0, 0.1, "TP2 (R)", "Second target."),
    }

    def check_params(self, p: dict, rules=None) -> list[str]:
        return ["TP2 must be at or beyond TP1."] if p["tp2_r"] < p["tp1_r"] else []

    def prepare(self, df: pd.DataFrame, i: int, instrument: str, p: dict, mode: str = "live") -> dict:
        return {}  # optional: levels, zones; return {"summary": "..."} to show a line in the Cartographer

    def detect(self, df: pd.DataFrame, i: int, instrument: str, p: dict, ctx: dict) -> list[Setup]:
        if i < self.history_bars:
            return []
        close = df["close"].iloc[: i + 1]
        ema = close.ewm(span=int(p["ema_len"]), adjust=False).mean()
        hi, lo, c = df["high"].iloc[: i + 1], df["low"].iloc[: i + 1], close
        tr = pd.concat([hi - lo, (hi - c.shift()).abs(), (lo - c.shift()).abs()], axis=1).max(axis=1)
        atr = float(tr.ewm(alpha=1 / 14, adjust=False).mean().iloc[-1])
        o_i, c_i = float(df["open"].iloc[i]), float(c.iloc[-1])
        if not (c_i > ema.iloc[-1] and c_i > o_i and atr > 0):  # <- your LONG rules here
            return []
        digits = SPECS[instrument].digits
        entry = c_i
        sl = float(lo.iloc[-1]) - p["sl_atr"] * atr
        risk = entry - sl
        tp1, tp2 = entry + p["tp1_r"] * risk, entry + p["tp2_r"] * risk
        if not (sl < entry < tp1 <= tp2):
            return []
        t = int(df["time"].iloc[i])
        return [Setup(
            signal_id=f"{self.key}-{instrument}-{t}", strategy=self.key, instrument=instrument, direction="LONG",
            level=LiquidityLevel(name=f"{self.key.upper()}_LONG", price=round(entry, digits), side="low"),
            confirm_time=t, entry_price=round(entry, digits), stop_loss=round(sl, digits),
            take_profit_1=round(tp1, digits), take_profit_2=round(tp2, digits),
            risk_reward_ratio=round(p["tp1_r"], 2), session=session_for(t),
            features={"atr": round(atr, 4), "confidence_score": 7},
        )]

    def explain(self, setup: Setup) -> str:
        return f"{self.label}: {setup.direction} because ... (plain English, at most 3 sentences)."

    def judge_prompt(self) -> str:
        return "What makes a signal of this strategy strong vs. weak, for the AI judge."

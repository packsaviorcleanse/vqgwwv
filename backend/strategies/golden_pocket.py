# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Golden Pocket: trend pullback to the 0.618-0.705 Fibonacci retracement, with the H4 trend.

Brief: docs/strategies/golden_pocket.md. Signals close on M15 bars; the trend filter reads closed H4 bars.

LONG (SHORT is the exact mirror):
1. Trend: on the last CLOSED H4 bar, close > EMA50 > EMA200.
2. Swing: the latest confirmed fractal swing high (``pivot_bars`` each side) that broke structure (higher than the
   swing high before it) and has not been exceeded since. Swing low = lowest low from that previous swing high to
   the new one. Skip swings smaller than ``min_swing_atr`` x ATR(14).
3. Zone: price has dipped to the 0.618 retracement (the golden pocket is 0.618-0.705, 0.786 is the last line) and
   no candle since the swing high has CLOSED at or beyond 0.786 (that kills the swing). The pocket must have been
   touched within the last ``touch_window`` bars.
4. Confirmation on the signal bar: bullish engulfing, OR a rejection wick (lower wick >= ``wick_body_mult`` x body,
   close in the upper half), OR a close above the highs of the previous ``lh_lookback`` bars (the minor lower-high).
   Only the first valid confirmation per swing trades.
5. Entry = signal close. SL = the further of the 0.786 level and the pullback low, minus ``sl_buffer_atr`` x ATR.
   TP1 = the swing high (0 level; the app closes 50% there and moves the stop to break-even). TP2 = the
   ``tp2_extension`` extension (1.272 by default). Skip when reward:risk to TP1 is below ``min_rr``.
6. Filters: London / New York sessions only; no signal within ``news_buffer_min`` of a high-impact USD event
   (``data/usd_news.json``).
Confluence (scored, not required): prior swing level, the M15 EMA50, or a round number (gold: $x00 / $x50) in the zone.

Implementation note: SHORT setups run the LONG logic on a price-mirrored copy of the bars (high <-> -low, etc.),
so both directions share one code path and cannot drift apart.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from ..core.indicators import SPECS, session_for
from ..core.models import LiquidityLevel, Setup
from .base import ParamSpec, Strategy, bar_seconds

log = logging.getLogger("quantpilot.golden_pocket")

NEWS_FILE = Path(__file__).resolve().parent / "data" / "usd_news.json"
H4 = 14400
ROUND_STEP = {"XAUUSD": 50.0, "BTCUSD": 1000.0}  # "round number" grid per instrument
ALLOWED_SESSIONS = ("LONDON", "NEW_YORK")
FIB_TOP, FIB_POCKET_LOW, FIB_LAST = 0.618, 0.705, 0.786


def load_news(path: Path = NEWS_FILE) -> np.ndarray:
    """High-impact USD event times (unix seconds, sorted). A missing or broken file means no blackout."""
    try:
        rows = json.loads(path.read_text(encoding="utf-8")).get("events", [])
        ts = [datetime.strptime(r["utc"], "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc).timestamp() for r in rows]
        return np.array(sorted(ts), dtype="int64")
    except Exception as exc:  # noqa: BLE001 - never crash the desk over the calendar
        log.warning("News calendar unreadable (%s): news blackout disabled", exc)
        return np.array([], dtype="int64")


def _pivots(h: np.ndarray, lo: np.ndarray, n: int) -> tuple[np.ndarray, np.ndarray]:
    """Fractal pivots: bar k is a swing high if its high is the unique max of k-n..k+n (confirmed at bar k+n)."""
    size = len(h)
    ph = np.zeros(size, dtype=bool)
    pl = np.zeros(size, dtype=bool)
    for k in range(n, size - n):
        wh, wl = h[k - n: k + n + 1], lo[k - n: k + n + 1]
        ph[k] = h[k] == wh.max() and int((wh == h[k]).sum()) == 1
        pl[k] = lo[k] == wl.min() and int((wl == lo[k]).sum()) == 1
    return ph, pl


class GoldenPocket(Strategy):
    key = "golden_pocket"
    label = "Golden Pocket Pullback (15-minute)"
    description = ("Trend pullback: with the H4 50/200 EMA trend, buy (sell) the first confirmed rejection of the 0.618-0.705 "
                   "Fibonacci retracement of a break-of-structure swing. TP1 at the swing extreme, TP2 at the 1.272 extension.")
    timeframe = "M15"
    instruments = ("XAUUSD",)
    history_bars = 3200        # 200 H4 bars of M15 history before the EMA200 trend filter is trusted
    load_bars = 3600           # ~37 days of M15 bars from MT5 (and the Demo feed)
    warmup_days = 38           # backtester: roll this much history before the test window
    prepare_every = 10 ** 9    # backtest: indicators are causal, so one pass over the frame is enough
    params = {
        "ema_fast": ParamSpec(50, 20, 100, 1, "H4 fast EMA", "Trend filter: close above this EMA, and it above the slow one (longs).", integer=True),
        "ema_slow": ParamSpec(200, 100, 300, 10, "H4 slow EMA", "Trend filter slow EMA, on closed 4-hour bars.", integer=True),
        "pivot_bars": ParamSpec(2, 1, 5, 1, "Swing pivot bars each side", "2 = a 5-bar fractal: the swing bar's high (low) beats 2 bars on each side.", integer=True),
        "min_swing_atr": ParamSpec(1.5, 0.5, 5.0, 0.1, "Min swing size (× ATR)", "Skip swings smaller than this many ATR(14): small swings give noisy levels.", basic=True),
        "max_pullback_bars": ParamSpec(48, 8, 160, 4, "Max pullback length (bars)", "Forget a swing if no entry came within this many bars after its extreme (48 = 12 hours)."),
        "touch_window": ParamSpec(3, 1, 8, 1, "Zone touch window (bars)", "The confirmation must come within this many bars of price touching the 0.618 level.", integer=True),
        "wick_body_mult": ParamSpec(2.0, 1.0, 5.0, 0.1, "Rejection wick × body", "A rejection candle's wick into the zone must be at least this many times its body."),
        "lh_lookback": ParamSpec(3, 2, 10, 1, "Minor lower-high lookback (bars)", "Break of the minor lower-high = close above the highs of this many previous bars.", integer=True),
        "sl_buffer_atr": ParamSpec(0.5, 0.0, 2.0, 0.1, "SL buffer (× ATR)", "Added beyond the 0.786 level or the pullback extreme to absorb stop hunts.", basic=True),
        "tp2_extension": ParamSpec(1.272, 1.1, 2.0, 0.001, "TP2 Fibonacci extension", "1.272 by default; 1.618 for a runner target."),
        "min_rr": ParamSpec(2.0, 1.0, 5.0, 0.1, "Min reward:risk to TP1", "Skip the trade when TP1 (the swing extreme) is closer than this many R.", basic=True),
        "news_buffer_min": ParamSpec(30, 0, 120, 5, "News blackout (± minutes)", "No signals this close to NFP, CPI or FOMC (edit backend/strategies/data/usd_news.json).", integer=True, basic=True),
        "atr_len": ParamSpec(14, 5, 50, 1, "ATR length", "ATR on the signal timeframe, used for swing size and the stop buffer.", integer=True),
    }

    def __init__(self) -> None:
        self.news = load_news()

    def check_params(self, p: dict, rules=None) -> list[str]:
        errs = []
        if p["ema_fast"] >= p["ema_slow"]:
            errs.append("The fast EMA must be shorter than the slow EMA.")
        if rules is not None and p["min_rr"] < rules.min_rr:
            errs.append(f"Min reward:risk cannot be below the Guardian's minimum (1:{rules.min_rr:g}): AEGIS would veto every trade.")
        return errs

    # ------------------------------------------------------------------ indicators (causal)
    def prepare(self, df: pd.DataFrame, i: int, instrument: str, p: dict, mode: str = "live") -> dict:
        arr = self._arrays(df, p)
        out = {"arrays": arr}
        if mode == "live" and len(df):
            k = min(i, len(df) - 1)
            tr = int(arr["trend"][k])
            word = {1: "UP: longs only", -1: "DOWN: shorts only", 0: "no clear trend: standing aside"}[tr]
            hp = int(arr["h4_pos"][k])
            if hp < 0 or hp + 1 < int(p["ema_slow"]):
                out["summary"] = f"H4 trend: not enough history yet ({max(0, hp + 1)} of {int(p['ema_slow'])} closed H4 bars)."
            else:
                out["summary"] = (f"H4 trend {word} (close {arr['h4_close'][hp]:.2f}, EMA{int(p['ema_fast'])} {arr['h4_fast'][hp]:.2f}, "
                                  f"EMA{int(p['ema_slow'])} {arr['h4_slow'][hp]:.2f}).")
            out["trend"] = tr
        return out

    def _arrays(self, df: pd.DataFrame, p: dict) -> dict:
        tf = bar_seconds(self.timeframe)
        o, h, lo, c = (df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
        t = df["time"].to_numpy(dtype="int64")
        prev_c = np.concatenate([[c[0]], c[:-1]]) if len(c) else c
        tr = np.maximum.reduce([h - lo, np.abs(h - prev_c), np.abs(lo - prev_c)]) if len(c) else c
        atr = pd.Series(tr).ewm(alpha=1 / int(p["atr_len"]), adjust=False).mean().to_numpy()
        ema_ltf = pd.Series(c).ewm(span=50, adjust=False).mean().to_numpy()
        # H4 bars from the signal bars; a bar is usable at signal bar i only once it has closed (end <= close of i)
        h4 = pd.DataFrame({"t": t // H4 * H4, "c": c}).groupby("t", sort=True)["c"].last()
        h4_t, h4_c = h4.index.to_numpy(dtype="int64"), h4.to_numpy(dtype=float)
        fast = pd.Series(h4_c).ewm(span=int(p["ema_fast"]), adjust=False).mean().to_numpy()
        slow = pd.Series(h4_c).ewm(span=int(p["ema_slow"]), adjust=False).mean().to_numpy()
        h4_pos = np.searchsorted(h4_t + H4, t + tf, side="right") - 1
        h4_trend = np.where((h4_c > fast) & (fast > slow), 1, np.where((h4_c < fast) & (fast < slow), -1, 0))
        enough = h4_pos + 1 >= int(p["ema_slow"])
        trend = np.where(enough & (h4_pos >= 0), h4_trend[np.clip(h4_pos, 0, None)] if len(h4_trend) else 0, 0)
        n = int(p["pivot_bars"])
        ph, pl = _pivots(h, lo, n)
        return {"o": o, "h": h, "l": lo, "c": c, "t": t, "atr": atr, "ema": ema_ltf, "ph": ph, "pl": pl, "trend": trend,
                "h4_pos": h4_pos, "h4_close": h4_c, "h4_fast": fast, "h4_slow": slow}

    @staticmethod
    def _mirror(a: dict) -> dict:
        """Price-mirrored bars: a SHORT in ``a`` is a LONG in the mirror."""
        return {**a, "o": -a["o"], "h": -a["l"], "l": -a["h"], "c": -a["c"], "ema": -a["ema"], "ph": a["pl"], "pl": a["ph"],
                "trend": -a["trend"]}

    # ------------------------------------------------------------------ rules
    def detect(self, df: pd.DataFrame, i: int, instrument: str, p: dict, ctx: dict) -> list[Setup]:
        if instrument not in self.instruments or i < 10:
            return []
        arr = ctx.get("arrays")
        if arr is None or len(arr["c"]) <= i or len(arr["c"]) != len(df):
            arr = self._arrays(df, p)
        out: list[Setup] = []
        for direction, view in (("LONG", arr), ("SHORT", self._mirror(arr))):
            res = self._first_signal(view, i, p, instrument)
            if res is not None:
                out.append(self._to_setup(res, direction, instrument, p))
        return out

    def _first_signal(self, a: dict, i: int, p: dict, instrument: str) -> Optional[dict]:
        """The signal at bar i, only if no earlier bar already signalled on the same swing."""
        res = self._core(a, i, p, instrument)
        if res is None:
            return None
        for m in range(res["kh"] + 1, i):
            earlier = self._core(a, m, p, instrument)
            if earlier is not None and earlier["kh"] == res["kh"]:
                return None
        return res

    def _core(self, a: dict, i: int, p: dict, instrument: str) -> Optional[dict]:
        """LONG rules evaluated on bar i of view ``a`` (mirrored for shorts). Reads rows 0..i only."""
        if a["trend"][i] != 1:
            return None
        o, h, lo, c, atr = a["o"], a["h"], a["l"], a["c"], a["atr"]
        n = int(p["pivot_bars"])
        highs = np.flatnonzero(a["ph"][: max(0, i - n + 1)])  # pivots confirmed by bar i
        if len(highs) < 2:
            return None
        kh = prev = None
        for idx in range(len(highs) - 1, 0, -1):  # latest swing high that broke structure
            if h[highs[idx]] > h[highs[idx - 1]]:
                kh, prev = int(highs[idx]), int(highs[idx - 1])
                break
        if kh is None or i <= kh or i - kh > int(p["max_pullback_bars"]):
            return None
        top = h[kh]
        if h[kh + 1: i + 1].max() >= top:  # the leg extended: wait for a new swing
            return None
        kl = prev + int(np.argmin(lo[prev: kh + 1]))
        bottom = lo[kl]
        rng = top - bottom
        a_i = float(atr[i])
        if a_i <= 0 or rng < float(p["min_swing_atr"]) * a_i:
            return None

        def lvl(f: float) -> float:
            return top - f * rng

        if c[kh + 1: i + 1].min() <= lvl(FIB_LAST):  # a close at/through 0.786: structure probably broken
            return None
        touches = np.flatnonzero(lo[kh + 1: i + 1] <= lvl(FIB_TOP))
        if not len(touches):
            return None
        last_touch = kh + 1 + int(touches[-1])
        if i - last_touch >= int(p["touch_window"]):
            return None

        # confirmation candle
        body = abs(c[i] - o[i])
        rng_i = h[i] - lo[i]
        engulf = c[i - 1] < o[i - 1] and c[i] > o[i] and c[i] >= o[i - 1] and o[i] <= c[i - 1]
        wick = min(o[i], c[i]) - lo[i]
        reject = rng_i > 0 and wick >= float(p["wick_body_mult"]) * body and (c[i] - lo[i]) >= 0.5 * rng_i and wick > 0
        lb = int(p["lh_lookback"])
        start = max(kh + 1, i - lb)
        lh_break = i - start >= 2 and c[i] > h[start:i].max() and c[i] > o[i]
        trigger = "engulfing" if engulf else "rejection wick" if reject else "lower-high break" if lh_break else None
        if trigger is None:
            return None

        # filters
        t_i = int(a["t"][i])
        if session_for(t_i) not in ALLOWED_SESSIONS:
            return None
        close_ts = t_i + bar_seconds(self.timeframe)
        buf = int(p["news_buffer_min"]) * 60
        if buf and len(self.news):
            j = int(np.searchsorted(self.news, close_ts - buf, side="left"))
            if j < len(self.news) and self.news[j] <= close_ts + buf:
                return None

        entry = float(c[i])
        pull_low = float(lo[kh + 1: i + 1].min())
        sl = min(lvl(FIB_LAST), pull_low) - float(p["sl_buffer_atr"]) * a_i
        tp1 = float(top)
        tp2 = top + (float(p["tp2_extension"]) - 1.0) * rng
        if not (sl < entry < tp1 < tp2):
            return None
        rr = (tp1 - entry) / (entry - sl)
        if rr + 1e-9 < float(p["min_rr"]):
            return None

        # confluence inside the pocket (0.618-0.786 band, padded by 0.25 ATR)
        band_lo, band_hi = lvl(FIB_LAST) - 0.25 * a_i, lvl(FIB_TOP) + 0.25 * a_i
        conf: list[str] = []
        if band_lo <= a["ema"][i] <= band_hi:
            conf.append("M15 EMA50")
        step = ROUND_STEP.get(instrument, 0.0)
        if step and np.ceil(band_lo / step) * step <= band_hi:  # a multiple of the grid lies inside the band
            conf.append(f"round number (${step:g} grid)")
        older = [k for k in np.flatnonzero(a["ph"][: max(0, prev - n + 1)])[-12:]]
        older += [k for k in np.flatnonzero(a["pl"][: max(0, prev - n + 1)])[-12:]]
        if any(band_lo <= (h[k] if a["ph"][k] else lo[k]) <= band_hi for k in older):
            conf.append("prior swing level")

        return {"kh": kh, "kl": kl, "i": i, "top": float(top), "bottom": float(bottom), "range": float(rng), "atr": a_i,
                "entry": entry, "sl": float(sl), "tp1": tp1, "tp2": float(tp2), "rr": float(rr), "trigger": trigger,
                "pull_low": pull_low, "confluence": conf, "t": t_i, "t_high": int(a["t"][kh]), "t_low": int(a["t"][kl]),
                "pocket": (lvl(FIB_TOP), lvl(FIB_POCKET_LOW)), "last_line": lvl(FIB_LAST)}

    def _to_setup(self, r: dict, direction: str, instrument: str, p: dict) -> Setup:
        """Turn a (possibly mirrored) result into a Setup with real prices."""
        sgn = 1.0 if direction == "LONG" else -1.0
        d = SPECS[instrument].digits

        def px(x: float) -> float:
            return round(float(sgn * x), d)

        pocket_hi, pocket_lo = px(r["pocket"][0]), px(r["pocket"][1])
        swing_hi, swing_lo = (px(r["top"]), px(r["bottom"])) if direction == "LONG" else (px(r["bottom"]), px(r["top"]))
        return Setup(
            signal_id=f"GP-{instrument}-{r['t']}", strategy=self.key, instrument=instrument, direction=direction,  # type: ignore[arg-type]
            level=LiquidityLevel(name=f"GP_{direction}", price=round((pocket_hi + pocket_lo) / 2, d),
                                 side="low" if direction == "LONG" else "high", strength=1 + len(r["confluence"])),
            confirm_time=r["t"], sweep_time=r["t_high"], sweep_extreme=px(r["pull_low"]),
            entry_price=px(r["entry"]), stop_loss=px(r["sl"]), take_profit_1=px(r["tp1"]), take_profit_2=px(r["tp2"]),
            risk_reward_ratio=round(r["rr"], 2), session=session_for(r["t"]),
            extension_unit="pips" if instrument == "XAUUSD" else "pct",
            features={
                "trigger": r["trigger"], "confluence": r["confluence"], "score": round(r["rr"] + len(r["confluence"]), 3),
                "confidence": min(1.0, 0.5 + 0.15 * len(r["confluence"])),
                "confidence_score": min(10, 7 + len(r["confluence"])),
                "swing_high": swing_hi, "swing_low": swing_lo, "swing_atr": round(r["range"] / r["atr"], 2),
                "pocket": [min(pocket_hi, pocket_lo), max(pocket_hi, pocket_lo)], "last_line_0786": px(r["last_line"]),
                "atr": round(r["atr"], 4), "tp2_extension": float(p["tp2_extension"]),
            },
        )

    # ------------------------------------------------------------------ judge
    def rank(self, setup: Setup):
        return setup.features.get("score", 0)

    def describe(self, setup: Setup) -> tuple[str, float]:
        f = setup.features
        conf = ", ".join(f.get("confluence") or []) or "none"
        return ((f"{setup.direction} golden pocket {f['pocket'][0]}-{f['pocket'][1]} · {f['trigger']} · swing "
                 f"{f['swing_low']}-{f['swing_high']} ({f['swing_atr']}× ATR) · R:R 1:{setup.risk_reward_ratio:g} · confluence: {conf}"),
                float(f.get("confidence", 0.5)))

    def scan_message(self) -> str:
        return "Scanning: no confirmed golden-pocket rejection on the last M15 close."

    def explain(self, setup: Setup) -> str:
        f = setup.features
        side = "up" if setup.direction == "LONG" else "down"
        conf = ", ".join(f.get("confluence") or [])
        return (f"The H4 trend is {side} and price pulled back into the {f['pocket'][0]}-{f['pocket'][1]} golden pocket of the "
                f"{f['swing_low']}-{f['swing_high']} swing ({f['swing_atr']}x ATR) without closing beyond 0.786 ({f['last_line_0786']}). "
                f"A {f['trigger']} confirmed the rejection{f' with confluence from {conf}' if conf else ''}. "
                f"TP1 is the swing extreme at {setup.take_profit_1} (1:{setup.risk_reward_ratio:g}) and the stop sits beyond 0.786 "
                f"or the pullback extreme at {setup.stop_loss}.")

    def invalidation(self, setup: Setup) -> list[str]:
        return [f"M15 close beyond the 0.786 level ({setup.features.get('last_line_0786')})", f"Stop-loss {setup.stop_loss} hit",
                "H4 close back through the EMA50", "High-impact USD news (NFP, CPI, FOMC)"]

    def judge_prompt(self) -> str:
        return ("Strategy: trend pullback to the Fibonacci golden pocket (0.618-0.705, 0.786 last line) of a break-of-structure "
                "swing, traded only with the H4 50/200 EMA trend, entered on a lower-timeframe confirmation (engulfing, rejection "
                "wick or break of the minor lower-high). Stronger: a clean impulsive swing well above 1.5x ATR, a shallow orderly "
                "pullback, a decisive confirmation candle, and confluence (prior support/resistance, the 50 EMA, or a $x00/$x50 "
                "round number) inside the pocket. Weaker: a choppy overlapping pullback, a wick that probed 0.786, an H4 trend "
                "that is flattening, or entry late in the New York session. Gold trends hard: respect the H4 direction above the "
                "Fibonacci levels. The edge is the payoff ratio (1:2 or better), not the win rate.")

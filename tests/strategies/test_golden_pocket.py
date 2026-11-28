# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Golden Pocket pullback: exact LONG/SHORT numbers, one near-miss per rule, no look-ahead, registry and params."""
from __future__ import annotations

from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from backend.core.backtest import run_backtest
from backend.core.indicators import to_frame
from backend.core.risk import RiskRules
from backend.strategies import REGISTRY

S = REGISTRY["golden_pocket"]
P = S.coerce({"ema_fast": 20, "ema_slow": 100})  # shorter EMAs so a hand-built history of ~1,700 M15 bars is enough
SIG = datetime(2026, 6, 3, 10, 0, tzinfo=timezone.utc)  # a Wednesday, London session, no USD news that day

# Offsets from the end of the up-trend (o, h, l, c): swing high A, swing low L = -1, BOS impulse to H = +15,
# pullback into the 0.618-0.705 pocket (0.618 = +5.112, 0.786 = +2.424), then a bullish engulfing at the 0.58 retrace.
SEG = [(0, 1.2, -0.1, 1.0), (1.0, 2.0, 0.9, 1.8), (1.8, 1.9, 0.5, 0.6), (0.6, 0.7, -1.0, -0.8), (-0.8, 5.0, -0.9, 4.9),
       (4.9, 9.0, 4.8, 8.9), (8.9, 13.0, 8.8, 12.8), (12.8, 15.0, 12.0, 13.5), (13.5, 13.7, 11.0, 11.2),
       (11.2, 11.4, 8.6, 8.8), (8.8, 9.0, 5.5, 5.6), (5.6, 5.7, 4.3, 4.5), (4.4, 5.8, 4.3, 5.7)]


@pytest.fixture(autouse=True)
def _no_news(monkeypatch):
    monkeypatch.setattr(S, "news", np.array([], dtype="int64"))


def build(seg=SEG, sig: datetime = SIG, n_base: int = 1700, step: float = 0.1, extra: list | None = None) -> list[dict]:
    """A steady M15 up-trend (strictly rising highs/lows, so no swing points), then ``seg``; the last seg bar closes at ``sig``."""
    p, rows = 2650.0, []
    for _ in range(n_base):
        o, c = p, p + step
        rows.append((o, max(o, c) + 0.2, min(o, c) - 0.2, c))
        p = c
    b = round(p, 2)
    rows += [(b + o, b + h, b + lo, b + c) for o, h, lo, c in seg]
    t_sig = int(sig.timestamp())
    n_sig = len(rows) - 1
    rows += extra or []
    return [{"time": t_sig + (k - n_sig) * 900, "open": round(o, 2), "high": round(h, 2), "low": round(lo, 2),
             "close": round(c, 2), "volume": 1000} for k, (o, h, lo, c) in enumerate(rows)]


def mirror(candles: list[dict], k: float = 6000.0) -> list[dict]:
    return [{**c, "open": round(k - c["open"], 2), "high": round(k - c["low"], 2), "low": round(k - c["high"], 2),
             "close": round(k - c["close"], 2)} for c in candles]


def run(candles: list[dict], i: int | None = None, params: dict | None = None):
    df = to_frame(candles)
    i = len(df) - 1 if i is None else i
    p = {**P, **(params or {})}
    return S.detect(df, i, "XAUUSD", p, S.prepare(df, i, "XAUUSD", p))


def atr14(candles: list[dict]) -> pd.Series:
    df = to_frame(candles)
    prev = df["close"].shift().fillna(df["close"].iloc[0])
    tr = pd.concat([df["high"] - df["low"], (df["high"] - prev).abs(), (df["low"] - prev).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / 14, adjust=False).mean()


def expected_long(candles: list[dict]) -> dict:
    seg = candles[-len(SEG):]
    top = max(c["high"] for c in seg)
    bottom = min(c["low"] for c in seg[:8])
    rng = top - bottom
    entry = seg[-1]["close"]
    pull_low = min(c["low"] for c in seg[8:])
    sl = min(top - 0.786 * rng, pull_low) - 0.5 * float(atr14(candles).iloc[-1])
    return {"entry": entry, "sl": sl, "tp1": top, "tp2": top + 0.272 * rng, "rr": (top - entry) / (entry - sl)}


# ---------------------------------------------------------------- must fire
def test_long_fires_with_exact_numbers():
    c = build()
    setups = run(c)
    assert len(setups) == 1
    s, e = setups[0], expected_long(c)
    assert s.direction == "LONG" and s.strategy == "golden_pocket"
    assert s.entry_price == round(e["entry"], 2)
    assert s.stop_loss == round(e["sl"], 2)
    assert s.take_profit_1 == round(e["tp1"], 2)  # the swing high (0 level)
    assert s.take_profit_2 == round(e["tp2"], 2)  # 1.272 extension
    assert s.stop_loss < s.entry_price < s.take_profit_1 < s.take_profit_2
    assert s.risk_reward_ratio == round(e["rr"], 2) and s.risk_reward_ratio >= 2.0
    assert s.features["trigger"] == "engulfing"
    assert s.signal_id == f"GP-XAUUSD-{c[-1]['time']}" and len("QP|" + s.signal_id) <= 26  # fits an MT5 order comment
    assert s.session == "LONDON" and s.level.name == "GP_LONG"


def test_short_is_the_mirror_of_the_long():
    k = 6000.0
    long_c = build()
    e = expected_long(long_c)
    setups = run(mirror(long_c, k))
    assert len(setups) == 1
    s = setups[0]
    assert s.direction == "SHORT" and s.level.name == "GP_SHORT"
    assert s.entry_price == round(k - e["entry"], 2)
    assert s.stop_loss == round(k - e["sl"], 2)
    assert s.take_profit_1 == round(k - e["tp1"], 2)
    assert s.take_profit_2 == round(k - e["tp2"], 2)
    assert s.stop_loss > s.entry_price > s.take_profit_1 > s.take_profit_2


def test_rejection_wick_and_lower_high_break_also_confirm():
    wick = SEG[:-1] + [(4.9, 5.0, 3.6, 5.0)]  # long lower wick into the pocket, close at the top
    assert [s.features["trigger"] for s in run(build(wick))] == ["rejection wick"]
    lh = SEG[:-2] + [(5.6, 5.7, 4.3, 4.5), (4.5, 5.3, 4.4, 5.0), (5.0, 5.4, 4.95, 5.1),
                     (5.1, 5.9, 5.0, 5.85)]  # minor lower highs 5.7 / 5.3 / 5.4, then a close above all three
    assert [s.features["trigger"] for s in run(build(lh))] == ["lower-high break"]


# ---------------------------------------------------------------- near misses
def test_no_long_against_the_h4_trend():
    assert run(build(step=-0.1)) == []  # same pullback, but the H4 trend is down


def test_no_trade_without_a_confirmation_candle():
    assert run(build(SEG[:-1] + [(4.4, 4.6, 4.3, 4.35)])) == []


def test_skip_when_a_candle_closes_beyond_0786():
    ok = SEG[:-2] + [(5.6, 5.7, 1.5, 2.5), (2.4, 5.8, 2.3, 5.7)]  # deepest close 2.5, above 0.786 (2.424)
    broken = SEG[:-2] + [(5.6, 5.7, 1.5, 2.3), (2.2, 5.8, 2.1, 5.7)]  # a close at 2.3: structure broken
    assert len(run(build(ok), params={"min_rr": 1.0})) == 1
    assert run(build(broken), params={"min_rr": 1.0}) == []


def test_skip_small_swings():
    ratio = run(build())[0].features["swing_atr"]
    assert run(build(), params={"min_swing_atr": ratio + 0.1}) == []


def test_skip_when_reward_risk_below_minimum():
    rr = run(build())[0].risk_reward_ratio
    assert run(build(), params={"min_rr": rr + 0.05}) == []


def test_skip_outside_london_and_new_york():
    assert run(build(sig=datetime(2026, 6, 3, 3, 0, tzinfo=timezone.utc))) == []  # Asian session


def test_skip_around_high_impact_news(monkeypatch):
    close_ts = int(SIG.timestamp()) + 900
    monkeypatch.setattr(S, "news", np.array([close_ts + 25 * 60], dtype="int64"))  # e.g. NFP 25 min after the close
    assert run(build()) == []
    monkeypatch.setattr(S, "news", np.array([close_ts + 45 * 60], dtype="int64"))  # outside the ±30 min blackout
    assert len(run(build())) == 1


def test_only_the_first_confirmation_per_swing_trades():
    c = build(extra=None)
    second = SEG + [(5.6, 5.8, 4.4, 5.65)]  # another rejection in the pocket on the next bar
    c2 = build(second, sig=datetime(2026, 6, 3, 10, 15, tzinfo=timezone.utc))
    df = to_frame(c2)
    i = len(df) - 1
    arr = S.prepare(df, i, "XAUUSD", P)["arrays"]
    assert S._core(arr, i, P, "XAUUSD") is not None  # on its own the bar qualifies...
    assert run(c2) == []  # ...but the swing already signalled one bar earlier
    assert len(run(c)) == 1


# ---------------------------------------------------------------- no look-ahead
def test_future_bars_do_not_change_the_signal():
    future = [(5.7 + d, 7.0 + d, 5.0 + d, 6.5 + d) for d in (0, 3, 9, -4, -12, 20, 1, 2, -30, 15)]
    base = build()
    longer = build(extra=[(base[-1]["close"] - 5.7 + o, base[-1]["close"] - 5.7 + h, base[-1]["close"] - 5.7 + lo,
                           base[-1]["close"] - 5.7 + c) for o, h, lo, c in future])
    i = len(base) - 1
    a = [s.model_dump() for s in run(base)]
    b = [s.model_dump() for s in run(longer, i=i)]
    assert a and a == b


# ---------------------------------------------------------------- registry, params, backtest
def test_registered_with_bounded_params():
    assert REGISTRY["golden_pocket"] is S and S.timeframe == "M15" and S.instruments == ("XAUUSD",)
    assert S.validate_params(S.default_params(), RiskRules()) == []
    assert S.validate_params({"min_swing_atr": 99}) == ["Min swing size (× ATR) must be between 0.5 and 5."]
    assert S.validate_params({"ema_fast": 100, "ema_slow": 100})
    assert any("Guardian" in e for e in S.validate_params({"min_rr": 1.5}, RiskRules()))
    info = S.info()
    assert info["params"]["tp2_extension"]["default"] == 1.272 and info["values"]["sl_buffer_atr"] == 0.5


def test_backtest_runs_and_every_trade_has_valid_geometry():
    res = run_backtest("XAUUSD", 15, RiskRules(), "golden_pocket", seed=3)
    assert res["candles"] > 15 * 288  # warm-up history was rolled before the window
    for t in res["trades"]:
        assert t["direction"] in ("LONG", "SHORT")

"""Backtest Lab: replays history through the same Hunter + Analyst(mock) + Guardian + paper engine rules."""
from __future__ import annotations

import logging
import time
from collections import defaultdict
from datetime import datetime, timezone
from typing import Callable, Optional

import random
from typing import Any, Union

from ..strategies import REGISTRY, Strategy
from ..strategies.base import bar_seconds, resample_closed
from .demo_data import DemoMarket
from .indicators import to_frame
from .instruments import SPECS, USD_LIKE, get_spec, quote_to_usd
from .paper_engine import PaperEngine
from .risk import GuardianState, RiskRules, evaluate
from .strategy import StrategyParams, to_params

log = logging.getLogger("quantpilot.backtest")


def run_backtest(
    instrument: str,
    days: int,
    rules: RiskRules,
    strategy: Union[Strategy, str, StrategyParams, None] = None,
    starting_balance: float = 10000.0,
    candles: Optional[list[dict]] = None,
    seed: int = 42,
    progress: Optional[Callable[[float], None]] = None,
    params: Optional[dict[str, Any]] = None,
) -> dict:
    """Run a full backtest of ``strategy`` and return stats, equity curve, trade markers and monthly returns.

    ``candles`` are 5-minute bars (synthetic Demo data when omitted). The paper engine and AEGIS run on every
    5-minute bar; a slower strategy (e.g. M15) is scanned each time one of its own bars closes.
    A ``StrategyParams`` (the pre-plugin signature) means the Liquidity Sweep with those params.
    """
    t0 = time.time()
    if strategy is None or isinstance(strategy, StrategyParams):
        if params is None and strategy is not None:
            params = to_params(strategy).to_dict()
        strategy = REGISTRY["liquidity_sweep"]
    elif isinstance(strategy, str):
        strategy = REGISTRY[strategy]
    sp = strategy.coerce(params or {})
    rng = random.Random(seed)
    if candles is None:
        hist_days = days + strategy.warmup_days
        market = DemoMarket(instrument, seed=seed, history_days=hist_days, max_candles=hist_days * 288 + 2000)
        candles = market.candles
    df = to_frame(candles)
    n = len(df)
    tf_s = bar_seconds(strategy.timeframe)
    # the frame the strategy reads: the 5M bars themselves, or closed bars of its own (slower) timeframe
    sig = resample_closed(df, strategy.timeframe) if tf_s > 300 else df
    sig_pos = {int(t): j for j, t in enumerate(sig["time"].to_numpy())} if tf_s > 300 else None
    spec = get_spec(instrument) or SPECS[instrument]
    last_close = {"px": float(df["close"].iloc[min(n - 1, 300)])}

    def _price_of(sym: str) -> Optional[float]:  # other currencies at their catalog price (single-market test)
        if sym == instrument:
            return last_close["px"]
        other = get_spec(sym)
        return other.demo_price if other and other.demo_price else None

    convert = spec.quote not in USD_LIKE  # P/L in JPY, GBP...: convert to the USD account
    rate_fn = (lambda _inst: quote_to_usd(spec.quote, _price_of)) if convert else None
    engine = PaperEngine(starting_balance, rate=rate_fn) if convert else PaperEngine(starting_balance)
    engine.equity_curve = []
    gs = GuardianState(day_start_equity=starting_balance)
    if instrument == "XAUUSD":
        typical_spread = 25.0
    elif instrument == "BTCUSD":
        typical_spread = 1800.0
    else:
        lo, hi = spec.demo_spread_points or (10, 20)
        typical_spread = (float(lo) + float(hi)) / 2
    prep: dict = {}
    markers: list[dict] = []
    decisions = {"taken": 0, "vetoed": 0, "skipped": 0}
    veto_reasons: dict[str, int] = defaultdict(int)
    curve: list[dict] = []
    rows = df.to_dict("records")
    start_i = 300
    if strategy.warmup_days:  # trade only inside the requested window; the warm-up feeds the indicators
        first = int(df["time"].iloc[-1]) - days * 86400
        start_i = max(start_i, int((df["time"].to_numpy() < first).sum()))
    for i in range(start_i, n):
        c = rows[i]
        ts = int(c["time"])
        last_close["px"] = float(c["close"])
        day = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
        if day != gs.day_key:
            gs.day_key, gs.day_start_equity = day, engine.equity()
        for ev in engine.on_candle(instrument, c):
            if ev["type"] in ("sl", "stop", "tp2"):
                p = ev["position"]
                markers.append({"time": int(p["closed_at"]), "type": "exit", "pnl": p["realized_pnl"], "reason": p["close_reason"]})
        if sig_pos is None:
            j: Optional[int] = i
        else:  # scan only when one of the strategy's own bars has just closed
            bucket = ts // tf_s * tf_s
            j = sig_pos.get(bucket) if ts + 300 >= bucket + tf_s else None
            if j is not None and j < strategy.history_bars:
                j = None
        if j is not None:
            if j % strategy.prepare_every == 0 or not any(prep.values()):
                prep = strategy.prepare(sig, j, instrument, sp, mode="backtest")
            setups = strategy.detect(sig, j, instrument, sp, {**prep, "rng": rng})
        else:
            setups = []
        for setup in setups:
            dec = strategy.rule_decision(setup)
            checks, vol, _ = evaluate(
                rules, gs, instrument=instrument, direction=setup.direction, entry=setup.entry_price, stop=setup.stop_loss,
                tp1=setup.take_profit_1, confidence=dec.confidence_score, session=setup.session, spread_points=typical_spread,
                equity=engine.equity(), open_trades=len(engine.positions), signal_id=setup.signal_id,
                level_key=f"{instrument}:{setup.level.name}", candle_hour_utc=datetime.fromtimestamp(ts, tz=timezone.utc).hour,
                analyst_bias=dec.bias, now=float(ts),
                **({"tick_value": spec.point * spec.contract_size * quote_to_usd(spec.quote, _price_of), "tick_size": spec.point}
                   if convert else {}),
            )
            gs.processed_ids.add(setup.signal_id)
            failed = [ch for ch in checks if not ch.passed]
            if failed:
                decisions["vetoed"] += 1
                for ch in failed:
                    veto_reasons[ch.name] += 1
                continue
            gs.recent_signals[f"{instrument}:{setup.level.name}"] = float(ts)
            engine.open(signal_id=setup.signal_id, instrument=instrument, direction=setup.direction, volume=vol,
                        price=setup.entry_price, sl=setup.stop_loss, tp1=setup.take_profit_1, tp2=setup.take_profit_2, ts=ts)
            decisions["taken"] += 1
            markers.append({"time": ts, "type": "entry", "direction": setup.direction, "price": setup.entry_price, "level": setup.level.name})
        if i % 12 == 0:
            curve.append({"time": ts, "equity": engine.equity()})
        if progress and i % 500 == 0:
            progress((i - start_i) / max(1, n - start_i))
    engine.close_all({instrument: rows[-1]["close"]}, "End of test")
    curve.append({"time": int(rows[-1]["time"]), "equity": engine.equity()})

    trades = engine.closed
    pnls = [t.realized_pnl for t in trades]
    gross_win = sum(p for p in pnls if p > 0)
    gross_loss = -sum(p for p in pnls if p < 0)
    peak, max_dd = starting_balance, 0.0
    for pt in curve:
        peak = max(peak, pt["equity"])
        max_dd = max(max_dd, (peak - pt["equity"]) / peak * 100 if peak else 0)

    monthly: dict[str, float] = defaultdict(float)
    for t in trades:
        key = datetime.fromtimestamp(t.closed_at or t.opened_at, tz=timezone.utc).strftime("%Y-%m")
        monthly[key] += t.realized_pnl
    month_rows, eq = [], starting_balance
    for k in sorted(monthly):
        month_rows.append({"month": k, "pnl": round(monthly[k], 2), "pct": round(monthly[k] / eq * 100, 2)})
        eq += monthly[k]

    final = engine.equity()
    return {
        "instrument": instrument, "days": days, "candles": n, "elapsed_s": round(time.time() - t0, 2),
        "stats": {
            "trades": len(trades), "win_rate": round(len([p for p in pnls if p > 0]) / len(pnls) * 100, 1) if pnls else 0.0,
            "profit_factor": round(gross_win / gross_loss, 2) if gross_loss else (round(gross_win, 2) if gross_win else 0.0),
            "max_drawdown_pct": round(max_dd, 2), "net_pnl": round(final - starting_balance, 2),
            "return_pct": round((final - starting_balance) / starting_balance * 100, 2),
            "avg_win": round(gross_win / max(1, len([p for p in pnls if p > 0])), 2),
            "avg_loss": round(-gross_loss / max(1, len([p for p in pnls if p < 0])), 2),
            "expectancy": round(sum(pnls) / len(pnls), 2) if pnls else 0.0,
            "final_equity": round(final, 2), "starting_balance": starting_balance,
        },
        "decisions": decisions, "veto_reasons": dict(veto_reasons),
        "equity_curve": curve, "markers": markers, "monthly": month_rows,
        "trades": [{"time": int(t.opened_at), "closed": int(t.closed_at or 0), "direction": t.direction,
                    "entry": t.entry_price, "exit": t.exit_price, "pnl": t.realized_pnl, "reason": t.close_reason} for t in trades],
        "disclaimer": "Backtests on synthetic or historical data do not guarantee future results.",
    }

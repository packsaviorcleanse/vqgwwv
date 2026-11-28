# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Scout: market data (the strategy's bars plus 15M/4H/Daily context), spread and account snapshot."""
from __future__ import annotations

from ..core.indicators import resample, to_frame
from ..core.models import AgentResult, AgentStatus
from ..strategies.base import resample_closed
from .base import Agent, CycleContext

DEMO_BARS = 2500  # 5M bars read from the Demo feed (more when a slower strategy needs a longer history)


class ScoutAgent(Agent):
    name = "Scout"
    role = "Data"

    def _run(self, ctx: CycleContext) -> AgentResult:
        svc = ctx.services
        rt = ctx.account
        data = ctx.data
        strat = ctx.plugin
        tf = ctx.timeframe
        spec = rt.adapter.spec(ctx.instrument)
        if data.live:
            if not data.available:
                ctx.halted = True
                return AgentResult(agent=self.name, status=AgentStatus.ERROR,
                                   summary=f"{getattr(data, 'label', 'Broker')} is not connected: no {ctx.instrument} data.")
            source = getattr(data, "kind", "broker")
            candles = data.candles(ctx.instrument, tf, strat.load_bars)
            snap = data.snapshot(ctx.instrument) or {}
            ctx.live, ctx.snapshot = True, snap
            # Spread in the instrument's canonical points (XAU: $0.01, BTC: $0.01, EURUSD: 0.00001) so the
            # Guardian's limits mean the same thing on 2-, 3- or 5-digit brokers.
            spread_price = float(snap.get("spread_price") or 0.0)
            ctx.spread_points = spread_price / spec.point if spread_price else float(snap.get("spread_points", 0.0))
            ctx.tick_value, ctx.tick_size = svc.sizing_ticks(rt, ctx.instrument, snap)
        else:
            source = "demo"
            n = DEMO_BARS if ctx.bar_seconds <= 300 else max(DEMO_BARS, strat.load_bars * ctx.bar_seconds // 300)
            candles = data.candles(ctx.instrument, "M5", n)
            ctx.spread_points = data.spread_points(ctx.instrument)
            ctx.tick_value, ctx.tick_size = svc.sizing_ticks(rt, ctx.instrument, None)
        if len(candles) < min(100, strat.history_bars):
            ctx.halted = True
            return AgentResult(agent=self.name, status=AgentStatus.ERROR, summary=f"Not enough {ctx.instrument} data ({len(candles)} candles).")
        ctx.candles = candles
        df = to_frame(candles)
        if source == "demo" and ctx.bar_seconds > 300:  # Demo bars are 5M: build the strategy's closed bars from them
            df = resample_closed(df, tf)
            ctx.resampled = True
        if ctx.bar_seconds == 60:  # 1-minute bars (test scalper): no higher-timeframe context needed
            ctx.frames = {"base": df}
        elif ctx.bar_seconds <= 300:
            ctx.frames = {"base": df, "5M": df, "15M": resample(df, "15min"), "4H": resample(df, "4h"), "D": resample(df, "1D")}
        else:
            ctx.frames = {"base": df, "4H": resample(df, "4h"), "D": resample(df, "1D")}
        ctx.equity = float(rt.equity() or 0.0)
        last = candles[-1]
        tf_label = {60: "1M", 300: "5M"}.get(ctx.bar_seconds, tf)
        digits = spec.digits
        return AgentResult(
            agent=self.name, status=AgentStatus.OK, confidence=1.0,
            summary=f"{ctx.instrument} {last['close']:.{digits}f} · spread {ctx.spread_points:.0f} pts · {len(candles)} {tf_label} bars ({source}) · {rt.label}",
            data={"source": source, "last": last, "spread_points": ctx.spread_points, "equity": ctx.equity,
                  "account": rt.id, "bars": {k: len(v) for k, v in ctx.frames.items()}},
        )

"""Hunter: runs the deployment's strategy rules on the last closed bar and outputs a Setup with exact numbers."""
from __future__ import annotations

from ..core.models import AgentResult, AgentStatus
from .base import Agent, CycleContext


class HunterAgent(Agent):
    name = "Hunter"
    role = "Setup Detector"

    def _run(self, ctx: CycleContext) -> AgentResult:
        svc = ctx.services
        strat = ctx.plugin
        df = ctx.frames["base"]
        if ctx.resampled:  # Demo: a slower strategy sees each of its bars once, when it closes
            last_t = int(df["time"].iloc[-1])
            key = f"{(ctx.deployment or {}).get('id', strat.key)}:{ctx.instrument}"
            if svc.last_scanned.get(key) == last_t:
                ctx.halted = True
                return AgentResult(agent=self.name, status=AgentStatus.SKIP,
                                   summary=f"Waiting for the next {ctx.timeframe} close.")
            svc.last_scanned[key] = last_t
        open_test = svc.has_open_test_trade(ctx.account, ctx.instrument) if strat.demo_only else False
        dctx = {**ctx.prep, "runtime": {"snapshot": ctx.snapshot or {}, "spread_points": ctx.spread_points,
                                        "has_open_trade": open_test}}
        setups = strat.detect(df, len(df) - 1, ctx.instrument, ctx.params, dctx)
        ctx.setups = setups
        if not setups:
            ctx.halted = True
            return AgentResult(agent=self.name, status=AgentStatus.SKIP, summary=dctx.get("skip_reason") or strat.scan_message())
        best = max(setups, key=strat.rank)
        ctx.setup = best
        text, conf = strat.describe(best)
        return AgentResult(agent=self.name, status=AgentStatus.OK, confidence=max(0.0, min(1.0, conf)), summary=text,
                           data={"setup": best.model_dump(), "candidates": len(setups), "strategy": strat.key})

# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Cartographer: prepares the strategy's context (for the Liquidity Sweep: PDH/PDL, Asian range, 4H swings, equal highs/lows)."""
from __future__ import annotations

from ..core.models import AgentResult, AgentStatus
from .base import Agent, CycleContext


class CartographerAgent(Agent):
    name = "Cartographer"
    role = "Liquidity Mapper"

    def _run(self, ctx: CycleContext) -> AgentResult:
        strat = ctx.plugin
        df = ctx.frames["base"]
        ctx.prep = strat.prepare(df, len(df) - 1, ctx.instrument, ctx.params, mode="live") or {}
        if "levels" not in ctx.prep:
            if ctx.prep.get("summary"):
                return AgentResult(agent=self.name, status=AgentStatus.OK, confidence=1.0, summary=str(ctx.prep["summary"]),
                                   data={k: v for k, v in ctx.prep.items() if isinstance(v, (int, float, str, bool))})
            return AgentResult(agent=self.name, status=AgentStatus.SKIP, summary=f"{strat.label}: no context map needed.")
        ctx.levels = ctx.prep["levels"]
        price = float(df["close"].iloc[-1])
        above = [lv for lv in ctx.levels if lv.price > price]
        below = [lv for lv in ctx.levels if lv.price < price]
        nearest = []
        if above:
            nearest.append(f"{min(above, key=lambda x: x.price).name} {min(above, key=lambda x: x.price).price:.2f} above")
        if below:
            nearest.append(f"{max(below, key=lambda x: x.price).name} {max(below, key=lambda x: x.price).price:.2f} below")
        return AgentResult(
            agent=self.name, status=AgentStatus.OK, confidence=1.0,
            summary=f"{len(ctx.levels)} liquidity pools mapped. " + " · ".join(nearest),
            data={"levels": [lv.model_dump() for lv in ctx.levels]},
        )

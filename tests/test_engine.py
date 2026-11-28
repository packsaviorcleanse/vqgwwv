# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Multi-account engine: several strategies at once, switching, persistence across restarts, kill switch, reset."""
from __future__ import annotations

import asyncio
import dataclasses
import time

import pytest

from backend.brokers.base import Capabilities, OrderRequest, OrderResult
from backend.config import Settings
from backend.core.engine import Engine
from backend.core.events import EventHub
from backend.core.indicators import session_for
from backend.core.models import LiquidityLevel, Setup
from backend.core.risk import lot_size
from backend.strategies import REGISTRY
from backend.strategies.base import Strategy


class AlwaysSignal(Strategy):
    """Test-only: a clean 1:2.5 setup on every closed bar (direction from the deployment's params)."""

    label = "Always"
    timeframe = "M5"
    instruments = ("BTCUSD", "USDJPY")
    history_bars = 50
    load_bars = 300
    uses_ai_judge = False

    def __init__(self, key: str, direction: str = "LONG") -> None:
        self.key = key
        self.label = f"Always {key}"
        self.direction = direction

    def detect(self, df, i, instrument, p, ctx):
        t = int(df["time"].iloc[i])
        px = float(df["close"].iloc[i])
        d = px * 0.004
        s = 1 if self.direction == "LONG" else -1
        return [Setup(signal_id=f"{self.key}-{instrument}-{t}", strategy=self.key, instrument=instrument,
                      direction=self.direction, level=LiquidityLevel(name=f"{self.key}{t}", price=px, side="low"),
                      confirm_time=t, entry_price=round(px, 3), stop_loss=round(px - s * d, 3),
                      take_profit_1=round(px + s * 2.5 * d, 3), take_profit_2=round(px + s * 3 * d, 3),
                      risk_reward_ratio=2.5, session=session_for(t), features={"confidence_score": 8})]


@pytest.fixture
def eng(tmp_path, monkeypatch):
    for key, direction in (("alpha", "LONG"), ("beta", "LONG"), ("gamma", "LONG"), ("shorty", "SHORT")):
        monkeypatch.setitem(REGISTRY, key, AlwaysSignal(key, direction))
    s = dataclasses.replace(Settings(), db_path=str(tmp_path / "qp.db"), demo_mode=True, mt5_login=0, ai_provider="none")
    e = Engine(s, EventHub(), mt5_module=None)
    for d in list(e.deployments):  # start from an empty desk
        e.delete_deployment(d)
    e._settings_for_rebuild = s  # noqa: SLF001
    return e


def rebuild(e: Engine) -> Engine:
    return Engine(e._settings_for_rebuild, EventHub(), mt5_module=None)  # noqa: SLF001


def dep(e: Engine, key: str, instruments=("BTCUSD",), account="paper-main") -> str:
    res = e.create_deployment(key, account, list(instruments))
    assert res["ok"], res
    return res["deployment"]["id"]


def test_two_strategies_trade_one_account_and_share_the_aegis_limits(eng):
    a, b, c = dep(eng, "alpha"), dep(eng, "beta"), dep(eng, "gamma")
    assert eng.run_pipeline(a, "BTCUSD").outcome == "taken"
    assert eng.run_pipeline(b, "BTCUSD").outcome == "taken"  # hedging paper account: both may hold BTCUSD
    ctx = eng.run_pipeline(c, "BTCUSD")  # max 2 open trades is account-wide, not per strategy
    assert ctx.outcome == "vetoed" and any(ch["name"] == "Max open trades" and not ch["passed"] for ch in ctx.checks)
    pos = eng.positions()
    assert {p["deployment_id"] for p in pos} == {a, b} and {p["strategy"] for p in pos} == {"alpha", "beta"}
    decisions = eng.db.decisions(10)
    assert {d["deployment_id"] for d in decisions} == {a, b, c} and all(d["account_id"] == "paper-main" for d in decisions)
    assert eng.deployment_info(eng.deployments[a])["open_positions"] == 1


def test_the_same_signal_is_never_sent_twice(eng):
    a = dep(eng, "alpha")
    rt = eng.accounts["paper-main"]
    req = OrderRequest(signal_id="sig-1", deployment_id=a, strategy="alpha", instrument="BTCUSD", direction="LONG",
                       volume=0.01, sl=90000, tp1=110000, tp2=120000, entry=100000)
    assert eng.route_order(rt, req).ok
    second = eng.route_order(rt, req)
    assert not second.ok and second.duplicate and len(eng.positions()) == 1


def test_switch_closes_only_the_switched_strategys_trades(eng):
    a, b = dep(eng, "alpha"), dep(eng, "beta")
    eng.run_pipeline(a, "BTCUSD")
    eng.run_pipeline(b, "BTCUSD")
    assert len(eng.deployment_positions(a)) == 1
    res = eng.switch([a], {"strategy": "gamma", "account_id": "paper-main", "instruments": ["BTCUSD"]}, close_positions=True)
    assert res["ok"] and len(res["closed"]) == 1 and res["started"]["strategy"] == "gamma"
    assert eng.deployments[a]["status"] == "stopped"
    left = eng.positions()
    assert [p["deployment_id"] for p in left] == [b]  # the other strategy's trade is untouched
    closed = eng.db.trades()
    assert len(closed) == 1 and closed[0]["deployment_id"] == a and closed[0]["strategy"] == "alpha"


def test_switch_keeping_trades_leaves_them_to_their_sl_tp(eng):
    a = dep(eng, "alpha")
    eng.run_pipeline(a, "BTCUSD")
    res = eng.switch([a], {"strategy": "beta", "account_id": "paper-main", "instruments": ["BTCUSD"]}, close_positions=False)
    assert res["ok"] and res["closed"] == []
    assert len(eng.deployment_positions(a)) == 1  # still open, still managed by the paper engine


def test_invalid_switch_changes_nothing(eng):
    a = dep(eng, "alpha")
    res = eng.switch([a], {"strategy": "golden_pocket", "account_id": "paper-main", "instruments": ["BTCUSD"]}, True)
    assert not res["ok"] and eng.deployments[a]["status"] == "active"


def test_switch_back_resumes_the_saved_strategy_without_duplicating_it(eng):
    a = dep(eng, "alpha")
    b = eng.create_deployment("beta", "paper-main", ["BTCUSD"], start=False)["deployment"]["id"]
    eng.run_pipeline(a, "BTCUSD")
    res = eng.switch([a], None, close_positions=False, start_id=b)
    assert res["ok"] and res["started"]["id"] == b
    assert eng.deployments[a]["status"] == "stopped" and eng.deployments[b]["status"] == "active"
    assert len(eng.deployments) == 2 and len(eng.deployment_positions(a)) == 1
    # an unknown id changes nothing
    bad = eng.switch([b], None, close_positions=True, start_id="dep-missing")
    assert not bad["ok"] and eng.deployments[b]["status"] == "active"


def test_a_stopped_strategy_cannot_enter(eng):
    a = dep(eng, "alpha")
    eng.stop_deployment(a)
    ctx = eng.run_pipeline(a, "BTCUSD")
    assert ctx.outcome == "vetoed" and any(ch["name"] == "Deployment active" and not ch["passed"] for ch in ctx.checks)


def test_restart_restores_positions_balance_kill_switch_and_drawdown_baseline(eng):
    a = dep(eng, "alpha")
    eng.run_pipeline(a, "BTCUSD")
    rt = eng.accounts["paper-main"]
    pid = rt.positions()[0]["id"]
    rt.adapter.close_position(pid, 0.01, "Partial")  # a realized P/L changes the balance
    rt.guardian.day_start_equity = 12345.0
    eng.save_guardian(rt)
    eng.engage_kill_switch(True, False)
    before = (round(rt.adapter.engine.balance, 2), [p["id"] for p in rt.positions()])
    e2 = rebuild(eng)
    rt2 = e2.accounts["paper-main"]
    assert (round(rt2.adapter.engine.balance, 2), [p["id"] for p in rt2.positions()]) == before
    assert e2.kill_engaged and "Kill switch" in (e2.banner() or "")
    assert rt2.guardian.day_start_equity == 12345.0  # the 4% daily limit is not reset by a restart
    assert any(s.startswith("alpha-BTCUSD") for s in rt2.guardian.processed_ids)
    assert a in e2.deployments and e2.deployments[a]["status"] == "active"
    assert any(k.startswith(a) for k in e2.last_cycle)
    assert e2.db.events(50, ("trade_placed",))


def test_kill_switch_blocks_entries_and_flattens_with_retry(eng, monkeypatch):
    a = dep(eng, "alpha")
    eng.run_pipeline(a, "BTCUSD")
    rt = eng.accounts["paper-main"]
    real_close = rt.adapter.close_position
    monkeypatch.setattr(rt.adapter, "close_position", lambda *a, **k: OrderResult(False, "broker busy"))
    res = eng.engage_kill_switch(True, True)
    assert res["pending"] == ["paper-main"] and res["report"][0]["failed"]
    assert rebuild(eng).kill["pending"] == ["paper-main"]  # the retry survives a restart too
    monkeypatch.setattr(rt.adapter, "close_position", real_close)
    asyncio.run(eng._retry_flatten())  # noqa: SLF001 - the sync loop calls this every 2 s
    assert eng.kill["pending"] == [] and not rt.ours()
    b = dep(eng, "beta")
    ctx = eng.run_pipeline(b, "BTCUSD")
    assert ctx.outcome == "vetoed" and any(ch["name"] == "Kill switch" and not ch["passed"] for ch in ctx.checks)
    eng.engage_kill_switch(False, False)
    eng.feed.advance()  # the vetoed signal stays processed (no duplicates); the next bar's signal may trade
    assert eng.run_pipeline(b, "BTCUSD").outcome == "taken"


def test_netting_venue_allows_one_position_per_symbol_and_spot_cannot_short(eng, monkeypatch):
    rt = eng.accounts["paper-main"]
    monkeypatch.setattr(rt.adapter, "caps", Capabilities(can_short=False, position_mode="netting", products="Spot (long only)"))
    a, b = dep(eng, "alpha"), dep(eng, "beta")
    assert eng.run_pipeline(a, "BTCUSD").outcome == "taken"
    ctx = eng.run_pipeline(b, "BTCUSD")
    held = next(ch for ch in ctx.checks if ch["name"] == "Symbol free (netting)")
    assert ctx.outcome == "vetoed" and not held["passed"] and "alpha" in held["detail"]
    s = dep(eng, "shorty", ("USDJPY",))
    ctx = eng.run_pipeline(s, "USDJPY")
    assert ctx.outcome == "vetoed" and any(ch["name"] == "Venue can short" and not ch["passed"] for ch in ctx.checks)


def test_live_accounts_are_refused_without_the_live_gate(eng, monkeypatch):
    rt = eng.accounts["paper-main"]
    monkeypatch.setattr(rt.adapter, "environment", lambda: "live")
    req = OrderRequest(signal_id="sig-x", deployment_id="d", strategy="alpha", instrument="BTCUSD", direction="LONG",
                       volume=0.01, sl=90000, tp1=110000, tp2=120000, entry=100000)
    res = eng.route_order(rt, req)
    assert not res.ok and "TRADING_MODE=live" in res.message and not eng.positions()


def test_cross_currency_sizing_risks_one_percent_in_dollars(eng):
    rt = eng.accounts["paper-main"]
    eng.feed.market("USDJPY")
    price = eng.demo.price("USDJPY")
    tv, ts = eng.sizing_ticks(rt, "USDJPY", None)
    spec = rt.adapter.spec("USDJPY")
    assert ts == spec.point and tv == pytest.approx(spec.point * spec.contract_size / price)
    vol, risk = lot_size(10000.0, 1.0, price, price - 0.5, spec, tv, ts)  # 50 pips
    assert 0 < risk <= 100.0 + 1e-6 and risk > 80  # about $100 = 1% of $10,000, never more
    a = dep(eng, "alpha", ("USDJPY",))
    assert eng.run_pipeline(a, "USDJPY").outcome == "taken"


def test_reset_is_refused_while_broker_positions_are_open_then_wipes(eng, monkeypatch):
    a = dep(eng, "alpha")
    eng.run_pipeline(a, "BTCUSD")
    eng.engage_kill_switch(True, False)
    # pretend a broker account holds a QuantPilot position
    from backend.core.engine import AccountRuntime
    real = eng.accounts["paper-main"]
    broker_rt = AccountRuntime({"id": "delta-x", "broker": "delta", "label": "Delta", "enabled": True}, real.adapter, real.guardian)
    monkeypatch.setattr(broker_rt, "ours", lambda fresh=False: [{"id": "1", "ours": True}])
    eng.accounts["delta-x"] = broker_rt
    res = asyncio.run(eng.reset(False))
    assert not res["ok"] and "Delta" in res["message"]
    del eng.accounts["delta-x"]
    res = asyncio.run(eng.reset(False))
    assert res["ok"]
    asyncio.run(eng.stop())
    assert not eng.kill_engaged and eng.db.trades() == [] and not eng.positions()
    assert eng.accounts["paper-main"].adapter.engine.balance == 10000.0
    (d,) = eng.deployments.values()  # a fresh desk starts with the default strategy on paper
    assert d["strategy"] == "liquidity_sweep"


def test_broker_history_is_journaled_quietly_and_never_returns_after_a_reset(eng):
    import time as _t
    from types import SimpleNamespace
    from backend.core.engine import AccountRuntime
    now = _t.time()
    trades = [{"id": "old-1", "instrument": "XAUUSD", "direction": "LONG", "realized_pnl": 5.0, "closed_at": now - 86400,
               "close_reason": "TP"},
              {"id": "new-1", "instrument": "XAUUSD", "direction": "LONG", "realized_pnl": -2.0, "closed_at": now - 30,
               "close_reason": "SL"}]
    base = {"signal_id": None, "venue": "mt5", "initial_volume": 0.01, "entry_price": 2600.0, "exit_price": 2605.0,
            "opened_at": now - 90000}
    adapter = SimpleNamespace(closed_trades=lambda days=7: [{**base, **t} for t in trades])
    rt = AccountRuntime({"id": "mt5-x", "broker": "mt5", "label": "MT5 X", "enabled": True}, adapter, eng.accounts["paper-main"].guardian)
    sent = []
    eng.hub.emit = lambda kind, data: sent.append((kind, data))  # type: ignore[method-assign]
    assert eng.record_closed_trades(rt) == 2
    closed_events = [d for k, d in sent if k == "position_event"]
    assert [d["position"]["id"] for d in closed_events] == ["new-1"]  # history from before connecting: no event, no toast
    eng.db.wipe(keep_accounts=True)
    eng.db.kv_set("journal_since:mt5-x", now)  # what Reset sets for every broker account
    assert eng.record_closed_trades(rt) == 0 and eng.db.trades() == []


def test_restart_keeps_everything(eng):
    a = dep(eng, "alpha")
    eng.run_pipeline(a, "BTCUSD")

    async def go():
        await eng.start()
        r = await eng.restart()
        await eng.stop()
        return r

    assert asyncio.run(go())["ok"]
    assert len(eng.positions()) == 1 and a in eng.deployments


def test_paper_account_on_a_second_balance_and_account_validation(eng):
    res = asyncio.run(eng.create_account("paper", "Small paper", {"starting_balance": 2500}, {}))
    assert res["ok"] and res["account"]["kpis"]["equity"] == 2500.0
    acc = res["account"]["id"]
    a = dep(eng, "alpha", account=acc)
    assert eng.run_pipeline(a, "BTCUSD").outcome == "taken"
    assert [p["account_id"] for p in eng.positions()] == [acc]
    assert not eng.delete_account(acc)["ok"]  # strategies still running there
    assert not asyncio.run(eng.create_account("mt5", "x", {"login": 0, "server": ""}, {}))["ok"]
    assert not asyncio.run(eng.create_account("nope", "x", {}, {}))["ok"]


def test_strategy_without_instruments_is_rejected_by_the_registry():
    from backend.strategies import _discover

    for strat in _discover().values():  # every registered strategy names what it trades
        assert strat.instruments or strat.asset_classes
    assert REGISTRY["golden_pocket"].instruments == ("XAUUSD",)
    assert set(REGISTRY["liquidity_sweep"].instruments) == {"XAUUSD", "BTCUSD"}

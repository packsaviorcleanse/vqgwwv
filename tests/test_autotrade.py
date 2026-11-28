# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Auto-trading per account with a fake MT5: persisted switch, real-account gate, resume after restart, journaling."""
from __future__ import annotations

import dataclasses
from types import SimpleNamespace

from backend.config import CONFIRM_PHRASE, Settings
from backend.core.engine import Engine
from backend.core.events import EventHub

from .conftest import FakeMT5


def desk(tmp_path, mt5: FakeMT5, **over) -> Engine:
    """An engine on a temp DB with the .env MT5 account imported as ``mt5-main`` and connected."""
    s = dataclasses.replace(Settings(), db_path=str(tmp_path / "qp.db"), demo_mode=False, mt5_login=1,
                            mt5_password="secret", mt5_server="Test-Demo", mt5_path="", ai_provider="none", **over)
    e = Engine(s, EventHub(), mt5_module=mt5)
    rt = e.accounts["mt5-main"]
    rt.adapter.connect()
    rt.adapter.health()
    return e


def test_first_boot_imports_env_mt5_account_and_one_deployment(tmp_path):
    e = desk(tmp_path, FakeMT5())
    assert set(e.accounts) == {"paper-main", "mt5-main"}
    assert e.accounts["paper-main"].data_id == "mt5-main"  # DEMO_MODE=false: paper trades on MT5 prices
    (dep,) = e.deployments.values()
    assert dep["strategy"] == "liquidity_sweep" and dep["account_id"] == "paper-main" and dep["instruments"] == ["XAUUSD", "BTCUSD"]
    assert e.secrets.get("mt5-main") == {"password": "secret"}  # stored in the secret store, not the DB
    assert "secret" not in open(tmp_path / "qp.db", "rb").read().decode("latin-1")


def test_auto_trade_on_demo_account_arms_and_persists(tmp_path):
    e = desk(tmp_path, FakeMT5())
    assert e.analyst.mode == "mock"  # no AI key: rule-based judge
    res = e.arm_account("mt5-main", True)
    assert res["ok"] and e.accounts["mt5-main"].armed and e.mode_label() == "MT5 DEMO"
    # restart: a new engine on the same DB keeps auto-trading ON without any click
    e2 = desk(tmp_path, FakeMT5())
    assert e2.accounts["mt5-main"].armed and e2.can_trade(e2.accounts["mt5-main"])[0]
    e2.arm_account("mt5-main", False)
    assert not desk(tmp_path, FakeMT5()).accounts["mt5-main"].armed


def test_real_account_needs_live_env_and_one_time_unlock(tmp_path):
    e = desk(tmp_path, FakeMT5(trade_mode=2))
    res = e.arm_account("mt5-main", True)
    assert not res["ok"] and "MT5_MODE=live" in res["message"]
    assert not e.unlock_live("mt5-main", True, CONFIRM_PHRASE)["ok"]  # hard-disabled without the env switch
    e = desk(tmp_path, FakeMT5(trade_mode=2), mt5_mode="live")
    assert not e.arm_account("mt5-main", True)["ok"]
    assert not e.unlock_live("mt5-main", True, "wrong phrase")["ok"]
    assert e.unlock_live("mt5-main", True, CONFIRM_PHRASE)["ok"]
    assert e.arm_account("mt5-main", True)["ok"] and e.mode_label() == "MT5 LIVE"
    # locking live again switches auto-trading off on the real account
    e.unlock_live("mt5-main", False)
    assert not e.accounts["mt5-main"].armed


def test_trading_mode_live_gates_every_broker(tmp_path):
    e = desk(tmp_path, FakeMT5(trade_mode=2), trading_mode="live")
    assert e.live_env_on("delta") and e.live_env_on("mt5")
    e2 = desk(tmp_path / "b", FakeMT5())
    assert not e2.live_env_on("coinbase") and not e2.live_env_on("mt5")


def test_terminal_offline_pauses_auto_trade(tmp_path):
    e = desk(tmp_path, FakeMT5())
    assert e.arm_account("mt5-main", True)["ok"]
    mt5 = FakeMT5()
    mt5.terminal_info = lambda: SimpleNamespace(name="MT5", company="x", trade_allowed=True, connected=False, ping_last=0)
    e = desk(tmp_path, mt5)
    rt = e.accounts["mt5-main"]
    assert rt.armed and not e.can_trade(rt)[0]
    assert "paused" in (e.banner() or "")


def test_closed_mt5_trades_are_journaled_once(tmp_path):
    mt5 = FakeMT5()
    D = SimpleNamespace
    mt5.history_deals_get = lambda a, b: (
        D(ticket=1, position_id=42, symbol="XAUUSD", type=1, entry=0, volume=0.1, price=2650.0, profit=0.0, commission=0.0,
          swap=0.0, fee=0.0, time=100, magic=20260101, comment="QuantPilot|sig-a", reason=3),
        D(ticket=2, position_id=42, symbol="XAUUSD", type=0, entry=1, volume=0.1, price=2646.0, profit=40.0, commission=0.0,
          swap=0.0, fee=0.0, time=200, magic=20260101, comment="[tp 2646.00]", reason=5),
    )
    e = desk(tmp_path, mt5)
    rt = e.accounts["mt5-main"]
    assert e.record_closed_trades(rt) == 1
    assert e.record_closed_trades(rt) == 0
    t = e.db.trades()[0]
    assert t["venue"] == "mt5" and t["direction"] == "SHORT" and t["pnl"] == 40.0 and t["reason"] == "Take profit"
    assert t["account_id"] == "mt5-main"

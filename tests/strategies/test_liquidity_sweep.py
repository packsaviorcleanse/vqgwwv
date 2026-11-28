# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Plugin system: the Liquidity Sweep plugin is the old rules unchanged, the registry, params and Demo helpers."""
from __future__ import annotations

import dataclasses

import pytest

from backend.config import Settings
from backend.core.backtest import run_backtest
from backend.core.demo_data import DemoMarket
from backend.core.events import EventHub
from backend.core.indicators import to_frame
from backend.core.models import LiquidityLevel
from backend.core.engine import Engine
from backend.core.risk import RiskRules
from backend.core.strategy import StrategyParams, detect_at
from backend.strategies import REGISTRY
from backend.strategies.base import resample_closed

from ..conftest import make_candles

LS = REGISTRY["liquidity_sweep"]


def test_registry_discovers_every_strategy_but_not_the_template():
    assert {"liquidity_sweep", "test_scalper", "golden_pocket"} <= set(REGISTRY)
    assert "my_strategy" not in REGISTRY
    for key, s in REGISTRY.items():
        assert s.key == key and s.label and s.description
        assert s.validate_params(s.default_params()) == []


def test_plugin_detect_is_detect_at():
    c = make_candles(100, price=2650.0)
    t, last = c[-1]["time"], c[-1]["close"]
    c.append({"time": t + 300, "open": last, "high": 2653.5, "low": last - 0.1, "close": 2651.8, "volume": 2500})
    c.append({"time": t + 600, "open": 2651.8, "high": 2651.9, "low": 2650.1, "close": 2650.2, "volume": 3000})
    df = to_frame(c)
    levels = [LiquidityLevel(name="EQH", price=2652.0, side="high", strength=2)]
    old = detect_at(df, len(df) - 1, levels, "XAUUSD")
    new = LS.detect(df, len(df) - 1, "XAUUSD", LS.default_params(), {"levels": levels})
    assert old and [s.model_dump() for s in old] == [s.model_dump() for s in new]


def test_backtest_old_and_new_signatures_are_identical():
    candles = DemoMarket("XAUUSD", seed=11, history_days=12, max_candles=6000, end_ts=1_796_630_400).candles
    a = run_backtest("XAUUSD", 12, RiskRules(), StrategyParams(), candles=candles)
    b = run_backtest("XAUUSD", 12, RiskRules(), LS, candles=candles)
    assert a["trades"] == b["trades"] and a["stats"] == {**b["stats"]} and a["markers"] == b["markers"]


def test_sweep_param_validation():
    rules = RiskRules()
    assert LS.validate_params({**LS.default_params(), "xau_min_depth_pips": 30, "xau_max_depth_pips": 20}, rules)
    assert any("Guardian" in e for e in LS.validate_params({**LS.default_params(), "tp1_rr": 1.5}, rules))
    assert LS.validate_params({"displacement_mult": 0.5}) == ["Displacement × avg body must be between 1 and 4."]


def test_scalper_flags():
    s = REGISTRY["test_scalper"]
    assert s.demo_only and s.fixed_lot_test and not s.uses_ai_judge and s.timeframe == "M1"


def test_resample_closed_drops_the_forming_bar():
    c = make_candles(7, start=1_767_258_000)  # 00:00 + 7 x 5M -> two full 15M bars and one forming
    df = resample_closed(to_frame(c), "M15")
    assert len(df) == 2 and list(df["time"]) == [1_767_258_000, 1_767_258_900]
    assert df["high"].iloc[0] == max(x["high"] for x in c[:3])


@pytest.fixture
def svc(tmp_path):
    s = dataclasses.replace(Settings(), db_path=str(tmp_path / "qp.db"), demo_mode=True, mt5_login=0, ai_provider="none")
    return Engine(s, EventHub(), mt5_module=None)


def test_params_are_stored_per_strategy_and_legacy_settings_migrate(tmp_path):
    s = dataclasses.replace(Settings(), db_path=str(tmp_path / "qp.db"), demo_mode=True, mt5_login=0, ai_provider="none")
    from backend.core.db import Database
    Database(s.db_path).kv_set("params", {"displacement_mult": 1.7})  # saved before the plugin system
    svc = Engine(s, EventHub(), mt5_module=None)
    assert svc.params.displacement_mult == 1.7
    # the migrated deployment carries the legacy settings too
    (dep,) = svc.deployments.values()
    assert dep["params"]["displacement_mult"] == 1.7
    assert svc.set_default_params("golden_pocket", {"min_swing_atr": 99})
    assert svc.set_default_params("golden_pocket", {"min_swing_atr": 2.0}) == []
    again = Engine(s, EventHub(), mt5_module=None)
    assert again.params_for("golden_pocket")["min_swing_atr"] == 2.0 and again.params.displacement_mult == 1.7


def test_deployment_timeframe_and_instruments_follow_the_strategy(svc):
    res = svc.create_deployment("golden_pocket", "paper-main", ["XAUUSD"])
    assert res["ok"], res
    d = svc.deployments[res["deployment"]["id"]]
    assert svc.timeframe_for(d) == ("M15", 900)
    assert not svc.create_deployment("golden_pocket", "paper-main", ["BTCUSD"])["ok"]  # written for gold only
    ls = next(x for x in svc.deployments.values() if x["strategy"] == "liquidity_sweep")
    assert svc.timeframe_for(ls) == ("M5", 300) and ls["instruments"] == ["XAUUSD", "BTCUSD"]

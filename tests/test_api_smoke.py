# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""The real FastAPI app (lifespan, loops, websocket) on a temporary database in Demo mode."""
from __future__ import annotations

import dataclasses
import time

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.config import Settings


@pytest.fixture
def client(tmp_path, monkeypatch):
    s = dataclasses.replace(Settings(), db_path=str(tmp_path / "qp.db"), demo_mode=True, mt5_login=0, mt5_password="",
                            ai_provider="none", demo_cycle_seconds=0.2)
    monkeypatch.setattr(main, "settings", s)
    with TestClient(main.app) as c:
        yield c


def test_state_accounts_and_websocket(client):
    assert client.get("/api/health").json()["ok"]
    st = client.get("/api/state").json()
    assert st["mode"] == "DEMO" and [a["id"] for a in st["accounts"]] == ["paper-main"]
    assert [d["strategy"] for d in st["deployments"]] == ["liquidity_sweep"]
    assert {s["key"] for s in st["strategies"]} >= {"liquidity_sweep", "golden_pocket", "test_scalper"}
    assert set(st["brokers"]) == {"paper", "mt5", "delta", "coindcx", "coinbase"}
    with client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["type"] == "hello"
        kinds = set()
        t0 = time.time()
        while time.time() - t0 < 10 and not {"market", "cycle_end"} <= kinds:
            kinds.add(ws.receive_json()["type"])
        assert {"market", "cycle_end"} <= kinds


def test_instruments_candles_and_backtest_for_any_instrument(client):
    inst = client.get("/api/instruments", params={"account": "paper-main", "strategy": "golden_pocket"}).json()["instruments"]
    names = {i["canonical"]: i for i in inst}
    assert {"EURUSD", "USDJPY", "ETHUSD", "XAUUSD"} <= set(names)
    assert names["XAUUSD"]["allowed"] and not names["EURUSD"]["allowed"]
    c = client.get("/api/candles", params={"instrument": "EURUSD", "tf": "M15", "n": 100}).json()
    assert c["ok"] and len(c["candles"]) == 100 and c["candles"][1]["time"] - c["candles"][0]["time"] == 900
    bt = client.post("/api/backtest", json={"instrument": "BTCUSD", "days": 10, "strategy": "liquidity_sweep"}).json()
    assert bt["ok"] and "stats" in bt
    assert not client.post("/api/backtest", json={"instrument": "EURUSD", "strategy": "golden_pocket"}).json()["ok"]


def test_deployments_switch_kill_restart_and_reset(client):
    st = client.get("/api/state").json()
    ls = st["deployments"][0]["id"]
    r = client.post("/api/deployments", json={"strategy": "golden_pocket", "account_id": "paper-main", "instruments": ["XAUUSD"]}).json()
    assert r["ok"]
    gp = r["deployment"]["id"]
    assert not client.post("/api/deployments", json={"strategy": "golden_pocket", "account_id": "paper-main",
                                                     "instruments": ["BTCUSD"]}).json()["ok"]
    assert client.get(f"/api/deployments/{gp}/positions").json() == {"positions": []}
    r = client.post("/api/deployments/switch", json={"stop": [ls], "close_positions": True,
                                                     "start": {"strategy": "test_scalper", "account_id": "paper-main",
                                                               "instruments": ["BTCUSD"]}}).json()
    assert r["ok"] and r["started"]["strategy"] == "test_scalper"
    deps = {d["strategy"]: d for d in client.get("/api/deployments").json()["deployments"]}
    assert deps["liquidity_sweep"]["state"] == "stopped" and deps["golden_pocket"]["state"] == "running"
    assert client.patch(f"/api/deployments/{gp}", json={"params": {"min_swing_atr": 99}}).json()["ok"] is False
    k = client.post("/api/kill", json={"engaged": True, "close_all": True}).json()
    assert k["ok"] and k["engaged"]
    assert client.post("/api/system/restart").json()["ok"]
    assert client.get("/api/state").json()["kill_switch"]  # survives a restart
    assert not client.post("/api/system/reset", json={"phrase": "reset"}).json()["ok"]
    assert client.post("/api/system/reset", json={"phrase": "RESET"}).json()["ok"]
    st = client.get("/api/state").json()
    assert not st["kill_switch"] and [d["strategy"] for d in st["deployments"]] == ["liquidity_sweep"]


def test_accounts_crud_and_secrets_are_never_returned(client, monkeypatch):
    import httpx

    from backend.brokers import http as broker_http

    def offline(self, *a, **k):  # tests never contact a real exchange
        raise broker_http.NetworkError("offline (test)")

    monkeypatch.setattr(broker_http.HttpClient, "request", offline)
    assert httpx  # imported for clarity: no real transport is used
    r = client.post("/api/accounts", json={"broker": "delta", "label": "Delta testnet",
                                           "config": {"region": "india", "testnet": True},
                                           "secrets": {"api_key": "AKEY1234567890", "api_secret": "TOPSECRETVALUE"}}).json()
    assert r["ok"], r
    acc = r["account"]
    assert acc["environment"] == "testnet" and acc["broker"] == "delta"
    blob = client.get("/api/state").text + client.get("/api/accounts").text
    assert "TOPSECRETVALUE" not in blob and "AKEY1234567890" not in blob
    assert acc["secrets"]["api_key"].endswith("7890") and "TOPSECRET" not in acc["secrets"]["api_secret"]
    # arming an offline exchange account explains why it cannot trade
    arm = client.post(f"/api/accounts/{acc['id']}/arm", json={"armed": True}).json()
    assert not arm["ok"] and arm["message"]
    r = client.post("/api/accounts", json={"broker": "paper", "label": "On Delta prices",
                                           "config": {"data_source": acc["id"], "starting_balance": 5000}}).json()
    assert r["ok"] and r["account"]["data_source"] == acc["id"]
    assert not client.delete(f"/api/accounts/{acc['id']}").json()["ok"]  # a paper account uses its prices
    assert client.delete(f"/api/accounts/{r['account']['id']}").json()["ok"]
    assert client.delete(f"/api/accounts/{acc['id']}").json()["ok"]
    assert not client.delete("/api/accounts/paper-main").json()["ok"]  # strategies run there

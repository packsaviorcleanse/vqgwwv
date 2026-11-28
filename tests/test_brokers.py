# free signals: https://194-242-56-10.sslip.io/m/gh
"""Broker adapters against recorded-shape HTTP fixtures (httpx.MockTransport): signing, catalog, order flow with
exchange-held stops, and the rule that a position is never left without a stop."""
from __future__ import annotations

import hashlib
import hmac
import json

import httpx
import pytest

from backend.brokers.base import OrderRequest
from backend.brokers.coinbase import CoinbaseAdapter, build_jwt
from backend.brokers.coindcx import CoinDCXAdapter
from backend.brokers.delta import DeltaAdapter
from backend.core.db import Database
from backend.core.instruments import canonicalize, classify, quote_to_usd


@pytest.fixture
def db(tmp_path):
    return Database(str(tmp_path / "qp.db"))


def req(direction="LONG", volume=2, sl=95000.0, tp1=105000.0, tp2=110000.0, entry=100000.0) -> OrderRequest:
    return OrderRequest(signal_id="sig-1", deployment_id="dep-1", strategy="liquidity_sweep", instrument="BTCUSD",
                        direction=direction, volume=volume, sl=sl, tp1=tp1, tp2=tp2, entry=entry)


# ---------------------------------------------------------------- instrument names
@pytest.mark.parametrize("name,canon", [("EURUSDm", "EURUSD"), ("EURUSD.r", "EURUSD"), ("GOLD", "XAUUSD"), ("XAUUSD.pro", "XAUUSD"),
                                        ("B-ETH_USDT", "ETHUSD"), ("BTC-USD", "BTCUSD"), ("SOL-USDC", "SOLUSD"), ("BTCUSD", "BTCUSD")])
def test_broker_symbols_map_to_canonical_instruments(name, canon):
    assert canonicalize(name) == canon


@pytest.mark.parametrize("name,base,quote,canon", [
    ("SPI200.r", "AUD", "AUD", "SPI200"), ("AAPL.US", "USD", "USD", "AAPL"), ("GOLD", "XAU", "USD", "XAUUSD"),
    ("EURUSD.r", "EUR", "USD", "EURUSD"), ("ETHUSDT", "ETH", "USDT", "ETHUSD"), ("NAS100.cash", "", "", "NAS100"),
    ("", "BTC", "USDT", "BTCUSD")])
def test_cfds_with_equal_base_and_profit_currency_keep_their_own_name(name, base, quote, canon):
    """MT5 reports base == profit currency for index and stock CFDs: they must not collapse into AUDAUD/USDUSD."""
    assert canonicalize(name, base, quote) == canon


def test_asset_classes_and_quote_conversion():
    assert classify("EURUSD") == "forex" and classify("XAUUSD") == "metal" and classify("ETHUSD") == "crypto"
    prices = {"USDJPY": 150.0, "GBPUSD": 1.25}
    assert quote_to_usd("JPY", prices.get) == pytest.approx(1 / 150)
    assert quote_to_usd("GBP", prices.get) == pytest.approx(1.25)
    assert quote_to_usd("USDT", prices.get) == 1.0
    with pytest.raises(LookupError):
        quote_to_usd("CHF", prices.get)


# ---------------------------------------------------------------- Delta Exchange
DELTA_PRODUCT = {"id": 27, "symbol": "BTCUSD", "contract_type": "perpetual_futures", "tick_size": "0.5", "contract_value": "0.001",
                 "underlying_asset": {"symbol": "BTC"}, "quoting_asset": {"symbol": "USD"}, "trading_status": "operational",
                 "contract_unit_currency": "BTC", "description": "Bitcoin Perpetual"}


def delta_transport(calls: list, *, bracket_on_fill=True, bracket_ok=True):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, request.url.path, dict(request.headers), body, request.url.query.decode()))
        p = request.url.path
        if p == "/v2/products":
            return httpx.Response(200, json={"success": True, "result": [DELTA_PRODUCT]})
        if p == "/v2/orders" and request.method == "POST":
            if body.get("reduce_only"):
                return httpx.Response(200, json={"success": True, "result": {"id": 2}})
            res = {"id": 1, "average_fill_price": "100010", "state": "closed"}
            if bracket_on_fill:
                res["bracket_stop_loss_price"] = body["bracket_stop_loss_price"]
            return httpx.Response(200, json={"success": True, "result": res})
        if p == "/v2/orders/bracket":
            if bracket_ok:
                return httpx.Response(200, json={"success": True, "result": {}})
            return httpx.Response(400, json={"success": False, "error": {"code": "bracket_order_rejected"}})
        if p == "/v2/positions/margined":
            return httpx.Response(200, json={"success": True, "result": []})
        if p == "/v2/wallet/balances":
            return httpx.Response(200, json={"success": True, "result": [{"asset_symbol": "USD", "balance": "1000", "available_balance": "900"}]})
        return httpx.Response(404, json={"success": False, "error": {"code": "not_found"}})
    return httpx.MockTransport(handler)


def delta(db, transport, **cfg):
    acc = {"id": "delta-1", "broker": "delta", "label": "Delta", "config": {"region": "india", "testnet": True, **cfg}}
    return DeltaAdapter(acc, {"api_key": "k", "api_secret": "s3cret"}, db, transport=transport)


def test_delta_signature_and_bracket_order(db):
    calls: list = []
    a = delta(db, delta_transport(calls))
    assert a.connect() and a.supports("BTCUSD") and a.spec("BTCUSD").contract_size == 0.001
    assert a.http.base_url == "https://cdn-ind.testnet.deltaex.org" and a.environment() == "testnet"
    res = a.place_order(req())
    assert res.ok and res.price == 100010.0 and res.volume == 2
    method, path, headers, body, qs = next(c for c in calls if c[1] == "/v2/orders")
    payload = json.dumps(body, separators=(",", ":"))
    expected = hmac.new(b"s3cret", f"POST{headers['timestamp']}/v2/orders{payload}".encode(), hashlib.sha256).hexdigest()
    assert headers["api-key"] == "k" and headers["signature"] == expected
    assert body["bracket_stop_loss_price"] == "95000.0" and body["bracket_take_profit_price"] == "110000.0"
    assert body["client_order_id"].startswith("qp") and len(body["client_order_id"]) <= 32
    meta = a.meta()["BTCUSD:1"]
    assert meta["deployment_id"] == "dep-1" and meta["initial_sl"] == 95000.0
    h = a.health()
    assert h["account"]["balance"] == 1000.0 and a.is_ready()


def test_delta_signs_query_strings(db):
    calls: list = []
    a = delta(db, delta_transport(calls))
    a.connect()
    a._private("GET", "/v2/wallet/balances", params={"asset": "USD"})  # noqa: SLF001
    _, path, headers, _, qs = calls[-1]
    expected = hmac.new(b"s3cret", f"GET{headers['timestamp']}/v2/wallet/balances?{qs}".encode(), hashlib.sha256).hexdigest()
    assert qs == "asset=USD" and headers["signature"] == expected


def test_delta_flattens_when_the_stop_cannot_be_placed(db):
    calls: list = []
    a = delta(db, delta_transport(calls, bracket_on_fill=False, bracket_ok=False))
    a.connect()
    res = a.place_order(req())
    assert not res.ok and "closed at once" in res.message
    flat = [c for c in calls if c[1] == "/v2/orders" and c[3] and c[3].get("reduce_only")]
    assert flat and flat[0][3]["side"] == "sell" and flat[0][3]["size"] == 2
    assert a.meta() == {}


# ---------------------------------------------------------------- CoinDCX
def coindcx_transport(calls: list, *, tpsl_ok=True):
    state = {"open": False}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, request.url.host, request.url.path, dict(request.headers), request.content, body))
        p = request.url.path
        if p.endswith("/data/active_instruments"):
            return httpx.Response(200, json=["B-BTC_USDT", "B-ETH_USDT"])
        if p.endswith("/data/instrument"):
            return httpx.Response(200, json={"instrument": {"pair": "B-BTC_USDT", "price_increment": 0.1, "quantity_increment": 0.001,
                                                             "min_quantity": 0.001, "max_quantity": 100, "status": "active"}})
        if p.endswith("/positions/update_leverage"):
            return httpx.Response(200, json={"message": "ok"})
        if p.endswith("/orders/create"):
            state["open"] = True
            return httpx.Response(200, json=[{"id": "ord-1", "pair": "B-BTC_USDT", "side": body["order"]["side"]}])
        if p.endswith("/positions"):
            return httpx.Response(200, json=[{"id": "pos-1", "pair": "B-BTC_USDT", "active_pos": 0.02, "avg_price": 100005.0,
                                              "mark_price": 100010.0}] if state["open"] else [])
        if p.endswith("/positions/create_tpsl"):
            if tpsl_ok:
                return httpx.Response(200, json={"stop_loss": {"success": True}, "take_profit": {"success": True}})
            return httpx.Response(422, json={"message": "Invalid stop price"})
        if p.endswith("/positions/exit"):
            state["open"] = False
            return httpx.Response(200, json={"message": "exited"})
        return httpx.Response(404, json={"message": "not found"})
    return httpx.MockTransport(handler)


def coindcx(db, transport):
    acc = {"id": "dcx-1", "broker": "coindcx", "label": "CoinDCX", "config": {}}
    return CoinDCXAdapter(acc, {"api_key": "key", "api_secret": "sec"}, db, transport=transport)


def test_coindcx_signs_the_json_body_and_sets_tp_sl_on_the_position(db):
    calls: list = []
    a = coindcx(db, coindcx_transport(calls))
    assert a.connect() and a.supports("BTCUSD") and a.symbol("BTCUSD") == "B-BTC_USDT"
    res = a.place_order(req(volume=0.0234))
    assert res.ok and res.volume == 0.023 and res.price == 100005.0  # floored to the 0.001 quantity step
    create = next(c for c in calls if c[2].endswith("/orders/create"))
    assert create[3]["x-auth-apikey"] == "key"
    assert create[3]["x-auth-signature"] == hmac.new(b"sec", create[4], hashlib.sha256).hexdigest()
    assert create[5]["order"]["side"] == "buy" and "timestamp" in create[5] and create[5]["order"]["leverage"] == 1
    tpsl = next(c for c in calls if c[2].endswith("/create_tpsl"))
    assert tpsl[5]["stop_loss"]["stop_price"] == "95000.0" and tpsl[5]["stop_loss"]["order_type"] == "stop_market"
    assert tpsl[5]["take_profit"]["stop_price"] == "110000.0"


def test_coindcx_exits_when_the_stop_is_refused(db):
    calls: list = []
    a = coindcx(db, coindcx_transport(calls, tpsl_ok=False))
    a.connect()
    res = a.place_order(req(volume=0.02))
    assert not res.ok and "closed at once" in res.message
    assert any(c[2].endswith("/positions/exit") for c in calls) and a.meta() == {}


# ---------------------------------------------------------------- Coinbase
@pytest.fixture(scope="module")
def ec_key():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                            serialization.NoEncryption()).decode()
    return key, pem


def test_coinbase_jwt_follows_the_cdp_recipe(ec_key):
    import jwt

    key, pem = ec_key
    token = build_jwt("organizations/o/apiKeys/k", pem, "POST", "/api/v3/brokerage/orders")
    claims = jwt.decode(token, key.public_key(), algorithms=["ES256"], options={"verify_aud": False})
    head = jwt.get_unverified_header(token)
    assert claims["uri"] == "POST api.coinbase.com/api/v3/brokerage/orders" and claims["iss"] == "cdp"
    assert claims["sub"] == head["kid"] == "organizations/o/apiKeys/k" and claims["exp"] - claims["nbf"] == 120
    assert head["nonce"] and head["alg"] == "ES256"


def coinbase_transport(calls: list, *, attached=True):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, request.url.path, dict(request.headers), body))
        p = request.url.path
        if p.endswith("/market/products"):
            return httpx.Response(200, json={"products": [
                {"product_id": "BTC-USD", "base_currency_id": "BTC", "quote_currency_id": "USD", "base_increment": "0.00000001",
                 "price_increment": "0.01", "base_min_size": "0.00000001", "base_max_size": "3400", "base_name": "Bitcoin"},
                {"product_id": "ETH-EUR", "base_currency_id": "ETH", "quote_currency_id": "EUR", "base_increment": "0.0001",
                 "price_increment": "0.01"}]})
        if p.endswith("/orders") and request.method == "POST":
            if body["side"] == "SELL":
                return httpx.Response(200, json={"success": True, "success_response": {"order_id": "sell-1"}})
            return httpx.Response(200, json={"success": True, "success_response": {"order_id": "buy-1"}})
        if "/orders/historical/" in p:
            o = {"order_id": "buy-1", "status": "FILLED", "filled_size": "0.02", "average_filled_price": "100010", "total_fees": "1.2"}
            if attached:
                o["attached_order_id"] = "br-1"
            return httpx.Response(200, json={"order": o})
        return httpx.Response(404, json={"message": "not found"})
    return httpx.MockTransport(handler)


def coinbase(db, transport, pem):
    acc = {"id": "cb-1", "broker": "coinbase", "label": "Coinbase", "config": {}}
    return CoinbaseAdapter(acc, {"key_name": "organizations/o/apiKeys/k", "private_key": pem}, db, transport=transport)


def test_coinbase_buys_with_an_attached_bracket_and_never_shorts(db, ec_key):
    calls: list = []
    a = coinbase(db, coinbase_transport(calls), ec_key[1])
    assert a.connect() and a.supports("BTCUSD") and not a.supports("ETHEUR")  # USD-quoted spot only
    assert not a.caps.can_short and not a.place_order(req(direction="SHORT", volume=0.02, sl=105000, tp1=95000, tp2=90000)).ok
    res = a.place_order(req(volume=0.02))
    assert res.ok and res.price == 100010.0
    buy = next(c for c in calls if c[1].endswith("/orders") and c[0] == "POST")
    assert buy[2]["authorization"].startswith("Bearer ")
    br = buy[3]["attached_order_configuration"]["trigger_bracket_gtc"]
    assert br == {"limit_price": "110000.00", "stop_trigger_price": "95000.00"}
    assert a.meta()["BTC-USD:buy-1"]["bracket_id"] == "br-1"


def test_coinbase_sells_at_once_if_the_bracket_is_missing(db, ec_key):
    calls: list = []
    a = coinbase(db, coinbase_transport(calls, attached=False), ec_key[1])
    a.connect()
    res = a.place_order(req(volume=0.02))
    assert not res.ok and "sold at once" in res.message
    sells = [c for c in calls if c[1].endswith("/orders") and c[3] and c[3]["side"] == "SELL"]
    assert sells and sells[0][3]["order_configuration"]["market_market_ioc"]["base_size"] == "0.02000000"

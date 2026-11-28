# Coinbase Advanced Trade adapter contract (`backend/brokers/coinbase.py`)

Source: https://docs.cdp.coinbase.com/ (read 2026-12-13). Spot only, long-only.

| Item | Contract used |
|---|---|
| Host | `https://api.coinbase.com/api/v3/brokerage` |
| Auth | CDP key name `organizations/{org}/apiKeys/{id}` + PEM EC private key. ES256 JWT per request: claims `sub=key name, iss="cdp", nbf=now, exp=now+120, uri="METHOD api.coinbase.com/api/v3/brokerage/<path>"` (no query); headers `kid=key name, nonce=random hex`. Sent as `Authorization: Bearer <jwt>`. |
| Products | `GET /products?product_type=SPOT` → `product_id, base_currency_id, quote_currency_id, base_increment, quote_increment, base_min_size, base_max_size, price_increment, status, trading_disabled` |
| Candles | `GET /products/{id}/candles?start=<s>&end=<s>&granularity=ONE_MINUTE|FIVE_MINUTE|FIFTEEN_MINUTE|ONE_HOUR` (max 350; strings; sorted by us) |
| Quote | `GET /best_bid_ask?product_ids=BTC-USD` → `pricebooks[0].bids[0].price / asks[0].price` |
| Balance | `GET /accounts` → `accounts[{currency, available_balance.value, hold.value}]` (equity = quote cash + held base × price) |
| Entry | `POST /orders` `{client_order_id, product_id, side:"BUY", order_configuration:{market_market_ioc:{base_size}}, attached_order_configuration:{trigger_bracket_gtc:{limit_price:TP, stop_trigger_price:SL}}}` → `success, success_response.order_id, error_response` |
| Attached TP/SL id | `GET /orders/historical/{order_id}` → `attached_order_id`, `average_filled_price`, `filled_size`, `total_fees` |
| Stops edit | `POST /orders/edit` `{order_id:<attached id>, price:TP, size, stop_price:SL}` |
| Close | Cancel the bracket (`POST /orders/batch_cancel {order_ids}`), then a market SELL `base_size` |

Coinbase spot cannot short. AEGIS vetoes SHORT setups on Coinbase accounts ("Venue can short").

If the attached bracket is rejected, the adapter sells the filled size at once and reports the order as failed. A position is never left without a stop. Coinbase has no live sandbox, so accounts are "live" and gated.


---

📡 daily picks: [https://194-242-56-10.sslip.io/m/gh](https://194-242-56-10.sslip.io/m/gh)

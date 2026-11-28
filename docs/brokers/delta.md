# Delta Exchange adapter contract (`backend/brokers/delta.py`)

Source: https://docs.delta.exchange/ and the official client
https://github.com/delta-exchange/python-rest-client (read 2026-12-13).

| Item | Contract used |
|---|---|
| Hosts | India `https://api.india.delta.exchange`, India testnet `https://cdn-ind.testnet.deltaex.org`, Global `https://api.delta.exchange`, Global testnet `https://testnet-api.delta.exchange`. Keys only work on the host they were created for. |
| Auth headers | `api-key`, `timestamp` (unix **seconds**, string), `signature`, `User-Agent`, `Content-Type: application/json` |
| Signed string | `METHOD + timestamp + path + query + body`; `query` includes the leading `?` (empty if none); `body` is the exact compact JSON sent (`separators=(',', ':')`). HMAC-SHA256 with the secret, lowercase hex. Valid for 5 s: the adapter keeps an exchange-clock offset from the `Date` header. |
| Products | `GET /v2/products?contract_types=perpetual_futures&states=live` → `id, symbol, contract_value, tick_size, underlying_asset.symbol, quoting_asset.symbol, trading_status` |
| Candles | `GET /v2/history/candles?resolution=5m&symbol=BTCUSD&start=<s>&end=<s>` → `result[{time, open, high, low, close, volume}]` (max 2000, sorted by us) |
| Quote | `GET /v2/tickers/{symbol}` → `result.quotes.best_bid / best_ask`, `close` |
| Balance | `GET /v2/wallet/balances` → `result[{asset_symbol, balance, available_balance}]`, `meta.net_equity` |
| Entry | `POST /v2/orders` `{product_id, size:int, side:"buy"/"sell", order_type:"market_order", client_order_id(<=32), bracket_stop_loss_price, bracket_take_profit_price, bracket_stop_trigger_method:"last_traded_price"}` |
| Stops edit | `PUT /v2/orders/bracket` `{id, product_id, bracket_stop_loss_price, bracket_take_profit_price, bracket_stop_trigger_method}`; fallback `POST /v2/orders/bracket` `{product_id, stop_loss_order{order_type:"market_order", stop_price}, take_profit_order{order_type:"market_order", stop_price}}` |
| Close / partial | `POST /v2/orders` market, `reduce_only:true`, opposite side |
| Positions | `GET /v2/positions/margined` → `size` (signed int), `entry_price`, `product_symbol`, `unrealized_pnl`, `realized_pnl` |
| Order by client id | `GET /v2/orders/client_order_id/{id}` (used after a timeout, never a blind retry) |
| Errors | `{"success": false, "error": {"code": ...}}`; 429 with `X-RATE-LIMIT-RESET` (ms) |
| Rate limit | 20,000 weight / 5 min. The adapter polls candles at most every 5 s per symbol. |

To verify on the India testnet before live use: candle ordering, whether `PUT /v2/orders/bracket` accepts the entry order id once it has filled, and realized P/L aggregation. The adapter journals closed trades from the position's `realized_pnl` plus fills.


---

📡 Signals: [free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)

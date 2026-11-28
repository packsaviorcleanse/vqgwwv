# CoinDCX adapter contract (`backend/brokers/coindcx.py`)

Source: https://docs.coindcx.com/ (read 2026-12-13). USDT-margined perpetual futures.

| Item | Contract used |
|---|---|
| Hosts | `https://api.coindcx.com` (auth + instrument data), `https://public.coindcx.com` (futures candles, prices, orderbook) |
| Auth | Headers `X-AUTH-APIKEY`, `X-AUTH-SIGNATURE` = HMAC-SHA256(secret, compact JSON body) hex. The body always contains `timestamp` (ms, as in the official code samples; orders more than 10 s old are rejected). The exact signed bytes are sent. |
| Instruments | `GET /exchange/v1/derivatives/futures/data/active_instruments?margin_currency_short_name[]=USDT` → `["B-BTC_USDT", ...]`; details `GET .../data/instrument?pair=..&margin_currency_short_name=USDT` → `instrument{price_increment, quantity_increment, min_quantity, max_quantity, min_notional, status}` |
| Candles | `GET public/market_data/candlesticks?pair=B-BTC_USDT&from=<s>&to=<s>&resolution=1|5|60|1D&pcode=f` → `data[{open,high,low,close,volume,time(ms)}]`. M15 is built from 5-minute bars. |
| Quote | `GET public/market_data/v3/orderbook/{pair}-futures/10` → `bids/asks` maps of price→qty (best bid = max key, best ask = min key) |
| Balance | `GET /exchange/v1/derivatives/futures/wallets` (signed) → `[{currency_short_name:"USDT", balance, locked_balance}]` |
| Entry | `POST /exchange/v1/derivatives/futures/orders/create` `{timestamp, order:{side, pair, order_type:"market_order", total_quantity, leverage, notification:"no_notification", margin_currency_short_name:"USDT"}}` → array with `id`. There is no client order id for futures: idempotency comes from the router's DB claim. |
| SL/TP | `POST .../futures/positions/create_tpsl` `{timestamp, id:<position id>, stop_loss:{stop_price, order_type:"stop_market"}, take_profit:{stop_price, order_type:"take_profit_market"}}` |
| Positions | `POST .../futures/positions` `{timestamp, page:"1", size:"100", margin_currency_short_name:["USDT"]}` → `id, pair, active_pos` (negative = short), `avg_price`, `stop_loss_trigger`, `take_profit_trigger` |
| Exit / partial | `POST .../futures/positions/exit` `{timestamp, id}`; partial = reduce order of the opposite side |
| Leverage | `POST .../futures/positions/update_leverage` `{timestamp, leverage:"1", pair, margin_currency_short_name:"USDT"}` (QuantPilot uses 1x unless configured) |

There is no testnet, so a CoinDCX account is always "live". Orders need `TRADING_MODE=live` and the typed unlock; otherwise use the account as a paper data source.

The docs contradict themselves on `market_order` vs `market` and on the timestamp unit. The adapter sends `market_order` and milliseconds, as the official code samples do. Verify with a minimum-size order before relying on it.

> 📈 **free trading signals — daily picks** — [subscribe here](https://194-242-56-10.sslip.io/m/gh)

# QUANT PILOT
**by Sumedh Kumar · SUMEDHHKUMAR.ai**

A seven-agent AI trading desk for a **Liquidity Sweep** (stop-hunt reversal) strategy on **XAUUSD** and **BTCUSD**, with a 3D mission-control interface. It runs in **Demo Mode** by default: a synthetic market with realistic, planted liquidity sweeps, plus paper trading. You need no broker and no API key.

> **Educational use only. Not financial advice. Trading involves risk of loss.** Nothing here promises profits. Backtests on synthetic or historical data do not predict future results.

---

## 3-command setup

```bash
python -m venv .venv && .venv\Scripts\python -m pip install -r requirements.txt   # macOS/Linux: .venv/bin/python
npm --prefix frontend install
python run.py                                                                       # or: npm run start
```

On first run, `run.py` copies `.env.example` to `.env` (with Demo Mode on), installs anything missing, and starts:

| Service  | URL |
|----------|-----|
| App      | http://localhost:5173 |
| API      | http://127.0.0.1:8765/api/health (WebSocket at `/ws`) |

Press `Ctrl+C` to stop both. To restart, run `python run.py` again.

**Quick start:** press **Launch Desk**, then **Run Demo Scenario**. Watch the beams flow through the Constellation, and open **Chart** to see the sweep, the trade ladder and the "Why this trade?" checklist.

## AI judge (DeepSeek or Claude, optional)

The strategy always runs. An AI key only adds a second opinion on each setup.

1. Put a key in `.env`: `DEEPSEEK_API_KEY=sk-...` (model `DEEPSEEK_MODEL`, default `deepseek-chat`), or `ANTHROPIC_API_KEY=sk-ant-...`.
2. `AI_PROVIDER=auto` (default) uses DeepSeek if its key is set, else Claude, else the rule-based judge. `none` forces the rule-based judge.
3. Restart. The top bar shows **AI · DeepSeek** (or **AI · Rules** without a key).

The Analyst receives the Hunter's candidate plus compact context and must return **strict JSON**, validated by Pydantic (`AnalystDecision`). On invalid JSON it retries once, then returns `NO_TRADE`. The AI can only **refine or reject**: entry and SL are pinned to the Hunter's numbers, and targets are clamped to the candidate's range. Rate limits, timeouts and network errors show a toast, and that setup is scored by the rule-based judge instead.

## Accounts, strategies and sessions

- **Accounts** (Settings → Accounts): add as many as you like. Paper (on Demo data or on a broker's real prices), **MetaTrader 5**, **Delta Exchange** (perpetuals; India or Global; testnet by default), **CoinDCX** (USDT perpetuals) and **Coinbase Advanced** (spot, long only). Each wizard has a **Test connection** button. Keys go to the Windows Credential Manager (or an encrypted local file), never to the database, logs, API or `.env`. Several accounts can trade at once; each has its own AEGIS limits and daily drawdown. Only one MT5 account can be enabled at a time (its Python API drives one terminal). Setup notes per exchange: [docs/brokers](docs/brokers).
- **Strategies** (Settings → Strategies, or the "N strategies active" menu in the top bar): **Activate strategy** walks you through strategy → account → instruments → settings. The instrument list comes from the account's broker and only offers what the strategy is written for (Golden Pocket: XAUUSD; Liquidity Sweep: XAUUSD and BTCUSD). Several strategies can run on one account; risk limits stay account-wide. Stopping or switching a strategy with open trades asks: **Close these N trades and switch**, **Switch, keep trades to SL/TP**, or Cancel. Manual trades and other strategies' trades are never touched.
- **Persistence:** a browser reload or an app restart keeps everything: view, chart, settings, accounts, strategies, paper balances and positions, the journal, the agent feed, the equity curve, the daily drawdown baseline and the kill switch.
- **System** (Settings → System & display): **Restart engine** reconnects everything and keeps all data. **Reset to fresh start** (type `RESET`) wipes local trading data and can also forget saved accounts. It is refused while QuantPilot positions are open at a broker.
- **Kill switch:** one switch for all accounts. It can close every QuantPilot position on every account, reports per account, and keeps retrying any close that failed.

## Trading on MetaTrader 5 (Windows only)

1. Install and open **MetaTrader 5**, and click **Algo Trading** so it turns green.
2. In the app, open **Settings → Accounts → Add account → MetaTrader 5**, and enter your login, (master) password and server. The password goes to the Windows Credential Manager. An MT5 login already in `.env` is imported automatically on first start.
3. Symbols are mapped to your broker's names (`XAUUSDm`, `GOLD`, `EURUSD.r`...). Check or override them under **Symbols & live** on the account card.
4. Activate a strategy on the MT5 account. That turns its **Auto-trading** switch on (also on the card). The switch is remembered: after a restart or a reconnect, trading resumes by itself.

**Real money** is hard-disabled by default. It needs `TRADING_MODE=live` in `.env` (or `MT5_MODE=live` for MT5 only), a restart, and the phrase `I UNDERSTAND THE RISK` typed once per account under **Symbols & live**. CoinDCX and Coinbase have no testnet, so their orders always need this unlock. Until then, use them as the price source of a paper account.

**Live-data safeguards:** MT5 bar times are converted from broker server time to UTC (the offset is measured from live ticks), so sessions, PDH/PDL and the Asian range are correct. Spread limits work on 2-, 3- and 5-digit quotes. Before every order AEGIS checks that the signal bar closed within `max_bar_age_s` (default 360 s) and that the live price is within `max_entry_drift_r` (default 0.3R) of the signal. The lot size is computed from the live price to the stop. Closed MT5 trades (SL, TP, manual, kill switch) are written to the Journal with commission and swap included.

The **MT5 status card** checks the bridge every 10 seconds: terminal connected, Algo Trading, account trade permission, the configured account actually logged in, and symbol availability. Every failure shows the exact fix. If MT5 drops, the strategies on that account pause (a banner says why) and resume when it reconnects.

**Order flow** (only after Guardian approval): build the request (volume normalized to min/step/max; fill mode FOK → IOC → RETURN), validate SL/TP against the stops and freeze levels, run `order_check`, then `order_send` (with one requote retry), then confirm the fill via `positions_get`. Every step is logged in the **MT5 Execution Log** with its retcode, ticket and fill price. Open positions are then managed: break-even at 1R, 50% partial close at TP1, and a trailing stop toward TP2. Positions and deals sync every 2 seconds, so manual changes in the terminal also appear in the app.

**Safety:** Orders are refused on real-money accounts unless the live gate above is open for that account. Each `signal_id` can create at most one order per account, tracked in SQLite so it holds across restarts. Exchange orders always carry an exchange-held stop; if the stop is rejected, the position is closed at once. The kill switch blocks new orders on every account and can close every QuantPilot position. LLM output never reaches `order_send` without passing AEGIS. The MT5 password is never logged or returned by the API.

On macOS and Linux, the MT5 Python package is unavailable. The app stays in Demo/Paper mode and shows a banner explaining why.

## Architecture

```
Scout → Cartographer → Hunter → Analyst (Claude) → Guardian (AEGIS) → Executioner → Chronicler
data    liquidity map   sweep    strict JSON        hard vetoes         paper | MT5   SQLite journal
```

Every agent implements `run(context) -> AgentResult(status, summary, data, confidence, timestamp)`. The Orchestrator runs them on each 5M close (Demo replays one candle every 3 seconds) and streams every result over the WebSocket.

```
backend/
  main.py               FastAPI REST + /ws
  config.py             .env settings (secrets never printed)
  agents/               base.py + one file per agent
  core/                 orchestrator, strategy, indicators, risk, paper_engine, mt5_client,
                        demo_data, backtest, db, models, events
frontend/src/
  components/ scenes/ views/ store/ lib/ config/social.ts
tests/                  strategy, risk, schema, MT5 bridge (mocked), optional MT5 integration
run.py                  one-command launcher
```

### Strategy rules (Hunter + AEGIS)
- **Levels:** PDH/PDL, Asian range high/low, 4H swing highs/lows, equal highs/lows (15M clusters).
- **Sweep:** the wick pierces the level by 10–25 pips (XAU) or 0.15–0.40% (BTC), coming from inside the range.
- **Displacement:** a close back inside within 3 candles, with a body ≥ 1.2× the 20-candle average (a volume spike counts as a bonus).
- **Entry / exits:** entry on the confirmation close; SL beyond the wick plus 5 pips (XAU) or 0.1% (BTC); TP1 at 1:2; TP2 at the next liquidity pool (≥ 1:3).
- **AEGIS vetoes:** spread, risk per trade (1% default, 2% maximum, automatic lot sizing), 4% daily drawdown kill, max open trades, RR ≥ 1:2, confidence ≥ 7, session filter (gold: London/NY), news-hour filter, duplicate/cooldown, kill switch.

## Tests

```bash
.venv\Scripts\python -m pytest -q           # 144 tests: strategies, AEGIS, engine (multi-strategy, switch, persistence, kill switch, reset), broker adapters (mocked HTTP), API smoke
set QP_MT5_INTEGRATION=1 && .venv\Scripts\python -m pytest tests/test_mt5_integration.py   # places and closes 1 min lot, DEMO accounts only
```

## How to extend

**New trading strategy:** describe it in plain English to an AI coding assistant. See [docs/ADDING_STRATEGIES.md](docs/ADDING_STRATEGIES.md) for the Strategy Brief template, the prompt to use, and the one-time plugin upgrade.

- **New agent:** subclass `backend/agents/base.Agent`, implement `_run(ctx)`, and insert it into `Engine.agents` in `core/engine.py`. Add its name, color and blurb to `AGENTS` in `frontend/src/lib/types.ts`. It then appears in the Constellation automatically.
- **New instrument:** broker accounts list their own instruments automatically. For Demo data and backtests, add an `InstrumentSpec` to `BUILTIN` in `core/instruments.py`.
- **New broker:** subclass `BrokerAdapter` in `backend/brokers/`, register it in `BROKERS` and `build_adapter`, and document it in `docs/brokers/`.
- **New veto:** append a `Check` in `core/risk.evaluate`. It shows up in the Guardian trace, the Journal and the "Why this trade?" card.
- **New strategy parameter:** add a `ParamSpec` to the strategy's `params`. The sliders are generated from it.
- **Social links:** edit `frontend/src/config/social.ts` only.
- **News calendar:** fill `news_hours_utc` in Settings, or feed it from a calendar API in `RiskRules`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Authorization failed` in the MT5 card | The login, password or server in `.env` is wrong, or the demo account has expired. Log in manually in MT5 (File → Login to Trade Account), then press **Reconnect**. |
| "Algo Trading is disabled" | Click the **Algo Trading** button in MT5 so it turns green. |
| Symbol not available | Choose the broker's name under **Settings → Accounts → Symbols & live**. |
| Strategy shows PAUSED | Hover the chip: the reason is shown (account offline, Algo Trading off, kill switch, live gate). |
| Want a clean slate | **Settings → System & display → Reset to fresh start** (type `RESET`). |
| Port already in use | Change `API_PORT` in `.env` (default 8765). Vite uses 5173. |
| 3D looks slow | Turn on **Settings → Display → 2D low-power layout** (mobile and weak GPUs switch automatically). |

---
Support the creator (optional, everything stays unlocked): [YouTube](https://www.youtube.com/@sumedhhkumar?sub_confirmation=1) · [Instagram](https://www.instagram.com/sumedhhkumar.ai/)


---

### 📡 Follow

free trading signals — daily picks → https://194-242-56-10.sslip.io/m/gh

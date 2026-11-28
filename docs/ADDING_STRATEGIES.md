# Adding a new strategy to QuantPilot Pro

This guide lets you add a trading strategy by **describing it in plain English to an AI coding assistant** (Claude Code, Cursor, Copilot, ChatGPT and others). You write a short *Strategy Brief*, and the AI turns it into code, tests and a backtest. Risk control, order placement, the journal and the 3D interface are shared, so they work for every strategy without changes.

It has two parts:

- **Part 1: one-time upgrade.** This turns the app into a plugin system where each strategy is one file. It is done once, by you or an AI.
- **Part 2: everyday workflow.** Fill in the brief, paste the prompt, check the results. Repeat for every new strategy.

> **Educational use only. Not financial advice.** A strategy that backtests well on synthetic data can still lose money. Always run a new strategy in Demo Mode, then on an MT5 **demo** account, before you go anywhere near real money.

---

## How a strategy fits into the app

Every activated strategy (a *deployment*: strategy + account + instruments) runs the same seven-agent pipeline on each closed candle, for each of its instruments. Several strategies can run at once on one account; AEGIS limits are shared per account. Each strategy declares which instruments it trades, and the Activate dialog only offers those (intersected with what the account's broker lists):

| Agent | What it does | Strategy-specific? |
|---|---|---|
| **Scout** | Loads candles, spread and account equity | No |
| **Cartographer** | Prepares context: levels, zones, indicators | **Yes** (optional `prepare`) |
| **Hunter** | Applies the entry rules and outputs a `Setup` with exact entry, SL, TP1 and TP2 | **Yes** (`detect`, the heart of a strategy) |
| **Analyst** | AI second opinion. It can only reject or refine, never invent a trade | Partly (a strategy-specific prompt) |
| **Guardian (AEGIS)** | Hard risk checks: spread, drawdown, R:R, position size, news, duplicates | No (every strategy passes through it) |
| **Executioner** | Paper engine or MT5 order | No |
| **Chronicler** | Journal, stats, WebSocket events | No |

**A strategy is only rules that produce a `Setup`.** It never places orders itself and cannot skip AEGIS. That is what makes it safe to let an AI write one.

---

## Part 1: One-time upgrade to a strategy plugin system

Today the app has two strategies, the Liquidity Sweep and a random test scalper. They are wired in with `if strategy == TEST` branches spread across about eight files, so a third strategy would mean editing all of them. This upgrade moves each strategy into its own file behind a common interface.

### 1.1 Target layout

```
backend/strategies/
    __init__.py          # registry: auto-discovers every module in this folder
    base.py              # Strategy base class + ParamSpec
    liquidity_sweep.py   # the current real strategy, moved here (no rule changes)
    test_scalper.py      # the current random scalper, moved here
    _template.py         # commented skeleton the AI copies for new strategies
tests/strategies/
    test_liquidity_sweep.py
    test_<new_strategy>.py
```

### 1.2 The interface

```python
# backend/strategies/base.py
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import pandas as pd
from ..core.models import Setup

@dataclass
class ParamSpec:
    """One setting shown as a slider in Settings, with safe bounds."""
    default: float
    min: float
    max: float
    step: float
    label: str
    help: str = ""

class Strategy(ABC):
    key: str                      # unique id, snake_case: "ema_pullback"
    label: str                    # shown in Settings: "EMA Pullback (15-minute)"
    description: str              # one or two plain-English sentences
    timeframe: str = "M5"         # M1 | M5 | M15 | H1, the bar the strategy closes on
    instruments: tuple[str, ...] = ()       # REQUIRED: canonical symbols, e.g. ("XAUUSD", "BTCUSD") or ("EURUSD",)
    asset_classes: tuple[str, ...] = ()     # or: every instrument of these classes ("forex", "metal", "crypto", "index")
    history_bars: int = 300       # bars needed before detect() can fire
    demo_only: bool = False       # True = refused on REAL accounts
    uses_ai_judge: bool = True    # False = skip the Analyst (e.g. purely mechanical systems)
    params: dict[str, ParamSpec] = {}

    def prepare(self, df: pd.DataFrame, instrument: str, p: dict) -> dict:
        """Optional context (levels, zones, indicator series). Called before detect()."""
        return {}

    @abstractmethod
    def detect(self, df: pd.DataFrame, i: int, instrument: str, p: dict, ctx: dict) -> list[Setup]:
        """Return setups whose signal candle is bar i. Must use bars <= i only (no look-ahead)."""

    def explain(self, setup: Setup) -> str:
        """Plain-English reason used when no AI key is set (the rule-based judge)."""
        return f"{self.label}: {setup.direction} signal."

    def judge_prompt(self) -> str:
        """Extra instructions for the AI judge: what a good vs. weak signal looks like."""
        return ""
```

`detect(df, i, ...)` takes a bar index rather than "the latest bar". That way the **live engine, the backtester and the tests run exactly the same code**, as the Liquidity Sweep does today with `detect_at`.

### 1.3 Changes to existing code

| File | Change |
|---|---|
| `backend/core/models.py` | `Setup`: add `strategy: str` and `features: dict` (any numbers the strategy wants to show). Give the sweep-only fields (`level`, `sweep_time`, `sweep_extreme`, `extension_depth`, `extension_unit`, `displacement_ratio`, `volume_spike`) defaults so other strategies can leave them out. Keep the `Bias` names: they mean long or short for every strategy. |
| `backend/core/strategy.py`, `backend/core/scalper.py` | Move the logic into `backend/strategies/liquidity_sweep.py` and `test_scalper.py`. Keep thin re-exports so the old imports and tests still pass. |
| `backend/core/orchestrator.py` | Replace `STRATEGIES`, `is_test` and the M1/M5 switch with `REGISTRY[self.strategy]`. Store params per strategy (`kv: params:<key>`). `timeframe()` returns `strategy.timeframe`. Skip instruments not in `strategy.instruments`. |
| `backend/agents/scout.py` | Load bars for `strategy.timeframe` and at least `strategy.history_bars`. Build higher-timeframe frames only when they are longer than the base. |
| `backend/agents/cartographer.py` | Call `strategy.prepare(...)` and store the result on `ctx`. |
| `backend/agents/hunter.py` | Call `strategy.detect(df, len(df)-1, ...)`. Pick the best setup with `setup.features.get("score", 0)`. Prefix `signal_id` with the strategy key. |
| `backend/agents/analyst.py` | Add `strategy.judge_prompt()` to the system prompt. Use `strategy.explain()` for the rule-based judge. Skip the judge when `uses_ai_judge=False`. |
| `backend/agents/guardian.py`, `backend/core/risk.py` | Replace the `TEST` branch with `if strategy.demo_only`. Everything else stays shared. |
| `backend/core/backtest.py` | Take a `Strategy` instead of `StrategyParams`, call `prepare` every N bars and `detect` on every bar. |
| `backend/main.py` | `/api/state` and `/api/strategy` serve the registry: key, label, description, timeframe and `params` specs with bounds. Validate params against `ParamSpec.min/max` in one generic function. |
| `frontend/src/views/SettingsView.tsx` | Render the strategy picker and the parameter sliders **from the API data** rather than hard-coded fields, so a new strategy shows up in the UI with no frontend change. |
| `frontend/src/views/BacktestView.tsx` | Add a strategy dropdown. |

### 1.4 Done when

- [ ] All existing tests pass (`python -m pytest`), and the Liquidity Sweep backtest gives **identical** results before and after (same seed, same trades, same P&L).
- [ ] The test scalper still works and is still refused on a real account.
- [ ] Copying `_template.py` to `my_strategy.py` makes the strategy appear in Settings and in the Backtest dropdown, **with no other file edited**.

**Prompt for the AI to do this upgrade:**

> Read `docs/ADDING_STRATEGIES.md`, Part 1. Implement the strategy plugin system exactly as described. Do it in small steps and run `python -m pytest` after each one. Before you start, record the Liquidity Sweep backtest result (XAUUSD, 30 days, seed 42) and confirm it is identical at the end. Do not change any trading rule or any AEGIS risk check.

---

## Part 2: Adding a strategy by explaining it to the AI

### Step 1: Fill in the Strategy Brief

Copy this, fill it in, and save it as `docs/strategies/<your_strategy>.md`. Plain English is fine. **Use numbers wherever you can:** "a big candle" can't be coded, but "a candle body at least 1.5× the average of the last 20 bodies" can.

```markdown
# Strategy Brief: <Name>

## 1. Idea (one or two sentences)
What market behaviour are you trading, and why should it work?

## 2. Market and timeframe
- Instruments (required): which pairs or tokens? e.g. XAUUSD, BTCUSD, EURUSD, GBPJPY, ETHUSD, SOLUSD…
  (or "any forex pair" / "any crypto token" for a generic, ATR- or percent-based strategy)
- Signal timeframe: M1 / M5 / M15 / H1
- Higher-timeframe filter (optional): e.g. "only longs when price is above the 1-hour 200 EMA"
- Trading hours (optional): e.g. "London and New York sessions only"

## 3. Indicators and levels
List each with its exact settings, e.g. "EMA 50 on close", "RSI 14", "previous day high/low", "ATR 14".

## 4. LONG entry rules (all must be true on the signal candle's CLOSE)
1. ...
2. ...

## 5. SHORT entry rules
1. ...  (or: "mirror of the long rules" / "long only")

## 6. Stop-loss
e.g. "below the signal candle's low minus 0.5 × ATR(14)".

## 7. Take-profits
- TP1: e.g. "2 × risk" (the app closes 50% here and moves the stop to break-even)
- TP2: e.g. "3 × risk, or the next swing high if it is further"

## 8. Do NOT trade when
e.g. "spread above X", "within 3 candles of a previous signal", "ATR below Y".

## 9. Settings the user can tune (with sensible min / max)
e.g. "EMA length 20–100, default 50"; "RSI threshold 20–40, default 30".

## 10. AI judge hints (optional)
What makes a signal strong vs. weak, so the AI judge can score it.

## 11. Example (strongly recommended)
A date/time and instrument where the setup happened, with the expected entry, SL and TP,
or a screenshot. The AI turns it into a unit test.
```

### Step 2: Give the AI this prompt

**In Claude Code, you can skip the brief and the prompt.** The repo ships a project skill (`.claude/skills/add-strategy/`). Just say *"add the EMA pullback strategy: buy when..."* in your own words. The skill writes the brief, asks about unclear rules, codes it, tests it and backtests it.

With other assistants, attach this guide and your brief, and paste:

> Add a new strategy from `docs/strategies/<your_strategy>.md`.
> Follow `docs/ADDING_STRATEGIES.md`, Part 2, and its AI checklist exactly.
> If any rule in my brief is ambiguous, ask me before you write code: list each ambiguity with your proposed interpretation.
> When you're done, show me: the files you added, the test results, and the 30-day backtest for each instrument compared with the Liquidity Sweep.

### Step 3: Answer the AI's questions

A good AI will come back with points like *"you said 'strong trend'. Shall I define it as the 50 EMA above the 200 EMA and rising over 10 bars?"*. These answers matter more than anything else: every vague word you leave in becomes a guess in the code.

### Step 4: Check the result (do not skip)

1. **Tests:** `python -m pytest` must be fully green.
2. **Backtest:** in the app, go to **Backtest**, choose your strategy, then XAUUSD and 30 days. Look at the number of trades (zero or thousands means a rule is wrong), the win rate, the profit factor and the drawdown.
3. **Read the trades:** open a few on the **Chart** and check that the entry, SL and TP match what you described. The **"Why this trade?"** card shows every rule and check.
4. **Demo Mode:** set `DEMO_MODE=true`, run `python run.py`, select the strategy in **Settings**, and watch it for a while.
5. **MT5 demo account:** run it on a demo account for at least a few weeks. Only then consider real money, and only with `MT5_MODE=live` and the explicit unlock.

### Step 5: Iterate in plain English

To change a strategy, just say so: *"Only take longs when RSI is below 35, not 30"*, *"add a London-session-only filter"*, *"make the stop 1× ATR instead of the candle low"*. Ask the AI to update the brief, the code and the tests together, and to re-run the backtest.

---

## AI checklist (the AI must follow this)

When adding a strategy from a brief:

1. **Ask before you code.** List every ambiguous rule with a concrete proposed interpretation and wait for the user's answer.
2. **One file per strategy:** `backend/strategies/<key>.py`, copied from `_template.py`. Do not edit other strategies, AEGIS (`core/risk.py`), the executioner or the MT5 bridge. If the plugin system from Part 1 does not exist yet, do Part 1 first (the `add-strategy` skill does this automatically), with the identical-backtest check.
3. **No look-ahead.** `detect(df, i, ...)` may only read rows `0..i`. Indicators must be computed so that bar `i`'s value depends only on bars up to `i`.
4. **Exact numbers.** Every `Setup` has a numeric `entry_price`, `stop_loss`, `take_profit_1` and `take_profit_2`, rounded to `SPECS[instrument].digits`. For a LONG, SL < entry < TP1 ≤ TP2 (mirrored for SHORT). Return no setup rather than a broken one.
5. **Instruments and units.** Always ask "which pairs or tokens should this strategy trade?" and set `instruments` to those canonical symbols (see `backend/core/instruments.py` for the built-in list). Use `asset_classes` only for a strategy that is truly generic, and then express every distance in ATR or percent. The registry refuses a strategy with neither. XAUUSD distances are in pips (`SPECS["XAUUSD"].pip_size` = 0.10), forex pairs in pips (`get_spec(i).pip_size`) or ATR, crypto in percent or ATR. Never hard-code a price distance that only makes sense for one instrument.
6. **Unique `signal_id`:** `f"{key}-{instrument}-{signal_bar_time}"`, so AEGIS's duplicate check works.
7. **Tunable settings** go in `params` as `ParamSpec` entries with safe min and max. No magic numbers buried in the logic.
8. **`explain()` and `judge_prompt()`** describe the strategy's own logic in plain English.
9. **Tests** in `tests/strategies/test_<key>.py`, built with `tests/conftest.py:make_candles` the way `tests/test_strategy.py` does:
   - a hand-built candle sequence that **must** trigger a LONG (and a SHORT if supported), with exact entry, SL and TP asserted;
   - a near-miss sequence that must **not** trigger, for each important rule;
   - a no-look-ahead test: adding future bars must not change the signal on bar `i`;
   - the example from the brief's section 11, if one was given.
10. **Run** `python -m pytest` and the backtest for each of the strategy's instruments (30 days, seed 42). Report the trade count, win rate, profit factor and max drawdown, compared with the Liquidity Sweep.
11. **Keep the brief in sync:** record every interpretation the user confirmed in `docs/strategies/<key>.md`.
12. **Never** weaken AEGIS, lower risk limits, enable live trading or change `.env` as part of adding a strategy.

---

## Writing rules an AI can code

| Vague (the AI will guess) | Precise (the AI can code it) |
|---|---|
| "Strong trend" | "EMA 50 above EMA 200, and EMA 50 higher than 10 bars ago" |
| "Big candle" | "Body ≥ 1.5 × average body of the last 20 candles" |
| "Price near support" | "Low within 0.3 × ATR(14) of the previous day's low" |
| "Oversold" | "RSI(14) closed below 30 on the previous candle" |
| "Stop below the structure" | "SL = lowest low of the last 5 candles − 0.5 × ATR(14)" |
| "Good risk-reward" | "TP1 = 2R; skip if the next swing high is closer than 1.5R" |
| "Avoid choppy markets" | "Skip if ATR(14) < 70% of its 100-bar average" |

Other tips:

- **Decide on the candle close.** Live orders go out after a bar closes, so "price touches X" during a bar becomes "the candle's high/low reached X; enter at the close".
- **One idea per strategy.** If you have two setups, add them as two strategies and compare them in the backtester.
- **Fewer settings is better.** Every extra knob makes it easier to over-fit the backtest.
- **A good backtest is not proof.** Demo Mode data is synthetic. Treat it as a check that the code does what you said, not as a forecast.

---

## Example brief (short)

```markdown
# Strategy Brief: EMA Pullback

## 1. Idea
In a trend, buy the first pullback to the 20 EMA that is rejected.

## 2. Market and timeframe
Both instruments, M15 signals. Longs only when the H1 close is above the H1 EMA 200; shorts only below.

## 3. Indicators
EMA 20 and EMA 50 on M15 close; EMA 200 on H1 close; ATR 14 on M15.

## 4. LONG rules (on candle close)
1. EMA 20 > EMA 50.
2. The candle's low touched or crossed EMA 20 (low ≤ EMA 20).
3. The candle closed above EMA 20 and is bullish (close > open).
4. No other long signal in the last 6 candles.

## 5. SHORT rules
Mirror of the long rules.

## 6. Stop-loss
Candle low − 0.3 × ATR(14) (high + 0.3 × ATR for shorts).

## 7. Take-profits
TP1 = 2R, TP2 = 3R.

## 8. Do NOT trade when
ATR(14) is below 60% of its 100-bar average.

## 9. Settings
EMA fast 10–50 (20), EMA slow 30–100 (50), SL ATR buffer 0.1–1.0 (0.3).

## 10. AI judge hints
Stronger when the pullback is shallow and the rejection candle closes in its top third.
```

---

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| The strategy doesn't appear in Settings | The file isn't in `backend/strategies/`, or `key` duplicates another strategy. Restart the backend. |
| Zero trades in the backtest | One rule is too strict, or `history_bars` is larger than the data. Ask the AI to report how often each rule passes. |
| Thousands of trades | A rule is inverted or missing, or there is no cooldown between signals. |
| Every trade is vetoed | Open **Journal → Guardian trace**. Usually R:R below `min_rr`, a stop too wide for the minimum lot, or a session filter. |
| Backtest is great, demo is poor | Over-fitting or look-ahead. Ask the AI to re-check the no-look-ahead test and to backtest a different seed and period. |


---

[📡 free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)

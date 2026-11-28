---
name: add-strategy
description: Add a new trading strategy to QuantPilot Pro (or change an existing one) from a plain-English description. Turns the description into a Strategy Brief, asks about ambiguous rules, implements it as a plugin in backend/strategies/, writes tests, runs them and backtests it against the Liquidity Sweep. On first use, it does the one-time plugin-system upgrade. Use when the user says "add the X strategy", "implement this strategy", "code this setup", "new strategy", "add an EMA crossover / breakout / RSI / ICT / SMC strategy", "change my strategy rules", or pastes trading rules, a screenshot or a video transcript describing a setup.
---

# Add a strategy

The user describes a strategy, and you ship it as working, tested code. The full reference is
`docs/ADDING_STRATEGIES.md`. Read it before starting: Part 1 is the plugin system, Part 2 the brief
template, and the "AI checklist" is binding.

Work through the steps in order. Keep the user posted with one short line per step.

## Step 0: Make sure the plugin system exists

Check for `backend/strategies/__init__.py` with a `REGISTRY`.

- **It exists:** go to Step 1.
- **It is missing:** tell the user, in one line, that this is a one-time upgrade so every future strategy
  is a single file. Then implement `docs/ADDING_STRATEGIES.md` Part 1 exactly:
  1. Record the baseline first:
     `.venv/Scripts/python.exe .claude/skills/add-strategy/scripts/backtest.py --days 30 --seed 42`
     and run `.venv/Scripts/python.exe -m pytest -q`.
  2. Refactor in small steps, running pytest after each one.
  3. At the end, the same backtest command must print **identical** numbers for `liquidity_sweep`.
     The test scalper must still be refused on REAL accounts, and the frontend must build
     (`npm run build` in `frontend/`).
  4. Do not change any trading rule or AEGIS check. If you can't get identical numbers, stop and report
     the difference rather than adjusting the rules.

## Step 1: Turn the description into a Strategy Brief

The user may give anything: a sentence, a list of rules, a screenshot, a pasted video transcript, or a
name only ("add an ORB strategy").

- Write `docs/strategies/<key>.md` using the brief template in `docs/ADDING_STRATEGIES.md`, Part 2,
  Step 1. `<key>` is snake_case and unique (check `REGISTRY`).
- Fill in everything the user said. For the gaps, propose concrete, numeric defaults: the timeframe,
  indicator lengths, SL and TP in R or ATR, filters, and the tunable settings with min and max.
- When only a well-known name was given, use its standard textbook definition and say so in the brief.

## Step 2: Ask before coding

**Always ask which pairs or tokens the strategy should trade** (unless the user already named them). Offer
the built-in list from `backend/core/instruments.py` (forex majors and crosses, XAUUSD/XAGUSD, BTC, ETH,
SOL, XRP and other crypto against USD), or "any forex pair" / "any crypto token" for a generic strategy.

Show the user a **short** list: each ambiguous or assumed rule with your proposed interpretation. For
example, "'strong candle' = body ≥ 1.5× the 20-bar average body. OK?". Use AskUserQuestion for the 1 to 4
choices that matter most (instruments, timeframe, SL rule, TP rule, long/short) and list the rest as assumptions in
plain text.

Skip the questions only when the user's description is already fully numeric, or they said "use your
judgement" or "don't ask". Record every confirmed answer in the brief.

## Step 3: Implement

Follow the "AI checklist" in `docs/ADDING_STRATEGIES.md`. The essentials:

- Copy `backend/strategies/_template.py` to `backend/strategies/<key>.py`. **Touch no other strategy,
  and never touch `backend/core/risk.py`, the executioner, the MT5 bridge or `.env`.**
- `detect(df, i, ...)` reads rows `0..i` only (no look-ahead). Indicators are causal, such as
  `ewm(adjust=False)` and rolling windows ending at `i`.
- Every `Setup` has exact numeric entry, SL, TP1 and TP2, rounded to `SPECS[instrument].digits`, with
  valid geometry (for a LONG: SL < entry < TP1 ≤ TP2). Return nothing rather than a broken setup.
- Set `instruments` to the canonical symbols the user confirmed (required; the registry refuses a strategy
  without `instruments` or `asset_classes`). XAUUSD and forex distances use pips (`get_spec(i).pip_size`) or
  ATR, crypto uses percent or ATR. A generic `asset_classes` strategy uses ATR or percent only. Use no price
  distance that only fits one instrument.
- `signal_id = f"{key}-{instrument}-{signal_bar_time}"`.
- Put tunable numbers in `params` as `ParamSpec` with safe bounds, and write `explain()` and
  `judge_prompt()` in plain English.
- If the strategy needs a timeframe or data the pipeline doesn't provide (e.g. H1 bars, a new
  instrument, an external feed), say so and propose the smallest shared change. Don't hack around it
  inside the strategy file.

## Step 4: Test

Create `tests/strategies/test_<key>.py`, built with `tests/conftest.py:make_candles` in the style of
`tests/test_strategy.py`:

- a hand-built sequence that **must** fire a LONG (and a SHORT if supported), with exact entry, SL and
  TPs asserted;
- one near-miss per important rule that must **not** fire;
- a no-look-ahead test: appending future bars doesn't change the result at bar `i`;
- the brief's example, if one was given;
- the strategy is registered and its params validate against their bounds.

Run `.venv/Scripts/python.exe -m pytest -q`. Everything must pass, old tests included.

## Step 5: Backtest and sanity-check

```
.venv/Scripts/python.exe .claude/skills/add-strategy/scripts/backtest.py --strategy <key> --days 30 --seed 42
.venv/Scripts/python.exe .claude/skills/add-strategy/scripts/backtest.py --strategy <key> --days 30 --seed 7
.venv/Scripts/python.exe .claude/skills/add-strategy/scripts/backtest.py --strategy liquidity_sweep --days 30 --seed 42
```

Red flags to investigate before reporting:

- **0 trades:** a rule is too strict or wrong. Count how often each rule passes and report that.
- **Hundreds of trades a day:** a rule is inverted, or there is no cooldown.
- **Every setup vetoed:** usually R:R below `min_rr` or the stop is too wide. Fix the geometry; don't
  touch AEGIS.
- **Results far better than the Liquidity Sweep:** suspect look-ahead. Re-check it.

## Step 6: Report

Tell the user, briefly:

- what was added (the brief, the strategy file, the tests) and every assumption you made;
- the test result, and the backtest table (trades, win %, profit factor, max DD %, return %) for each
  instrument and seed, next to the Liquidity Sweep;
- that the data is synthetic (Demo Mode), so the backtest checks the code does what they described. It
  is not a forecast;
- how to try it: `python run.py`, then **Settings**, pick the strategy, then **Backtest** or **Launch
  Desk**. Recommend Demo Mode, then an MT5 **demo** account, before anything real.

Don't commit or push unless the user asks. The GitHub repo is public.

## Changing an existing strategy

The same flow applies to "make the RSI threshold 35", "add a London-only filter" and similar requests.
Update the brief, the code and the tests together, re-run pytest and the backtest, and show the
before/after numbers.


---

[📡 free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)

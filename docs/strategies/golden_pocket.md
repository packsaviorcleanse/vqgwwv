# Strategy Brief: Golden Pocket Pullback

Code: `backend/strategies/golden_pocket.py` · Tests: `tests/strategies/test_golden_pocket.py` · Key: `golden_pocket`

## 1. Idea
Gold trends hard. In an H4 trend, wait for a pullback into the 0.618–0.705 Fibonacci retracement (the "golden pocket") of a
swing that broke structure, and enter on a lower-timeframe rejection. The edge comes from the payoff ratio (1:2 or better),
not the win rate (expect roughly 40–50% on a real trending market).

## 2. Market and timeframe
- Instruments: **XAUUSD only** (the round-number grid and the news filter are gold/USD specific; BTCUSD can be added to
  `instruments` later, and every distance is already in ATR).
- Signal timeframe: **M15** *(confirmed)*. On MT5 the desk reads M15 bars; in Demo mode it builds closed M15 bars from 5M.
- Higher-timeframe filter: **H4**, read from the last *closed* H4 bar only.
- Trading hours: London and New York sessions (07:00–21:00 UTC, the app's `session_for`). Asian-session signals are skipped.

## 3. Indicators and levels
- EMA 50 and EMA 200 of H4 closes (`ewm(adjust=False)`); the filter needs 200 closed H4 bars of history.
- ATR(14) on M15, Wilder smoothing (`ewm(alpha=1/14)`).
- Swing points: 5-bar fractal (2 bars each side), confirmed 2 bars after the swing bar.
- EMA 50 on M15 (confluence only).
- High-impact USD calendar: `backend/strategies/data/usd_news.json` (NFP, CPI, FOMC statements, Nov 2026 – Dec 2027).

## 4. LONG entry rules (all true on the signal candle's close)
1. **Trend:** last closed H4 bar: close > EMA50 > EMA200.
2. **Swing:** the latest confirmed swing high that is higher than the swing high before it (break of structure), and no
   bar since has traded above it. Swing low = the lowest low from the previous swing high to the new one.
   Swing size ≥ 1.5 × ATR(14).
3. **Freshness:** at most 48 M15 bars (12 h) since the swing high.
4. **Zone:** a low since the swing high reached the 0.618 level, within the last 3 bars (including the signal bar).
5. **Not broken:** no candle since the swing high has *closed* at or below the 0.786 level.
6. **Confirmation** *(confirmed: any of the three)*:
   - bullish engulfing (previous bar bearish; body engulfs it), or
   - rejection wick: lower wick ≥ 2 × body and close in the upper half of the bar, or
   - break of the minor lower-high: a bullish close above the highs of the previous 3 bars (bars after the swing high only).
7. **First only:** the first bar that satisfies all rules for a given swing trades; later confirmations on the same swing don't.
8. Not within ±30 min of a high-impact USD event (signal bar's close time).
9. Reward:risk to TP1 ≥ 1:2, otherwise skip.

## 5. SHORT entry rules
Exact mirror of the long rules. The code runs the long logic on price-mirrored bars, so both sides share one code path.

## 6. Stop-loss *(confirmed: whichever is further)*
The further from entry of the 0.786 level and the pullback low (lowest low since the swing high), minus 0.5 × ATR(14).

## 7. Take-profits
- TP1: the swing high (the 0 level). The app closes 50% here and moves the stop to break-even.
- TP2: the 1.272 extension (swing high + 0.272 × swing range). Set the TP2 extension to 1.618 for a runner instead.
  The app has two targets, so "1.272 and an optional 1.618 runner" is a choice of one.

## 8. Do NOT trade when
- the H4 trend filter is neutral or opposite;
- the swing is under 1.5 × ATR;
- any candle closed beyond 0.786;
- outside London/New York;
- within ±30 min of NFP, CPI or an FOMC statement *(confirmed: built-in calendar file)*;
- reward:risk to TP1 is below 1:2.

## 9. Settings the user can tune
| Setting | Default | Range |
|---|---|---|
| H4 fast / slow EMA | 50 / 200 | 20–100 / 100–300 |
| Swing pivot bars each side | 2 | 1–5 |
| Min swing size (× ATR) | 1.5 | 0.5–5 |
| Max pullback length (bars) | 48 | 8–160 |
| Zone touch window (bars) | 3 | 1–8 |
| Rejection wick × body | 2.0 | 1–5 |
| Minor lower-high lookback (bars) | 3 | 2–10 |
| SL buffer (× ATR) | 0.5 | 0–2 |
| TP2 extension | 1.272 | 1.1–2.0 |
| Min reward:risk to TP1 | 2.0 | 1–5 (never below AEGIS's minimum) |
| News blackout (± min) | 30 | 0–120 |
| ATR length | 14 | 5–50 |

**Risk** is set globally in AEGIS (Settings → AEGIS guardrails), not per strategy. To match this brief, set *Risk per trade*
to 0.5–1% and *Daily drawdown kill* to 2–3% (the app's defaults are 1% and 4%).

## 10. AI judge hints
Stronger: a clean impulsive swing well above 1.5 × ATR, a shallow orderly pullback, a decisive confirmation candle, and
confluence inside the pocket (a prior swing level, the M15 EMA50, or a $x00/$x50 round number). Weaker: a choppy
overlapping pullback, a wick that probed 0.786, a flattening H4 trend, or entry late in the New York session.
The rule-based judge scores 7/10 plus 1 per confluence (max 10).

## 11. Example
None given. The unit tests use a hand-built sequence: up-trend, swing 2819 → 2835 (BOS), pullback low 2824.30,
bullish engulfing closing at 2825.70 → LONG, SL 2821.50, TP1 2835.00, TP2 2839.35, R:R 1:2.22.

## Notes
- **Signal id** is `GP-XAUUSD-<bar time>` rather than the guide's `golden_pocket-XAUUSD-<time>`: MT5 order comments are cut
  to 26 characters and the bridge matches positions on the first 20 characters of the id, so a long key would lose the
  timestamp.
- **Arithmetic of the 1:2 rule:** with TP1 at the swing high and the stop beyond 0.786 + 0.5 ATR, an entry near the
  0.6 retrace only reaches 1:2 on swings of roughly 5 × ATR or more. Most confirmations (about 4 of 5 on Demo data) are
  skipped for R:R. This is the rule as written. AEGIS also measures R:R to TP1, so lowering it would need a lower
  AEGIS minimum too.
- **News calendar:** sources are the BLS release schedules and the Fed's revised 2027 FOMC calendar (12 Nov 2026).
  Extend the file before 2028, and re-check it if dates move.


---

[📡 free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)

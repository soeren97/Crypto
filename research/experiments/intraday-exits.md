# Experiment: faster candles (4h) for exits only

**Date:** 3 December 2026
**Status:** run. **Verdict: do not adopt.** 4 variants run, as declared (variant table committed in
215604c before any run; code in 267e601).

## Question

Entries and the daily rebalance stay on daily closes. Does checking *exits* on every 4-hour close between
daily decisions (per-coin trailing stop, and/or circuit breaker on 4h-close equity) improve the honest
walk-forward result or the tail, without turning the bot into a whipsaw machine?

## Mechanics (fixed before running)

- Day t: orders decided at the close of t-1 fill at the daily open (00:00 UTC), as now. Then, for the 4h
  bars of day t that close at 04:00, 08:00, 12:00, 16:00 and 20:00 UTC, the exit rules are checked on that
  bar's close. An exit triggered at a 4h close fills at the **next 4h bar's open** (same day) with the usual
  fee + slippage + square-root impact (`rebalance()`). If that bar is missing, the next available 4h open of
  the same day is used; if none, the daily decision handles it. The 24:00 close is the daily close, which the
  existing daily `decide()` already checks, so nothing changes there.
- Impact for intraday fills uses volatility and turnover known at the close of t-1 (no look-ahead).
- After an intraday exit, every queued daily order is patched so it cannot buy the coin back (stop: that coin
  to zero; breaker: everything to zero). Matters for the 1-day-late-fill stress row.
- Intraday fills are **not** delayed in the 1-day-late stress row (it delays the daily orders only), so that
  row does not stress the intraday exits.
- Cooldowns: an intraday stop sets the coin's block to `stop_cooldown_days + 1`, an intraday breaker trip sets
  the pause to `breaker_cooldown_days + 1`, because the same day's daily decision already counts one day off.
  The block/pause then ends on the same daily decision as if the exit had happened at that day's close.
- Breaker on 4h equity: equity = cash + units x 4h close (coins without a 4h bar valued at the last known
  price). Peaks (`hwm`, `breaker_peak`) are only **read** intraday, never raised, exactly as the live trader
  already does on every 30-minute poll. So the breaker variant backtests what the trader already does live
  (at 4h instead of 30-min granularity). The hard halt is inert in the harness (`enforce_halt=False` there);
  only the breaker can act.
- Trailing-stop peak: entry day has no peak until the first daily decision, so there is no intraday stop on
  the day a coin is bought (with daily peaks; *correction after running:* with `intraday_peak = "4h"` (V2)
  the peak starts at the first 4h close of the entry day, so V2 can stop out on its entry day).
- Coins with no 4h bar at a date fall back to daily behaviour; the share of held exposure this covers is
  reported.
- Setting: `risk.intraday_stop`, `risk.intraday_breaker`, `risk.intraday_peak` in `cryptobot/config.py`,
  defaults OFF (`False`, `False`, `"daily"`). With them off the harness baseline must be byte-identical.
- The fit (trail_stop grid 0 / 0.2 / 0.3, top_k 5 / 8 / 12) is re-run for every variant, so walk-forward
  selection sees the feature.

## Variants declared (at most 4; each counts as a research trial)

| # | Name | intraday_stop | intraday_peak | intraday_breaker |
|---|---|---|---|---|
| V1 | Stop on 4h closes, peaks daily | on | daily | off |
| V2 | Stop on 4h closes, peaks also on 4h closes | on | 4h | off |
| V3 | Breaker on 4h-close equity | off | – | on |
| V4 | V1 + V3 (fixed now, not chosen after results) | on | daily | on |

Not counted as variants: baseline re-runs, the OFF byte-identity check, the no-op check, crash diagnostics.
Any re-run after a bug fix will be reported here.

## Measures (fixed before running)

- Walk-forward and full-history CAGR, Sharpe, max drawdown, year table; 2x costs and 1-day-late rows.
- Worst day = worst daily return of the equity curve. Worst week = worst rolling 7-day return
  (equity[t] / equity[t-7] - 1), same definition for baseline and variants.
- Intraday exits: count by type; **whipsaw** = an intraday stop exit where the same coin is bought again
  within **30 days** (N = 30, longer than both the 10-day stop block and the 14-day breaker pause) at a price
  above the exit fill price. For breaker exits, counted per coin sold.
- Orders, turnover per year, breaker trips.
- Injected crashes (4h-aware): the audit's three highest-exposure days; every coin -8%/day for 6 days spread
  evenly over the 4h bars; same slide in the largest holding only; a -35% day spread evenly over its six bars.
- Adoption bar: walk-forward Sharpe better by >= ~0.05, OR clearly better tail (worst week / max DD) at no
  material Sharpe cost; must survive 2x costs, not be carried by one year, and not be a whipsaw machine.

## Results

Run on 3 Dec 2026 data. Raw numbers: [intraday-exits.json](intraday-exits.json). **Variants run: 4**
(V1-V4, exactly as declared, each run once; no bug-fix re-runs). The baseline was re-run with the 4h data
attached and the feature off: identical to the harness baseline on every field.

### Data

- 4h candles for 80 of the 186 panel coins (79 files; LUNA-style splits share a file). On every complete
  coin-day the last 4h close equals the daily close and the first 4h open equals the daily open (mismatch
  rate 0.0%).
- **Share of held exposure that fell back to daily behaviour: 0.0%.** Every coin the strategy ever held
  has 4h data on the days it was held.

### Walk-forward 2020-03-04 to 2026-12-02 (the honest number)

| Variant | CAGR | Sharpe | Max DD | Worst day | Worst week |
|---|---|---|---|---|---|
| Baseline | 18.2% | 1.39 | 12.4% | −3.8% | −5.7% |
| V1 stop 4h, daily peaks | 17.9% | 1.38 | 11.9% | −3.7% | −5.2% |
| V2 stop 4h, 4h peaks | 17.2% | 1.34 | 12.4% | −3.7% | −5.6% |
| V3 breaker on 4h equity | 17.2% | 1.34 | 12.0% | −3.7% | −5.7% |
| V4 V1 + V3 | 16.5% | 1.29 | 12.0% | −3.7% | −5.2% |

| Variant | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|
| Baseline | +23.0% | +55.8% | −2.2% | +16.2% | +25.7% | +5.7% | +6.5% |
| V1 | +21.5% | +54.4% | −2.2% | +19.5% | +26.2% | +3.4% | +6.3% |
| V2 | +22.1% | +53.6% | −2.2% | +19.9% | +20.6% | +3.3% | +6.3% |
| V3 | +23.0% | +55.8% | −2.2% | +11.8% | +26.4% | +3.7% | +6.3% |
| V4 | +21.5% | +54.4% | −2.2% | +10.0% | +26.2% | +3.4% | +6.3% |

Walk-forward Sharpe is lower for every variant (−0.01 to −0.10). V1 beats the baseline only in 2023
(+3.3 pp) and 2024 (+0.5 pp), and is worse in 2020, 2021, 2025 and 2026. V2 beats it only in 2023.
Part of the walk-forward gaps is *fold selection*, not the rule itself. From 2021 the variants' folds
mostly pick the 30% stop, the baseline's the 20% stop (per-fold picks are in the JSON, `wf_selected`).
V1 and V4 have identical folds, so their difference is a clean read of adding the 4h breaker on top of
the 4h stop: 2023 +19.5% vs +10.0%.

### Full history 2018-03-05 to 2026-12-02 (parameters refitted per variant)

| Variant | Fitted stop | CAGR | Sharpe | Max DD | Worst day | Worst week | Orders | Turnover/yr | Breaker trips |
|---|---|---|---|---|---|---|---|---|---|
| Baseline | 0.2 | 16.3% | 1.32 | 12.3% | −3.8% | −5.9% | 2136 | 7.55 | 1 |
| V1 | 0.3 | 17.1% | 1.37 | 11.9% | −3.8% | −5.8% | 2066 | 7.16 | 0 |
| V2 | 0.3 | 17.6% | 1.41 | 12.4% | −3.8% | −5.9% | 2097 | 7.27 | 1 |
| V3 | 0.3 | 16.5% | 1.34 | 12.0% | −3.8% | −6.1% | 2047 | 7.07 | 1 |
| V4 | 0.3 | 16.0% | 1.30 | 12.0% | −3.8% | −5.8% | 2059 | 7.09 | 1 |

Stress rows (full history):

| Variant | 2x costs CAGR / Sharpe / DD | 1-day-late fills CAGR / Sharpe / DD |
|---|---|---|
| Baseline | 14.4% / 1.19 / 12.9% | 18.2% / 1.39 / 13.2% |
| V1 | 14.7% / 1.21 / 13.5% | 18.0% / 1.39 / 15.1% |
| V2 | 17.1% / 1.38 / 13.4% | 19.2% / 1.47 / 14.8% |
| V3 | 15.1% / 1.24 / 13.5% | 18.1% / 1.40 / 15.6% |
| V4 | 15.0% / 1.24 / 13.5% | 17.8% / 1.38 / 15.5% |

Full-history calendar years (fitted parameters):

| Variant | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|---|---|
| Baseline | −0.9% | +14.5% | +34.9% | +51.8% | −2.1% | +16.7% | +25.7% | +5.7% | +6.5% |
| V1 | −0.9% | +15.6% | +38.9% | +53.9% | −2.2% | +19.5% | +26.2% | +3.4% | +6.3% |
| V2 | −0.9% | +16.8% | +41.4% | +62.4% | −2.2% | +19.9% | +20.6% | +3.3% | +6.4% |
| V3 | −0.9% | +15.5% | +39.2% | +56.5% | −2.2% | +11.8% | +26.4% | +3.7% | +6.3% |
| V4 | −0.9% | +15.6% | +38.9% | +53.9% | −2.2% | +10.0% | +26.2% | +3.4% | +6.3% |

(The 1-day-late row delays only the daily orders; intraday exits still fill at the next 4h open.) Under both
stresses every variant has a *worse* max drawdown than the baseline. V2's 2x-cost row being almost as good
as its 1x row is path dependence around the 12% breaker, not robustness.

**Why full history looks better than walk-forward.** With intraday exits the fit picks the looser 30% stop,
so variant-vs-baseline full-history rows compare different stops. Equal-parameter diagnostics (top_k 5,
fixed stop, full history; these are diagnostics, not variants, and were not refitted):

| Run | CAGR | Sharpe | Max DD | 2023 | Breaker trips (when) | Intraday exits |
|---|---|---|---|---|---|---|
| Baseline, stop 0.2 (= live params) | 16.3% | 1.32 | 12.3% | +16.7% | 1 (2020-05-10 close) | 0 |
| V3 rule, stop 0.2 | 15.2% | 1.25 | 12.5% | +7.6% | 2 (2020-05-10 04:00 bar; **2023-10-19** 04:00 bar) | 9 |
| V1 rule, stop 0.2 | 14.6% | 1.20 | 12.7% | +15.7% | 3 (2020-05-11, 2023-10-02, 2024-10-25 closes) | 114 |
| Baseline, stop 0.3 | 16.2% | 1.32 | 13.1% | +9.0% | 1 (2023-10-17 close) | 0 |
| V3 rule, stop 0.3 | 16.5% | 1.34 | 12.0% | +11.8% | 1 (2023-10-15 12:00 bar) | 1 |
| V1 rule, stop 0.3 | 17.1% | 1.37 | 11.9% | +19.5% | 0 | 41 |
| V4 rule, stop 0.3 | 16.0% | 1.30 | 12.1% | +10.0% | 1 (2023-10-19 04:00 bar) | 45 |

- At the baseline's own 20% stop the 4h stop is clearly harmful: 114 exits, and three breaker trips
  instead of one.
- At 30%, V1's gain over the same stop without 4h checks (+0.9 pp, +0.06 Sharpe) comes from avoiding the
  one breaker trip the daily path hits (Oct 2023). That is a threshold effect the README already
  describes ("the result sits close to the breaker threshold"). It rests on one event, and walk-forward
  does not confirm it.
- The 4h breaker (V3) at 30%: it trips in the **same** Oct 2023 episode as the daily breaker, two days
  earlier (Oct 15 vs Oct 17), and comes out ahead (+11.8% vs +9.0% in 2023). At the live 20% stop it trips
  in the May 2020 episode a few hours before the daily breaker (about the same result) and **adds one
  trip, on 2023-10-19**, that the daily rule never makes. That trip costs about 9 pp in 2023 and
  1.1 pp CAGR / 0.07 Sharpe over full history.

### Intraday exits and whipsaws (full history, fitted parameters)

| Variant | Intraday exit orders | Of those since 2020-03 | Re-bought within 30 days | ...at a higher price (whipsaw) | Median re-buy vs exit fill | Median exit fill vs that day's close |
|---|---|---|---|---|---|---|
| V1 | 41 (stop) | 34 | 22 | **18 (44%)** | +12.0% | −1.1% |
| V2 | 50 (stop) | 43 | 25 | **20 (40%)** | +13.0% | −1.2% |
| V3 | 1 (breaker) | 1 | 1 | 1 | +53.5% | −1.5% |
| V4 | 45 (41 stop, 4 breaker) | 38 | 25 | **21 (47%)** | +17.0% | −1.3% |

Intraday stop exits sell **about 1% below the same day's daily close** (median), so they tend to sell
near the intraday low. Nearly half are bought back within a month at a price that is higher by a median of
12-17%. The count is modest (about 5 a year), so this is no whipsaw machine by volume. Total orders and
turnover fall slightly, but only because the refit picks the looser 30% stop. Each exit is still an extra
taxable sale under Danish rules.

V3's only historical action at its fitted parameters was on **2023-10-15** (12:00-16:00 UTC bar). 4h
equity touched the 12% breaker and everything was sold (LINK at 7.31). The pause then missed the start of
the late-2023 rally, and LINK was re-bought about 53% higher. Walk-forward 2023 shows 11.8% vs the
baseline's 16.2%. That gap is mostly fold selection: the baseline's folds used the 20% stop, which does
not trip in Oct 2023. At the same 30% stop the daily breaker trips in that episode too, two days later
and worse (see the equal-parameter table).

### Injected crashes (4h-aware, audit's three highest-exposure days: 2025-07-27, 2024-03-04, 2020-10-27; 73%, 57%, 56% invested; stop 0.2, all protections on, hard halt enforced)

Average (worst) loss over the next 60 days:

| Scenario | Baseline | V1 | V2 | V3 | V4 |
|---|---|---|---|---|---|
| Every coin −8%/day for 6 days, spread evenly over the 4h bars | 9.7% (11.0%) | 9.0% (10.9%) | 9.4% (10.9%) | 9.7% (11.0%) | 9.5% (10.9%) |
| Same slide, largest holding only | 5.3% (6.2%) | 5.2% (6.1%) | 5.2% (6.1%) | 5.3% (6.2%) | 5.2% (6.1%) |
| Every coin −35% within one day, spread evenly over its 6 bars | 22.5% (24.4%) | 13.9% (15.3%) | 13.4% (14.2%) | 13.2% (13.7%) | **12.8% (13.0%)** |
| Every coin −35% in the first 4h bar (control) | 22.5% (24.4%) | 21.4% (23.8%) | 21.5% (23.8%) | 21.3% (23.8%) | 21.5% (23.8%) |

The table above runs every variant at the 20% stop. V1, V2 and V4 fit 30%, so here are the same shocks
at **30%** (same days, all protections on):

| Scenario (stop 0.3) | Baseline | V1 | V2 | V3 | V4 |
|---|---|---|---|---|---|
| Every coin −8%/day for 6 days | 10.3% (11.5%) | 9.9% (11.4%) | 10.0% (11.7%) | 10.0% (11.5%) | 9.8% (11.4%) |
| Largest holding only | 5.3% (6.2%) | 5.3% (6.2%) | 5.3% (6.2%) | 5.3% (6.2%) | 5.3% (6.2%) |
| Every coin −35% within one day, spread over 6 bars | 22.4% (24.4%) | 20.2% (20.7%) | 20.1% (21.2%) | **13.0% (13.7%)** | **13.2% (13.7%)** |

The one case where faster exits clearly help is a crash that **unfolds over a day**. At the stop each
variant actually fits, the help comes from the **breaker on 4h equity** (V3/V4: about 22% down to 13%). A
30% stop barely acts within a 35% day (about 20%). In the six-day slide the trend filters already act, as
the audit found. Against a true gap (the whole drop in one bar) nothing helps.

## Verdict

**Do not adopt** any of V1-V4 as a backtest/strategy change.

- Walk-forward Sharpe: no variant is better. All are 0.01 to 0.10 lower and all have lower CAGR.
- Tail: V1 is the only candidate (walk-forward max DD 11.9% vs 12.4%, worst week −5.2% vs −5.7%, Sharpe
  −0.01). The gain is half a point and rests on one or two episodes. It reverses under both stress rows
  (max DD 13.5% vs 12.9% at 2x costs, 15.1% vs 13.2% with late fills), and V1 loses money against the
  baseline in four of seven walk-forward years. That is not "clearly better tail at no material cost".
- Exits: 40-47% of intraday stop exits are bought back within 30 days at a higher price, and the exits
  fill about 1% below where the daily close would have been.
- The full-history gain is carried by one avoided breaker trip, and only at the looser 30% stop the refit
  picks. At the current 20% stop the rule is clearly harmful.

What it is good for: the **4h breaker** (not the stop) insures against a crash that unfolds within one day
(loss about 13% instead of 22% in the injected test). History has no such day at high exposure, so the
backtest can neither reward nor punish it. That is a judgement call about tail risk, not something this
data can settle. The live trader already makes that call (next section).

## Note for live trading (important)

**The live trader already does V3, at a finer grain.** `trader.py` checks the breaker and hard halt on
live-price equity at every 30-minute poll between candles (peaks read only) and sells everything when one
is hit. The headline daily backtest does not model this; V3 models it at 4h granularity.

At the parameters live runs (top_k 5, stop 0.2), comparing like with like:

- Over history the intraday breaker trips in two episodes. In May 2020 it trips a few hours before the
  daily breaker does, with about the same result. On 2023-10-19 it trips where the daily rule never does,
  and that one trip costs about 9 pp in 2023.
- Net effect: full history 15.2% / Sharpe 1.25 vs 16.3% / 1.32. It also cuts the injected day-long −35%
  crash from about 22% to 13%.
- Polling every 30 minutes sees more intraday lows than 4h closes do, so live may trip somewhat more
  often than V3.

So the live bot is slightly more defensive than the headline backtest, and history charges about 1 pp a
year for it, mostly from one trip. That rests on one event, so it is *not* evidence for removing a live
safety check. It is something to state in the README's expectations. If tested and traded rules should
match exactly, the options are to model the intraday breaker in the headline backtest, or to limit the
live intraday check to the hard halt. That is a policy choice for the main session. This experiment does
not change `trader.py`.

What `trader.py` would need for the 4h stop, if ever wanted: in the between-candles branch, replace the
direct `check_limits` call with `engine.intraday_check(px, units > 0, equity, enforce_halt=True,
stop=risk["intraday_stop"], limits=True)` and sell the coins it returns (normal or emergency slippage). The
Engine records the stop block and clears the peak, and its state is saved as now. To match the backtest,
`px` should be the last *closed 4h candle* (fetched once per 4h boundary), not the live price at each poll.
Otherwise the live rule is finer than the tested one and likely whipsaws more.

## Trial count

4 declared variants (V1-V4), each run once through the full harness evaluation (refit + walk-forward +
stress rows). Also run, at fixed parameters and without refitting: the 7 equal-parameter diagnostic
backtests in the table above (two of them repeat the baseline and V1 at their fitted parameters) and the
crash tests at both stops. None of them changed the verdict or the code. Whether they count as trials is
for the main session to decide.

## Before merging

- Editing `strategy.py` and `backtest.py` and adding keys under `risk` changes `research.method_fingerprint`
  and the grid-cache fingerprint even with the feature off, though results are byte-identical. The next
  `analyze` logs a new fingerprint, and a frozen design would read as changed.
- The baseline full-history backtest trips the circuit breaker once (2020-05-10, at the fitted 20% stop),
  and at 2x costs three times. The README and the strategy review say history never tripped it.
- Turning on `intraday_stop` / `intraday_breaker` without `panel["intraday"]` silently does nothing.
  `load_panel` does not attach 4h data, so `analyze` or `fit` with the flags on would report baseline
  numbers. Only scripts that call `data.load_intraday()` use the feature.
- Experiment scripts are not in the repo (scratchpad `ix/run_eval.py`, `events2.py`); raw output is in
  `intraday-exits.json`.

## Implementation (kept, default off)

- `Engine.intraday_check()` in `cryptobot/strategy.py`, the sub-loop in `cryptobot/backtest.py`
  (`BacktestResult.intraday_exits` records each exit), and `data.load_intraday()` to align 4h files to the
  daily panel. Settings: `risk.intraday_stop`, `risk.intraday_breaker`, `risk.intraday_peak` (defaults
  `False`, `False`, `"daily"`).
- With the settings off, the harness baseline JSON, the full-history equity curve and the weights are
  identical to the code before the change.
- Tests: `tests/test_intraday.py` (9 tests). A 4h drop triggers the stop at the next bar's open, with
  slippage. Changing later bars or later days does not change earlier results (no look-ahead). A queued
  order does not buy back after an intraday exit with late fills (checked by disabling the patch: the test
  fails). Feature on but inert equals off exactly. The intraday breaker sells everything and pauses.

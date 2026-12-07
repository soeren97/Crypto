# Experiment: one rule for the loss limits, live and backtest

**Date:** 7 December 2026
**Status:** run. Everything above "Results" was committed in 39daabb before any run of A, B or C.
**Counted trials: 1** (rule C). B is a re-measurement, A the baseline.

## Question

The live trader (`cryptobot/trader.py`) checks the loss limits (12% circuit breaker from the recent peak, 25%
hard halt from the all-time high, 80% capital floor) on live prices at every 30-minute poll between daily
candles; the peaks move only on daily closes. The backtest checks them only on daily closes. So what is
tested is not exactly what is traded. Which single rule should both use?

## Rules compared

| Rule | Between daily closes | On daily closes | Status |
|---|---|---|---|
| A | nothing | breaker, halt, floor (as now) | current backtest; not a trial |
| B | breaker, halt and floor on 4h-close equity, exactly as `trader.py`'s between-candles branch | as now | re-measurement of the live rule (estimated once in intraday-exits.md as "V3"); not a new trial |
| C | **halt and floor only** on 4h-close equity; no intraday breaker | as now | **1 new counted trial** |

No threshold variants (e.g. an intraday breaker at 18%) are run: the A/B difference rests on one event and a
threshold would be fitted to it. If one looks essential it is proposed, not run.

## Mechanics (fixed before running)

- 4-hour candles from the main checkout's `data/intraday_4h`, aligned to the daily panel with
  `data.load_intraday` (brought from `experiment/intraday-exits`). **No bar opening at or after
  2026-12-04 00:00 UTC is read** (cut by timestamp, on top of the harness's day cut at `holdout_start`).
- Day t: daily orders fill at the open; then the limits are checked at the closes of the 4h bars ending
  04, 08, 12, 16 and 20 UTC. The 24:00 close is the daily close, handled by `decide()` as now.
- Equity at a check = cash + units x that bar's close (a coin without a bar keeps its latest known price,
  as the trader falls back to the last close).
- **B = `trader.py` exactly**, at 4h instead of 30-minute granularity:
  `check_limits(equity, enforce_halt=True)` with both peaks restored afterwards (read, never raised);
  on any status other than "ok" with something held, sell everything. A fresh breaker trip sets the
  pause to `breaker_cooldown_days` (no extra day: the same day's `decide()` counts one off, as live).
  The hard halt is **always enforced intraday** (the trader always passes `enforce_halt=True`), also inside
  the harness and the fit, where the daily check leaves it unenforced.
- **C**: the halt part of `check_limits` only (equity <= floor, or drawdown from the read-only all-time
  high >= 25%), enforced; on a hit, `halted` is set and everything is sold. The breaker is checked only on
  daily closes.
- Fill: the trader sells at the price it polled, so an intraday exit fills at **that 4h bar's close**
  (the next 4h open differs by ticks: median |open / previous close - 1| is 0.00001-0.0001 on BTC/LINK/SOL),
  with the usual fee, fixed slippage and square-root impact; impact uses volatility and turnover known at
  the previous daily close (the trader uses the last closed day's, the same numbers).
- After an intraday exit, queued daily orders cannot buy back (they are set to zero). In the 1-day-late
  stress row only the daily orders are delayed; intraday checks and exits are not.
- Breaker trips and halts are recorded with date and bar (intraday) or "close" (daily).
- Settings: `risk.intraday_limits` = `"off"` (A, default) / `"live"` (B) / `"halt"` (C). With `"off"` the
  backtest must reproduce the baseline to the cent.

## Checks before the comparison (not trials)

1. Baseline, rule A: full history at live parameters (top_k 5, trail_stop 0.2) = 37,574.29 final equity,
   2,136 orders; harness walk-forward 18.16% / Sharpe 1.394; after tax at 37% about 10.3% (USDT as crypto) /
   11.2% (USDT as money). If off, stop.
2. Bridge: the cherry-picked intraday-exits code as it was (V3 semantics: +1 pause day, next-4h-open fill,
   halt per caller) at live parameters must give the earlier 15.2% / Sharpe 1.25 with trips on 2020-05-10
   and 2023-10-19. Then B's semantic changes are applied and the change is reported.
3. Halt probe: is the 25% halt or the 80% floor ever touched intraday on 4h closes in history? Checked for
   all 9 grid combinations (top_k 5/8/12 x stop 0/0.2/0.3), at 1x and 2x costs and with 1-day-late fills,
   and at all six close hours. Also reported: the smallest headroom to each limit, on 4h closes and on 4h
   lows (lows as a bound on what a finer, 30-minute poll could see). If never touched, **C equals A on
   history and only the injected crashes can tell them apart**; that is said plainly.
4. Trader replay: the real `Trader` (paper broker, state in a temp folder) is driven as in
   `real_replay.py`, one daily cycle per day plus one between-candles cycle at each of the five 4h closes,
   with the price feed set to the 4h closes; gapless prices, minimum order 0, reference
   `run_backtest(enforce_halt=True)` with rule B. Windows: around May 2020 and Oct 2023 at live settings
   (the two historical intraday trips), and windows with lowered thresholds that force an intraday breaker
   trip and an intraday halt. Pass: equal every day (equity, cash, holdings, orders, breaker/halt state)
   to 1e-6 of equity.

## Measures, for A, B and C

- Walk-forward (refit per fold, harness) CAGR, Sharpe, max drawdown, year table, parameters chosen.
- Full history at fixed live parameters (5 / 0.2): final equity, CAGR, Sharpe, max drawdown, orders; 2x
  costs; 1-day-late fills; breaker trips and halts with dates and bars. (The harness's own full-history rows
  at each rule's fitted parameters are kept in the JSON too.)
- After tax (replicating `cmd_tax`): `tax.backtest_with_fills` at fixed live parameters,
  `load_fx(update=False)` from the main `data/`, `after_tax`, private person, gains 37%, losses 26%,
  netting "runs", USDT as crypto and USDT as money; growth per year in DKK, kept and sold at the end.
- Six close hours (00, 04, 08, 12, 16, 20 UTC; `tranches.shifted_panel` from `experiment/tranches`, the
  79 coins with 4h files, common last day **2026-12-01** as in tranches.md; the intraday bars of a shifted
  day are the six 4h bars inside it). **Primary: full history at fixed live parameters** per hour, B−A and
  C−A in CAGR and Sharpe, and the count of hours where the difference is negative. Secondary: walk-forward
  refit per hour, same differences. Check first: A at h = 0 on the shifted panel reproduces tranches.md
  (16.4%, 2,136 orders at 5 / 0.2).
- Injected crashes: `analysis.crash_scenarios` called directly (never `analyze`), at live parameters, on
  the dates it picks from rule A's full-history weights, used for all three rules. Its `_shock` only scales
  the daily frames, so it is wrapped to scale the 4h arrays the same way (asserted: first bar's open = the
  daily open, last bar's close = the daily close). Shapes:
  - 35% one-day **gap at once**: the whole drop in the day's first 4h bar;
  - 35% **spread across the day**: each of the six 4h closes falls by the same ratio (0.65^(1/6) per bar);
  - **39% over 6 days** (every coin −8% a day): each day spread the same way over its six bars;
  - also kept: the slide in the largest holding only.
  Reported: average and worst loss over the next 60 days per rule, and per date ("All protections on",
  hard halt enforced). No other crash sizes are added after seeing results.

## How the result is read (fixed before running)

- "Tested == traded" holds for A if `trader.py` drops its between-candles check (daily-only live); for B if
  the backtest models the intraday check (a change to `backtest.py` / `strategy.py` and a new `risk` key,
  which changes the method fingerprint and voids the holdout); for C if both sides adopt the halt-only
  intraday check. trader.py is not a method file, so a trader-only change leaves the fingerprint alone.
- B's cost is read as **systematic** if B−A full-history CAGR (fixed parameters) is negative at 5 or 6 of
  the six hours and the walk-forward at 00:00 is also lower; otherwise as one-event noise.
- C is worth having over A only if it lowers some injected crash loss; on history it is expected to cost
  nothing (see check 3).
- B on 4h closes is still an approximation of a 30-minute poll; only A is identical between backtest and
  trader by construction.

## Results

Raw numbers: [breaker-match.json](breaker-match.json); script: [breaker_match.py](breaker_match.py)
(`python research/experiments/breaker_match.py [baseline probe replay main hours crash]`). Code on this
branch: `risk.intraday_limits` in `cryptobot/config.py`, `Engine.intraday_check(limits=...)` in
`strategy.py`, the 4h loop in `backtest.py` (brought from `experiment/intraday-exits` 267e601;
`BacktestResult.limit_events` added), `data.load_intraday(hour=, before=, fields=)`, and
`cryptobot/tranches.py` from `experiment/tranches`. Tests: `tests/test_intraday.py` (13).

### Checks

1. **Baseline (rule A) reproduced.** Full history at 5 / 0.2: **37,574.29**, **2,136** orders (with and
   without the 4h arrays attached, with the halt enforced or not: identical). Walk-forward **18.15%**
   (18.1496%) / Sharpe **1.394**, fitted 5 / 0.2, on the harness panel ending at `holdout_start`
   2026-12-03. The 18.16% quoted before is the panel ending 2026-12-02: refitted on that panel it gives
   18.158% / 1.394 (checked, scratch script), so reproduced. After tax at 37%
   (DKK; 18.1% a year before tax): USDT as crypto **10.3%** kept / 10.1% sold at the end; USDT as money
   **11.2%** / 11.2%.
2. **Bridge** (scratch script, not in the JSON). The cherry-picked code as it was (commit 4851d68, `intraday_breaker=True`, V3 semantics) at
   5 / 0.2: 15.24% / Sharpe 1.246, trips 2020-05-10 and 2023-10-19 (04:00 bar), 9 exit orders, as in
   intraday-exits.md. With B's exact trader semantics (no extra pause day, fill at the polled 4h close,
   halt enforced intraday): 15.29% / 1.250, same two trips. The semantic fixes are worth +0.05 points.
3. **Halt probe: never touched.** 45 runs: all 9 grid combinations at 00:00 x (1x, 2x costs, 1-day-late
   fills), and 5 / 0.2 x the same three at each of the six close hours. The deepest intraday drawdown from
   the all-time high is **17.9% on 4h closes and 18.4% on 4h lows** (16:00 panel, 2x costs, Oct/Nov 2024),
   against the 25% halt. The lowest intraday equity is **22% above the 80% floor** (Feb 2019). In all 45
   runs C's equity curve equals A's exactly, and B never halts. **So C equals A on history; only injected
   crashes could tell them apart (and they don't, below).**
4. **Trader replay: B is what `trader.py` does.** The real `Trader` (paper broker, temp state folder): one
   daily cycle per day plus a between-candles cycle at each of the five 4h closes of the next day (prices =
   those closes; gapless daily opens; minimum order 0), against `run_backtest(enforce_halt=True)` with
   rule B. Equal on every day in every window: equity gap 0.0, same orders, same Engine state at every
   daily decision, same trips and halts at the same bar.

   | Window | Settings | Orders | Limit events (identical on both sides) |
   |---|---|---|---|
   | 2018-03-05 to 2026-12-03 | live (12% / 25% / 80%) | 2,134 | breaker 2020-05-10 04:00; breaker 2023-10-19 04:00 |
   | 2021-01-01 to 2022-12-31 | breaker 5% | 353 | 5 trips, 3 intraday (16:00, 08:00, 16:00) |
   | 2021-04-01 to 2022-04-20 | halt 6%, breaker off | 280 | halt 2022-04-06 12:00 |
   | 2022-04-01 to 2023-10-15 | floor 95%, breaker off | 314 | halt (floor) 2023-10-02 12:00 |

   The first two forced windows tried (halt 10%, floor 97%, Jan-Jul 2021) had no event at all; they are
   kept in the JSON and were replaced by the two above, picked from rule-B backtests. For speed the replay
   hands the trader the full-panel signals cut to its panel (checked equal to a fresh computation at two
   cut points per window). What the replay cannot check: live polls every 30 minutes on live prices. B is
   the trader's logic at 4h granularity, not the 30-minute rule itself.

### A vs B vs C at 00:00 UTC (the traded hour)

| | A daily only | B live rule | C halt/floor only |
|---|---|---|---|
| Walk-forward CAGR / Sharpe / max DD | 18.15% / 1.394 / 12.4% | **16.72% / 1.305 / 12.5%** | = A |
| Walk-forward 2023 | +16.2% | **+7.1%** | = A |
| Full history 5 / 0.2: final equity | 37,574 | 34,711 | = A |
| ... CAGR / Sharpe / max DD | 16.34% / 1.319 / 12.3% | 15.29% / 1.250 / 12.4% | = A |
| ... orders | 2,136 | 2,134 | = A |
| 2x costs CAGR / Sharpe / DD | 14.41% / 1.188 / 12.9% | 14.88% / 1.223 / 12.6% | = A |
| 1-day-late fills CAGR / Sharpe / DD | 18.16% / 1.391 / 13.2% | 17.86% / 1.374 / 14.6% | = A |
| After tax 37%, USDT as crypto (kept / sold at end) | 10.3% / 10.1% | 9.6% / 9.4% | = A |
| After tax 37%, USDT as money | 11.2% | 10.5% | = A |

"= A": identical to the cent (C never acts). Every rule's full-history fit picks 5 / 0.2; B's walk-forward
folds pick the 30% stop in 5 of the last 7 folds (A: none).

**Breaker trips (date, when):**

- A: 2020-05-10 (daily close). 2x costs: 2020-04-30, 2023-10-02, 2024-10-25 (closes). Late fills:
  2023-08-02, 2024-10-25.
- B: 2020-05-10 **04:00** (hours before A's), **2023-10-19 04:00** (A never trips there). 2x costs:
  2020-04-30 close, 2023-10-02 20:00, 2024-10-23 04:00 (two days before A's). Late fills: 2023-07-10
  04:00 (A: 2023-08-02), 2024-10-25 close.
- C: as A. No hard halt under any rule in any historical run.

### Six close hours (79-coin shifted panels, last day 2026-12-01)

Check: A at h = 0 gives 16.35% and 2,136 orders (tranches.md: 16.4%, 2,136).

| Hour | A fixed 5/0.2 CAGR / Sharpe | B−A CAGR (pts) | B−A Sharpe | B's trips vs A's | A walk-forward | B−A WF CAGR | B−A WF Sharpe |
|---|---|---|---|---|---|---|---|
| 00:00 | 16.35% / 1.320 | **−1.05** | −0.070 | adds 2023-10-19 04:00 | 18.17% | −1.44 | −0.089 |
| 04:00 | 16.78% / 1.315 | 0.00 | 0.000 | same | 15.33% | +0.65 | +0.034 |
| 08:00 | 18.56% / 1.418 | **−0.51** | −0.037 | 2024-09-20 instead of 2024-10-01 | 21.51% | −0.67 | −0.045 |
| 12:00 | 16.54% / 1.314 | +0.04 | +0.003 | Aug 2023 trip 20 h earlier | 19.49% | +0.09 | +0.008 |
| 16:00 | 16.20% / 1.297 | 0.00 | 0.000 | Oct 2023 trip 16 h earlier | 19.21% | 0.00 | 0.000 |
| 20:00 | 17.14% / 1.355 | +0.06 | +0.004 | 2024-08-24 instead of 08-25 | 16.74% | +0.37 | +0.026 |

B−A is negative at **2 of 6** hours (2 zero, 2 positive) at fixed parameters and at 2 of 6 in
walk-forward; mean −0.24 and −0.17 points a year. C−A is exactly 0 at all six hours, in both measures.
By the rule fixed in advance (systematic only if negative at 5 or 6 hours), **B's cost is one-event
noise, not a systematic drag**; but 00:00, the hour actually traded, is where it costs most.

### Injected crashes (`crash_scenarios`, 4h-aware; dates 2025-07-27, 2024-03-04, 2020-10-27 at 73%, 57%, 56% invested; all protections on)

Average (worst) loss over the next 60 days:

| Scenario | A | B | C |
|---|---|---|---|
| 35% gap, all at once (first 4h bar) | 22.5% (24.4%) | 21.3% (23.8%) | 22.5% (24.4%) |
| 35% spread across the day (six equal 4h steps) | 22.5% (24.4%) | **13.2% (13.7%)** | 22.5% (24.4%) |
| 39% over 6 days (−8% a day, spread over the bars) | 9.7% (11.0%) | 9.7% (11.0%) | 9.7% (11.0%) |
| Same slide, largest holding only | 5.3% (6.2%) | 5.3% (6.2%) | 5.3% (6.2%) |

Per date, spread-day crash: A 24.4 / 21.7 / 21.6%, B 12.9 / 13.7 / 12.8% (B trips at 12:00, 16:00 and
12:00 of the crash day). B's 1.2-point edge in the at-once gap is not a reaction to the gap: B sells at
04:00 right after it, and the real market (scaled by 0.65) kept falling later that day, which A, selling
at the next open, rode down (checked on 5 March 2024 only, scratch script). **C never fires in these
injected crashes**: at these three dates and exposures equity never falls 25% below its all-time high
(the worst loss from pre-crash equity is 24.4%). This is a result for these tests, not for C in general:
a 35% day at 73% exposure is right at the threshold, and at the 90% exposure cap it would pass it. In
the slow slide the trend filters act first under every rule.

## Conclusion (for the decision)

**What each rule buys and costs**

- **B (the live rule)** costs about 1 point a year at 00:00 (full history 15.3% vs 16.3%; walk-forward
  16.7% vs 18.2%, Sharpe −0.09; after tax about −0.7 points), almost all from one trip, 19 Oct 2023
  04:00. Across the six hours it is a wash (2 worse, 2 equal, 2 better; mean −0.2 points), and with
  doubled costs it beats A. It buys the one protection nothing else gives: a 35% fall spread over a day
  costs about 13% instead of 22.5%. Against a true gap it does nothing (21-24% either way).
- **C (halt and floor only)** costs nothing and buys nothing measurable: identical to A in all 45
  historical runs, at every hour, in walk-forward, after tax and in every injected crash. It acts only
  when equity is 25% below its all-time high (or at the floor) between closes, a bigger fall than history
  or these tests produced. Pure last-resort insurance.
- **A (daily only)** is the backtest as it is; live, it gives up the day-long-crash protection.

**Which change makes "tested == traded"**

- Keep the trader (B) and change the **backtest** to B: tested ≈ traded (4h closes vs 30-minute polls;
  live may trip somewhat more). It needs `backtest.py` / `strategy.py` changes and a new `risk` key, so the
  **method fingerprint changes and the holdout is void** (re-freeze), and every `analyze` / `fit` needs the
  4h data (the backtest raises if the flag is on without it). Headline walk-forward falls to 16.7% / 1.31.
- Change **`trader.py`** to A (drop the between-candles sell): tested == traded exactly, by construction.
  `trader.py` is not a method file (`research.METHOD_FILES`), so fingerprint and holdout stay. Live becomes
  as exposed to a day-long crash as the backtest says (22.5% in the test).
- Change **`trader.py`** to C (between candles: halt and floor only): tested == traded on every historical
  path and every injected crash here (C ≡ A), fingerprint and holdout unchanged, and live keeps a
  last-resort brake. The breaker's day-long-crash protection is given up, as under A. (The harness never
  enforces the halt, `enforce_halt=False`, so no headline number depends on A's or C's halt either way.)

**Reading.** If keeping the frozen holdout matters most, change the trader, not the backtest, and C is
the better trader change: the same numbers as A everywhere measured, plus a brake for the extreme day.
If the day-long-crash protection matters more than the holdout, keep B live and put it in the backtest,
accepting a re-freeze and a headline about 1.4 points lower at 00:00. Leaving things as they are keeps a
~1-point gap between what is reported and what runs, resting on one event.

**Proposed, not run:** an intraday breaker at a looser threshold (e.g. 18%) sits between B and C. Not
run: the A/B difference rests on one event and any threshold would be fitted to it.

What `trader.py` would need for C (not changed here): in the between-candles branch replace
`status = engine.check_limits(equity, enforce_halt=True)` (and the peak restore) by a halt-only check
**written inline in `trader.py`**: `hit = equity <= engine.floor or 1 - equity / max(engine.hwm, equity)
>= cfg["risk"]["halt_drawdown"]`; if hit, set `engine.halted` / `engine.halt_reason` as `check_limits`
does and sell everything. For A, drop the branch's sell. Do **not** reuse this branch's
`Engine.intraday_check` (it lives in `strategy.py`, a method file), and put any on/off switch under
`live`, not `risk` (`risk` is part of the fingerprint); otherwise the trader change voids the holdout too.

## Before merging (important)

This branch edits `cryptobot/strategy.py` and `cryptobot/backtest.py` and adds `risk.intraday_limits`.
All are in the method fingerprint (`research.METHOD_FILES`, `METHOD_KEYS`), so **merging the branch as a
whole changes the fingerprint and voids the holdout**, even with the flag off (results are identical to
the cent, the fingerprint is not). Safe to merge into main: `research/experiments/breaker-match.md` and
`breaker-match.json` only. `breaker_match.py` does not run on main without this branch's `cryptobot`
changes (and `cryptobot/tranches.py`); keep it here, or merge it as a record that runs only on this branch.

## Trial count

1 counted trial: rule C (run once through the full evaluation; no re-runs after a fix). Not counted:
the A baseline; B (re-measurement of the live rule, estimated as V3 in intraday-exits.md); the bridge;
the 45-run halt probe; the six-hour runs; the trader replays; the crash tests. `research.prior_trials`
was not changed here (105 → 106 if the main session counts C).

## Deviations and notes

- Walk-forward baseline 18.15% rather than 18.16%: the harness panel now ends 2026-12-03; on the panel
  ending 2026-12-02 it is 18.16% (check 1).
- The 4h files end with the 2026-12-03 08:00 bar (possibly partial), so on the last day B and C checked
  at most three bars; nothing triggered there.
- The bridge (check 2) and the at-once gap explanation come from scratch scripts, not from
  `breaker_match.py`; their figures are quoted here, not stored in the JSON.
- Loss-limit exits fill at the 4h close that triggered them (the trader's poll price), not at the next
  4h open as in intraday-exits.md. They are ticks apart.
- Two forced replay windows had no event; replaced by windows that do (both kept in the JSON).
- The replay feeds the trader cached signals (causality checked) because `compute_signals` took ~10 s per
  call on the busy machine.
- No `full_fitted` rows: every rule fits 5 / 0.2 on the full history, so they equal the fixed rows.
- The six-hour panels use the 79 coins with 4h files (80 columns with LUNA's split) and end 2026-12-01,
  the last day complete at all six hours. No 4h bar at or after 2026-12-04 00:00 UTC was read anywhere.
- `tests/test_intraday.py` updated for `intraday_limits` (13 tests); flags off, the backtest is unchanged.

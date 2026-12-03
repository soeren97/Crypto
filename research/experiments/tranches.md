# Experiment: spreading the trading time across tranches

**Date:** 3 December 2026
**Status:** run. Method and variants were declared and committed before running (commit "Declare
tranche experiment variants before running"); results added below. Raw numbers: `tranches.json`.

## Verdict (short)

- **Timing luck is large.** The same method, deciding at a different hour of the day, earned 15.3% to
  21.5% a year walk-forward (Sharpe 1.19 to 1.52); single years differ by up to 25 percentage points
  between hours (2024: +16% to +41%).
- **00:00 UTC was neither lucky nor unlucky on return** (4th of 6 on walk-forward growth and Sharpe, a bit
  below the median of 18.7% / 1.42) **but lucky on drawdown** (12.4%, 2nd smallest; four of the other
  hours fell 14-17% in Mar-Oct 2024, a slide 00:00 mostly missed).
- **Tranches do what averaging promises, and little more.** K = 6 gives 19.0% / Sharpe 1.44 / drawdown
  14.5% walk-forward, against the mean of the six hours 18.4% / 1.38 / 14.0% and the worst hour 15.3% /
  1.19 / 16.9%. It removes the lottery of which hour is picked and its Sharpe is a hair above the median
  hour (1.42), but its drawdown is no smaller than a typical hour's: the hours share the same bad
  stretches (Mar-Oct 2024), so averaging them gives the average depth. Holding the parameters fixed and
  marking every copy at 00:00 shows the same: K = 6 16.9% / 1.36 / 14.2% vs the mean copy 16.9% / 1.34 /
  14.7% (full history), a diversification gain of about +0.02 Sharpe and −0.5 points of drawdown.
- **Not adopted for live trading — a close call.** Three of the bar's criteria are met (Sharpe at least
  the median hour, much lower dispersion, 00:00 was not a bad hour), but there is no expected drawdown
  gain, and the price is six times as many orders (12,741 vs 2,136; fees +8%), each a separately taxed sale
  in Denmark, with the after-tax cost unmeasured. The backtest helper stays in the code behind
  `tranches.count = 1` (off).
- **The lasting value is the measurement.** Results move by several points a year with the decision hour
  alone, so a candidate change should be re-run at the other five hours (`tranches.shifted_panel` +
  `h.evaluate`) and adopted only if its gain over the baseline holds at most of them. (The spread above is
  of levels across hours; the noise of a *paired* difference, variant vs baseline at the same hour, was
  not measured and may well be smaller.)

Variants run: **3** tranche portfolios (V1-V3, as declared). The six single-hour runs are measurements of
the unchanged method; the h = 0 runs at capital / 6, on the 79-coin panel and the fixed-parameter per-hour
breakdown of V1's copies are controls. Before the data finished downloading, one debug run built a
00/08 pair on 36 coins to check code and timing; it printed no performance figures.

## Question

The strategy decides once a day on the candle that closes at 00:00 UTC. That hour is arbitrary. How much
of the result is timing luck (the hour chosen), and does running K copies, each with 1/K of the capital and
deciding at a different hour, give a steadier result at no loss of risk-adjusted return?

## Method (fixed before running)

- **Shifted daily candles.** From Binance 4-hour bars (`data/intraday_4h`), day D at offset h covers
  [D + h, D + 1 day + h): open = first bar's open, high/low = max/min, close = last close, volumes summed.
  Labelled D, so h = 0 is the exchange's own daily candle and all offsets share one date index, one warm-up
  and the same walk-forward folds. A day only uses bars that closed by its close time
  (`cryptobot/tranches.py`, tested in `tests/test_tranches.py`).
- **Universe.** The 79 coins that were ever in the dynamic universe (only they have 4h files). The volume
  filter and point-in-time membership are recomputed on the shifted days; the other candidates (never
  members at 00:00) keep their 00:00 volumes in the membership ranking. Exact at h = 0, approximate at
  other offsets.
- **Common end.** Every offset ends on the same last day label, the last one that is complete for all
  six offsets and all coins. h = 0 is rerun on that window as the reference.
- **Controls before measuring.** (1) harness baseline reproduces 18.2% / 1.39; (2) the 1d panel cut to the
  79 coins gives the same result; (3) h = 0 rebuilt from 4h bars matches the 1d candles and gives the same
  result through the harness.
- **Step 1 (measurement, not a variant).** Single copy at full capital (10,000) at each of the six offsets
  00/04/08/12/16/20 UTC, each fitted and walk-forward validated on its own candles, exactly as the harness
  does. Reported: walk-forward and full-history CAGR, Sharpe, max drawdown, year table, fitted params,
  orders, 2x costs, 1-day-late fills; spread (min / median / max) across offsets; rank of 00:00.
- **Step 2 (the variants).** Tranche portfolio = K copies at 10,000 / K each, every copy with its own
  Engine and costs (impact on its own smaller orders). **Every copy is marked to market at 00:00 UTC**
  from the 4h closes (holdings are fixed between a copy's decisions, so value = equity x (cash share +
  sum of weight x price change since its own close)); averaging curves marked at their own hours would
  smooth them and understate volatility and drawdown. Metrics are computed on those 00:00 values; a
  weekly-return Sharpe is reported as a cross-check. Calibration: the grid is run as K-copy portfolios and
  the walk-forward selects on the combined returns (`tranches.fit_tranches`).
- **Size control (not a variant).** h = 0 alone at 10,000 / 6, to separate "smaller orders pay less
  impact" from "timing diversification".
- **Orders.** Total orders across copies vs 2,136 for the baseline, fees, turnover, and the share of fills
  below `live.min_order_value` = 10 USDT (the backtest does not enforce it).

## Variants declared (3, at most 4 allowed)

| # | Tranches | Hours (UTC) | Capital per copy |
|---|---|---|---|
| V1 (primary) | K = 6 | 00, 04, 08, 12, 16, 20 | 1,667 |
| V2 | K = 3 | 00, 08, 16 | 3,333 |
| V3 | K = 2 | 00, 12 | 5,000 |

All three are built from the same six shifted panels.

## Adoption bar

Helpful only if the tranche portfolio's walk-forward Sharpe is at least the median single offset's,
its dispersion / tail risk is noticeably lower than picking one hour, it does not just look good because
00:00 happened to be a bad hour, and the extra orders (up to K x as many, each 1/K the size; every sale is
taxed separately in Denmark) do not eat the benefit.

## Results

Data: 4h bars for all 79 coins (none missing; every coin's bars cover its membership dates). Common last
day label **2026-12-01** (the last day that has closed at 20:00 UTC for every coin still trading), so all
rows below end one day before the 2026-12-02 baseline; that changes the full-history CAGR from 16.3% to
16.4% and nothing else.

### Controls (all passed)

| Control | WF CAGR | WF Sharpe | WF max DD | Full CAGR | Orders |
|---|---|---|---|---|---|
| Harness baseline (1d candles, all 186 candidates) | 18.2% | 1.39 | 12.4% | 16.3% | 2136 |
| Same, worktree with the `tranches` setting added (off) | identical JSON (byte for byte, run time excluded) | | | | |
| 1d candles, only the 79 coins with 4h files | 18.2% | 1.39 | 12.4% | 16.3% | 2136 |
| Same, ending 2026-12-01 | 18.2% | 1.39 | 12.4% | 16.4% | 2136 |
| h = 0 rebuilt from 4h bars, ending 2026-12-01 | 18.2% | 1.39 | 12.4% | 16.4% | 2136 |
| h = 0 at capital / 6 (smaller orders, less impact) | 18.2% | 1.40 | 12.4% | 16.4% | 2136 |

h = 0 rebuilt from 4h bars matches the exchange's daily candles exactly (152,160 coin-days; open, high,
low and close identical, volumes to 4e-16) and membership is identical. (`tranches.json` shows 1,646
"only in 4h" cells and 3,394 membership mismatches: both are one extra column, the relisted LUNA, which
shares its bar file with LUNA~2022 and so enters the shifted panels (80 columns) although it was never a
member; it is never a member at h = 0 either. On the 79 common columns everything matches.) The research fingerprint is
unchanged (9bef1ce88dc0). Smaller orders change nothing visible at this account size, so the tranche
results below are not a cost effect.

### Step 1: one copy at each decision hour (full capital, each fitted on its own candles)

| Offset (UTC) | WF CAGR | WF Sharpe | WF weekly Sharpe | WF max DD | Full CAGR | Full Sharpe | Full max DD | Orders | 2x costs | 1 day late | Fitted top_k / stop |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 00:00 (now) | 18.2% | 1.39 | 1.29 | 12.4% | 16.4% | 1.32 | 12.3% | 2136 | 14.4% | 18.2% | 5 / 0.2 |
| 04:00 | 15.3% | 1.19 | 1.18 | 12.1% | 16.8% | 1.32 | 12.3% | 2112 | 12.3% | 15.4% | 5 / 0.2 |
| 08:00 | 21.5% | 1.52 | 1.36 | 14.3% | 18.6% | 1.42 | 14.0% | 2054 | 16.4% | 19.3% | 5 / 0.2 |
| 12:00 | 19.5% | 1.45 | 1.32 | 12.8% | 17.2% | 1.36 | 12.8% | 2016 | 16.1% | 18.9% | 5 / 0.3 |
| 16:00 | 19.2% | 1.44 | 1.30 | 16.9% | 17.9% | 1.42 | 16.9% | 2026 | 16.8% | 17.0% | 5 / 0.3 |
| 20:00 | 16.7% | 1.28 | 1.20 | 15.7% | 15.5% | 1.25 | 15.6% | 2085 | 15.7% | 16.5% | 5 / 0.0 |

("2x costs" and "1 day late" are full-history CAGR.) Part of the spread is the fit choosing a different
stop (0.0 / 0.2 / 0.3) at different hours.

| Measure | Min | Median | Max | 00:00 | 00:00 rank (1 = best) |
|---|---|---|---|---|---|
| WF CAGR | 15.3% | 18.7% | 21.5% | 18.2% | 4 of 6 |
| WF Sharpe | 1.19 | 1.42 | 1.52 | 1.39 | 4 of 6 |
| WF max DD | 12.1% | 13.5% | 16.9% | 12.4% | 2 of 6 |
| Full CAGR | 15.5% | 17.0% | 18.6% | 16.4% | 5 of 6 |
| Full Sharpe | 1.25 | 1.34 | 1.42 | 1.32 | 4 of 6 |
| Full max DD | 12.3% | 13.4% | 16.9% | 12.3% | 1 of 6 |

Adjacent hours share 20 of 24 hours of price data, so the six runs are far from independent; read the
rank as "middle of the pack on return, at the good end on drawdown", not as a test.

**Pure timing, same parameters.** The table above lets each hour pick its own stop. With the parameters
held at top_k 5 / stop 0.2 for every hour (the copies inside V1, full history; CAGR is scale-free, so
capital / 6 does not matter), measured on each copy's own clock and marked at 00:00 UTC:

| Offset | CAGR | Sharpe (own clock) | Max DD (own clock) | Sharpe (00:00 marks) | Max DD (00:00 marks) |
|---|---|---|---|---|---|
| 00:00 | 16.4% | 1.32 | 12.3% | 1.32 | 12.3% |
| 04:00 | 16.8% | 1.32 | 12.3% | 1.37 | 12.6% |
| 08:00 | 18.6% | 1.42 | 14.0% | 1.45 | 14.2% |
| 12:00 | 16.3% | 1.30 | 13.9% | 1.29 | 14.8% |
| 16:00 | 16.3% | 1.30 | 17.1% | 1.26 | 17.6% |
| 20:00 | 16.7% | 1.33 | 15.7% | 1.32 | 16.7% |
| Mean of copies | 16.9% | 1.33 | 14.2% | 1.34 | 14.7% |
| **K = 6 combined** | 16.9% | | | 1.36 | 14.2% |

At fixed parameters the growth spread is narrower (16.3-18.6%, five of six hours within 16.3-16.8%), so
much of the walk-forward spread comes from the fit picking a different stop at different hours. The
drawdown spread (12.3-17.6%) stays, and 00:00 has the smallest.

**Membership approximation.** At 04:00 and 08:00, on 67-68 days after warm-up, a candidate without 4h
bars (never a member at 00:00) ranked into the 12 on shifted volumes and took a slot that could not be
traded here: 385 coin-days, about 1% of the slots. At 12, 16 and 20 UTC: 0-3 coin-days.

**The one-day-late clue from the 2026-12 audit was timing luck.** Filling a day late changes full-history
growth by +1.8 points at 00:00, but by −1.4 (04), +0.7 (08), +1.7 (12), −0.9 (16) and +1.0 (20) at the
other hours, and by only +0.4 for the K = 6 tranches.

### Walk-forward year by year

| Year | 00 | 04 | 08 | 12 | 16 | 20 | Range | V1 K=6 | V2 K=3 | V3 K=2 |
|---|---|---|---|---|---|---|---|---|---|---|
| 2020 | +23.0% | +19.0% | +32.7% | +36.2% | +35.9% | +35.2% | 17.2 pp | +32.0% | +33.2% | +31.5% |
| 2021 | +55.8% | +48.5% | +59.6% | +54.0% | +54.7% | +60.2% | 11.6 pp | +57.0% | +56.7% | +55.5% |
| 2022 | −2.2% | −2.5% | −2.8% | −3.2% | −2.1% | −3.5% | 1.3 pp | −2.7% | −2.4% | −2.7% |
| 2023 | +16.2% | +17.3% | +17.0% | +22.0% | +24.9% | +14.8% | 10.1 pp | +18.8% | +18.5% | +15.4% |
| 2024 | +25.7% | +20.2% | +40.8% | +21.8% | +16.2% | +16.4% | 24.6 pp | +23.6% | +24.8% | +21.7% |
| 2025 | +5.7% | +1.8% | +2.4% | +4.5% | +2.8% | −3.4% | 9.1 pp | +2.5% | +3.9% | +5.3% |
| 2026 | +6.5% | +5.7% | +7.1% | +5.3% | +6.6% | +5.2% | 1.8 pp | +6.2% | +6.9% | +6.1% |

### Step 2: tranche portfolios (the 3 variants), every copy marked at 00:00 UTC

| Portfolio | WF CAGR | WF Sharpe | WF weekly Sharpe | WF max DD | Full CAGR | Full Sharpe | Full max DD | Orders | Fees | Turnover / yr | 2x costs | 1 day late |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 00:00 single (now) | 18.2% | 1.39 | 1.29 | 12.4% | 16.4% | 1.32 | 12.3% | 2,136 | 1,481 | 7.6 | 14.4% | 18.2% |
| Mean of the 6 single hours | 18.4% | 1.38 | 1.28 | 14.0% | 17.1% | 1.35 | 14.0% | 2,072 | | | 15.3% | 17.6% |
| **V1 K=6** (00/04/08/12/16/20) | 19.0% | 1.44 | 1.32 | 14.5% | 16.9% | 1.36 | 14.2% | 12,741 | 1,594 | 7.7 | 15.1% | 17.3% |
| V2 K=3 (00/08/16) | 19.6% | 1.46 | 1.34 | 14.3% | 17.1% | 1.36 | 14.3% | 6,282 | 1,587 | 7.7 | 15.3% | 17.9% |
| V3 K=2 (00/12) | 18.4% | 1.41 | 1.30 | 13.0% | 16.5% | 1.33 | 12.9% | 4,243 | 1,507 | 7.5 | 14.7% | 17.5% |

Tranche calibration chose top_k 5 with stop 0.3 in the folds from late 2020 to 2022 (K = 6 also once in
2024), stop 0.2 otherwise, and top_k 8 in the first fold; final params top_k 5 / stop 0.2 for all three.

Notes:

- **Drawdown.** The tranches' worst slide is Mar-Oct 2024 (14.5% for K = 6), the episode that hit 04, 16
  and 20 UTC for 12-17% and that 00:00 mostly avoided (its worst, 12.4%, is the 2021-23 slide). Averaging
  hours gives the average depth of that shared slide, not a smaller one.
- **Orders and fees.** K = 6 places 6.0x the orders (2,055-2,234 per copy) at a sixth of the size; fees
  rise 8% (1,594 vs 1,481 over the full history) because each copy rebalances on its own. No fill was
  below `live.min_order_value` = 10 USDT at 10,000 capital (median fill 88 USDT; 658 fills, 5%, below 25),
  so the minimum is fine at this size but would start to bite at a few thousand total with K = 6. Every
  one of the ~6x sales is a separate taxable sale under the Danish rules (`tax.netting = "runs"`),
  multiplying the bookkeeping; tax was not simulated here.
- **Stress.** Doubled costs cost K = 6 about as much as the single copy (−1.8 vs −2.0 points).
- **Picking K = 3 because it scored best of the three would be selection on noise**: the differences
  between V1-V3 (Sharpe 1.41-1.46) are far smaller than the single-hour spread.

## Against the adoption bar

| Criterion | Result |
|---|---|
| Sharpe at least the median single hour (1.42) | **Met**, barely: K = 6 1.44 (mean hour 1.38, worst 1.19) |
| Noticeably lower dispersion than picking one hour | **Met**: one result instead of a 15.3-21.5% lottery (worst hour: 15.3% CAGR, 16.9% drawdown, 2025 −3.4%) |
| Noticeably lower tail risk | **Not met**: drawdown 14.5% vs mean hour 14.0%, median 13.5%, worst 16.9%; it avoids the worst hour's tail but is not below a typical hour's (fixed parameters: 14.2% vs mean copy 14.7%) |
| Not just good because 00:00 was a bad hour | **Met**: 00:00 was mid-pack on return (rank 4/6) and good on drawdown (2/6) |
| Orders x fees do not eat the benefit | **Unclear**: fees +8% are already in the numbers above; orders 6x, every sale taxed separately, after-tax effect not simulated |

**Verdict: does not help enough to adopt — a close call.** The tranche portfolio is a fair "hour-neutral"
version of the strategy, but it buys no expected drawdown reduction and costs six times as many taxable
sales. Keep trading one copy at 00:00 UTC; revisit only if the tax cost of many small sales is shown to be
negligible.

## Implementation in this branch

- `cryptobot/tranches.py`: `resample_daily` (shifted candles, no look-ahead), `shifted_panel` (prices,
  volumes and re-ranked membership on shifted days; reused tickers sliced by date), `mark_at_common_time`,
  `run_tranches` (K copies at capital / K, combined at 00:00 UTC), `fit_tranches` (walk-forward on the
  combined returns), `load_bars`, `tranche_hours`.
- `cryptobot/config.py`: `"tranches": {"count": 1, "bar_hours": 4}` (off). Nothing in the existing
  backtest, fit, audit or trader reads it; with it off the harness output is byte-identical and the
  research fingerprint is unchanged. If it were ever adopted, `tranches` belongs in
  `research.METHOD_KEYS` and `tranches.py` in `METHOD_FILES`.
- `tests/test_tranches.py` (11 tests): h = 0 equals the ordinary daily candle; shifted days use the right
  bars; no look-ahead (later bars changed or removed leave every closed day unchanged, unclosed days are
  never emitted); reused tickers stay apart; common marking; K identical copies add up.

### What a live version would need (not built)

1. 4h candle download and cache (`data._fetch_klines` with an interval argument; a `data/intraday_4h`
   store) and `shifted_panel` each cycle.
2. K sub-ledgers in the trader state (cash, units, its own Engine state: peaks, stop cooldowns, breaker),
   whose sum must reconcile with the one exchange balance in `_sync_with_exchange`.
3. A cycle that, after the 4h candle closing at hour 24·j/K, runs the Engine for sub-ledger j only and
   rebalances just that sub-ledger (orders could be netted across sub-ledgers, which saves orders but
   makes the per-copy accounting and tax lots harder).
4. Portfolio-level loss limits (halt / floor) on the summed equity, checked every poll as now.
5. Refit on `fit_tranches`, and the audit on tranche returns, so what is tested is what runs.

# Is the real coin universe lucky or typical? Random universes

**Date:** 5 December 2026
**Question:** the method trades the 12 most-traded coins of the day. Would it have done about as well on
any 12 coins, or did the real universe happen to be a good draw?
**Answer: the real universe is not typical.** Over the walk-forward period at fixed parameters its Sharpe
(1.47) beats 97% of random 12-coin universes drawn from the 186 candidates (pool A) and 98% of those
drawn from all 688 usable coins (pool B); with refitting, 97% of 30 draws. Part of the gap is mechanical:
random candidates are often too thinly traded for the $5M volume filter, so their slots sit in cash. With
the filter off on the same draws (A0) the real universe is still at the 89th percentile on Sharpe (just
under the declared 90 line), 92nd on growth and 98th on drawdown. Growth percentiles (100 in A, 99 in B)
partly reflect exposure: the real universe is about twice as invested as a random draw (14.4% of capital
on average against 7–8.5%), so Sharpe is the fairer comparison.

The trend rules help on any coins: they beat the draw's own buy-and-hold on Sharpe in 96–100% of draws
and on worst drawdown in all of them. And the real universe's coins were *worse* to buy and hold than
random ones over the walk-forward period (2.6% a year, against medians of 12.3% in pool A, which is
selected with hindsight, and 7.7% in pool B), so the edge is not that the volume ranking picked coins that
rose. Candidate explanations, none tested here: the ranking's turnover into newly active coins (about 24
tradable entries a year against about 5 in a random draw), the higher exposure, full liquidity, and
cleaner trends in heavily traded coins.

**Status:** declared in commit a0fc2fe, run with the declared seed, results below the line.

This is a **diagnostic of the unchanged method, not a new variant**. Nothing in `cryptobot/` changes,
the method fingerprint stays 9bef1ce88dc0, and `research.prior_trials` is not raised.

## Declared before running

### What is fixed

- Parameters: [model.json](../../model.json) as it stands (ensemble windows, `top_k` 5, `trail_stop` 0.2).
  No refit, except in the walk-forward check below.
- Config as traded ([config.json](../../config.json)): dynamic universe, 10,000 starting capital, fee 0.1%,
  slippage 0.05%, square-root impact coefficient 1.0, all risk limits as configured.
- Data: the main checkout's `data/`, read only, cut at **2026-12-02** (the last in-sample day; `data/`
  already holds a 2026-12-03 candle, which belongs to the holdout and is dropped).
- Periods: walk-forward period 2020-03-04 to 2026-12-02 (the slice of each full-history run, starting at
  the close of 2020-03-03 so the first day's return counts) and full history 2018-03-05 to 2026-12-02.

### Draw procedure (point-in-time, no look-ahead)

Each draw gives every coin in the pool a random priority (a random permutation). On each day the universe
is the 12 highest-priority coins that are inside their own data span that day (between their first and
last candle) and have at least `risk.min_history_days` (200) days of candles. When a member's data ends it
leaves and the next-highest-priority eligible coin fills in; when a newly listed coin with a higher
priority reaches 200 days of history it enters and the lowest-priority member leaves, much as the real
universe changes when volumes shift. The draw's universe replaces the panel's `member` mask; everything
else (history and volume filters, signals, engine, costs) is the unchanged code. BTC is always in the
panel as the regime coin; it is a member only if its priority puts it in the top 12.

Pools:

| Run | Pool | `min_quote_volume` | Draws |
|---|---|---|---|
| A (headline) | the 186 candidates in `data/universe.json` | 5,000,000 (as traded) | 1,000 |
| A0 | the same, **the first 500 draws of A with the same priorities** | 0 | 500 |
| B | every usable coin in `data/` (688 after `universe.exclusion_reason` and `split_at_gaps`, as in `build_candidates`) | 0 | 1,000 |
| A-refit | **the first 30 draws of A**, full walk-forward refit (`optimize.fit`, `save=False`, `use_cache=False`) | 5,000,000 | 30 |

A0 separates the two things a random draw changes in pool A: which coins, and how many of them pass the
volume filter (an untradable member leaves its slot in cash rather than going to a worse coin).

Seed **20261205**. Draw `i` of a pool uses `numpy.random.default_rng([20261205, pool_id, i])` (pool A and
A0: 0, pool B: 1), so results do not depend on worker scheduling. Debugging used seed 777 only.

The reference ("real universe") is the same code path with the real volume-ranked `member` mask, at the
same fixed parameters: full history 16.3% a year. Its fixed-parameter walk-forward slice is the reference
for A, A0 and B; for A0 and B it is also given with `min_quote_volume` 0. For A-refit the reference is the
real universe's own walk-forward refit (18.2% a year, Sharpe 1.39). BTC buy-and-hold is shown alongside.

### Metrics

For each draw, walk-forward period and full history: CAGR, Sharpe, worst drawdown, longest underwater
stretch (days), whether it loses money (total return below zero), whether it hits the hard halt or the
capital floor. Full history uses the engine's own flag (25% from the all-time high or equity at or below
80% of the start); the backtest does not enforce the halt, so anything after a breach is hypothetical. The
walk-forward slice uses the same two limits measured on the slice itself.

Distribution: median, 5th, 25th, 75th, 95th percentile. The real universe's **percentile** is the share of
draws it does better than (ties count half): higher CAGR/Sharpe is better, smaller drawdown/underwater is
better, so 100 always means "better than every draw".

**Buy-and-hold comparison**, per draw: equal-weight buy-and-hold of the draw's own coins, held from each
day's members as of the previous close, rebalanced daily, no costs (the point-in-time equivalent of
`backtest.buy_and_hold`, which ignores membership). Paired differences in CAGR, Sharpe and worst drawdown,
and the share of draws in which the trend rules win on each. The same function is run on the real universe.

Supporting diagnostics: tradable members per day, average share invested, share of member-days also in the
real universe, distinct coins used, entries per year, eligible coins per year in each pool, and the
correlation of a draw's walk-forward CAGR with its overlap, tradable count and share invested.

### How the result will be read (declared before seeing it)

- Real universe at the 25th–75th percentile of A on walk-forward CAGR and Sharpe: **typical**. Above the
  90th: the result depends on the coins, **lucky or volume-selected**. Below the 10th: unlucky.
- A high percentile is not automatically luck: ranking by volume is part of the method (liquid coins, lower
  impact, fewer stale closes). If A0 closes most of the gap to the real universe, the gap is the volume
  filter leaving random draws in cash; if B is far below A, picking from coins that were ever large matters.
- **Trend rules add value regardless of coins** if they beat the draw's own buy-and-hold on Sharpe and on
  worst drawdown in at least 75% of draws. CAGR is secondary: the method is in cash much of the time.
- **The fixed-parameter picture holds** if the 30 refit draws have a median within about 2 points of CAGR
  and 0.15 of Sharpe of the same 30 draws at fixed parameters, and the real universe's percentile among
  them is in the same band (typical / lucky / unlucky) as in A.

### Caveats (stated in advance)

- Draws are not independent: all share the same calendar history and the same BTC regime filter, so in
  2022 every draw is mostly in cash. The spread across draws understates how different another history
  could be.
- Early history overlaps: in 2018–2019 few coins have 200 days of history, so draws nearly coincide with
  each other and with the real universe.
- Pool A is itself chosen with hindsight: "ever among the 30 most traded" includes coins that only became
  large later. Pool B has no such selection.
- Thin coins have stale closes and pump wicks. A stale close means low measured volatility, which raises
  the momentum score and the volatility-targeted weight (up to the 25% cap). The impact model charges thin
  coins more but cannot fill an order that the real book could not.
- A coin whose data ends is sold at its last price, which is optimistic for delistings.
- Buy-and-hold pays no costs; the strategy pays fees, slippage and impact.

### Compute

About 2.1 s per draw (both pools, after dropping coins that are never members, checked to give an identical
equity curve), 13 s per refit draw; 2 worker processes; about 50 minutes in total.

Reproduce (from the repository root): `python research/experiments/random_universes.py`. The script's
`--check` mode reruns the equivalence checks (real mask through this script's path equals a plain
`run_backtest`; pool B restricted to the 186 candidates equals pool A; the fast draw path equals
`compute_signals` with the mask on the full pool).

---

## Results

Run on 5 December 2026 with seed 20261205: 1,000 + 500 + 1,000 draws plus 30 refits, 32 minutes on 2
workers. Raw output (every draw, summaries, references): [random-universes.json](random-universes.json).

References (same code path): the real universe at fixed parameters makes **19.5% a year, Sharpe 1.47,
worst drawdown 12.0%** over the walk-forward period (16.3%, 1.32, 12.3% over full history); with the
refit, 18.2% and Sharpe 1.39, as published. BTC buy-and-hold: 32.6% a year over the walk-forward period
(Sharpe 0.78, drawdown 77%).

### Walk-forward period 2020-03-04 to 2026-12-02, fixed parameters

"Real pct" = share of draws the real universe does better than (100 = better than all; for drawdown and
underwater, smaller is better).

| Run | Metric | 5th | 25th | Median | 75th | 95th | Real | Real pct |
|---|---|---|---|---|---|---|---|---|
| **A** (186 candidates, volume filter on) | CAGR | 5.2% | 8.1% | 10.1% | 12.0% | 15.6% | 19.5% | **100** |
| | Sharpe | 0.57 | 0.83 | 0.99 | 1.14 | 1.37 | 1.47 | **97** |
| | Worst drawdown | 10.9% | 12.9% | 14.3% | 15.8% | 18.8% | 12.0% | 86 |
| | Longest underwater (days) | 724 | 726 | 820 | 993 | 1049 | 452 | 100 |
| **A0** (same draws, filter off) | CAGR | 9.2% | 12.0% | 14.5% | 17.1% | 20.1% | 19.5% | **92** |
| | Sharpe | 0.80 | 1.02 | 1.19 | 1.35 | 1.57 | 1.47 | **89** |
| | Worst drawdown | 12.5% | 14.7% | 16.6% | 18.9% | 22.3% | 12.0% | 98 |
| | Longest underwater (days) | 530 | 725 | 759 | 978 | 1017 | 452 | 100 |
| **B** (688 usable coins, filter off) | CAGR | 6.1% | 9.5% | 11.8% | 14.1% | 17.3% | 19.5% | **99** |
| | Sharpe | 0.56 | 0.82 | 0.97 | 1.13 | 1.34 | 1.47 | **98** |
| | Worst drawdown | 14.6% | 17.6% | 20.2% | 23.2% | 27.3% | 12.0% | 100 |
| | Longest underwater (days) | 724 | 784 | 982 | 994 | 1050 | 452 | 100 |

The real universe with the volume filter off gives the same walk-forward figures (19.5%, 1.47, 12.0%), so
the percentiles of A0 and B are the same against either reference.

| Run | Draws losing money | Draws hitting the halt or floor |
|---|---|---|
| A | 0% | 0.3% |
| A0 | 0% | 1.2% |
| B | 0% | **14.4%** |

### Full history 2018-03-05 to 2026-12-02, fixed parameters

| Run | Metric | 5th | 25th | Median | 75th | 95th | Real | Real pct |
|---|---|---|---|---|---|---|---|---|
| A | CAGR | 5.5% | 7.7% | 9.3% | 11.0% | 13.9% | 16.3% | 99 |
| | Sharpe | 0.61 | 0.81 | 0.95 | 1.08 | 1.27 | 1.32 | 97 |
| | Worst drawdown | 11.2% | 12.9% | 14.3% | 15.8% | 18.8% | 12.3% | 84 |
| | Longest underwater (days) | 724 | 726 | 820 | 993 | 1049 | 452 | 100 |
| A0 | CAGR | 8.4% | 10.7% | 12.7% | 14.6% | 17.3% | 16.3% | 92 |
| | Sharpe | 0.79 | 0.96 | 1.11 | 1.24 | 1.41 | 1.32 | 87 |
| | Worst drawdown | 12.6% | 14.8% | 16.6% | 18.9% | 22.3% | 12.3% | 97 |
| B | CAGR | 6.2% | 8.9% | 10.6% | 12.5% | 15.0% | 16.3% | 99 |
| | Sharpe | 0.58 | 0.80 | 0.93 | 1.06 | 1.22 | 1.32 | 98 |
| | Worst drawdown | 14.6% | 17.6% | 20.2% | 23.2% | 27.3% | 12.3% | 100 |

Losing money and halt shares are the same as over the walk-forward period (every large drawdown falls
inside it). Underwater figures equal the walk-forward ones for the same reason.

### Trend rules against buy-and-hold of the same coins

Paired per draw: the method against equal-weight buy-and-hold of that draw's own members (no costs).

| Run, period | B&H median CAGR / Sharpe / drawdown | Method wins on CAGR | on Sharpe | on drawdown | Median Sharpe gain |
|---|---|---|---|---|---|
| A, walk-forward | 12.3% / 0.59 / 93% | 41% | **96%** | **100%** | +0.41 |
| A0, walk-forward | 12.0% / 0.59 / 93% | 60% | **100%** | **100%** | +0.60 |
| B, walk-forward | 7.7% / 0.54 / 94% | 65% | **98%** | **100%** | +0.43 |
| A, full history | −4.4% / 0.40 / 93% | 98% | 100% | 100% | +0.56 |
| A0, full history | −4.5% / 0.40 / 93% | 100% | 100% | 100% | +0.71 |
| B, full history | −7.5% / 0.36 / 94% | 99% | 100% | 100% | +0.57 |
| Real universe, walk-forward | 2.6% / 0.45 / 92% | yes (19.5%) | yes | yes | +1.02 |

Every buy-and-hold basket falls more than 25% (at least 76%, 85–98% for the middle 90% of draws); the
method does so in 0.3% of A draws, 1.2% of A0 and 14% of B. Over the walk-forward period, which starts at the March 2020 low, buy-and-hold of random coins
often grows faster than the method (which is in cash most of the time), but with 90%-plus drawdowns.
Daily rebalancing of thin coins with stale closes also flatters equal-weight buy-and-hold somewhat.

### Why the real universe does better

| Diagnostic (walk-forward, median of draws) | A | A0 | B | Real |
|---|---|---|---|---|
| Tradable members per day (of 12) | **6.8** | 12 | 12 | 11.3* |
| Average share invested | 7.0% | 8.5% | 8.4% | **14.4%** |
| Member-days shared with the real universe | 10% | 10% | 4% | 100% |
| Coins entering the universe per year (full history) | 5.4 | 5.4 | 7.7 | **29** (24 with 200 days of history)* |
| Distinct coins used | 46 | 46 | 63 | 79 |
| Breaker trips (full history) | 1 | 2 | 3 | 1 |
| Correlation of draw CAGR with overlap with the real universe | 0.61 | 0.35 | 0.31 | |

\* Corrected after the run. The script counts "tradable" as member and liquid; for draws, membership
already requires 200 days of history, but the real universe's membership only needs 90 days of volume, so
its slots include new listings the method cannot buy yet. The JSON's `tradable_per_day_wf` of 12.0 and
`entries_per_year` of 29.2 for the real universe omit that rule; with it they are 11.3 and 23.9 (computed
from the same data, no re-run). The draws' figures are unaffected.

- **The volume filter explains about half of pool A's gap.** In A, a random candidate is often below the
  $5M daily turnover the method requires, so only 6.8 of 12 slots are tradable and the rest sit in cash.
  Removing the filter on the same draws (A0) lifts the median from 10.1% to 14.5% a year, against 19.5%
  for the real universe. It also raises drawdowns (median 14.3% to 16.6%) and breaker trips: thin coins
  are riskier to hold.
- **The rest is not "the coins happened to rise".** Buy-and-hold of the real universe's coins made 2.6% a
  year over the walk-forward period against a median 12.3% for pool A draws (7.7% for pool B, which has no
  hindsight selection), yet the method made 19.5% on the real coins against 10–15% on random ones. The
  real universe spends twice as much of its capital invested (14.4% against 7–8.5%) and turns over far
  faster: about 24 tradable coins enter it a year, against about 5 in a random draw, whose priorities are
  fixed. Candidate explanations: a ranking by recent volume keeps feeding the method newly active coins,
  which is what a trend rule needs; heavily traded coins may trend more cleanly; and the higher exposure
  follows from either. None was tested here. A draw whose priorities are reshuffled every few weeks would
  separate turnover from volume (a suggested follow-up, not run because it was not declared).
- **Pool B is about as good as A0 on growth but riskier**: median drawdown 20% and 14% of draws hit the 25%
  halt, against 1% in A0. Coins that were never among the 30 most traded are thinner, gappier and more
  prone to collapse; the stale-close effect gives them small measured volatility and so full 25% weights.
- **Early history is shared.** On 1 January 2019 only 15 coins in either pool had 200 days of history
  (2 on the first trading day, 5 March 2018), so draws then are close to each other and to the real
  universe; the difference builds from 2020 on, as the eligible pool grows to 146 (A) and 374 (B) coins.

### Walk-forward with refitting (first 30 draws of A)

| Metric | 5th | 25th | Median | 75th | 95th | Real (refit) | Real pct | Same draws, fixed params (median) | Refit minus fixed (median) |
|---|---|---|---|---|---|---|---|---|---|
| CAGR | 4.2% | 6.8% | 8.7% | 10.5% | 15.6% | 18.2% | 97 | 10.1% | −1.1 points |
| Sharpe | 0.62 | 0.79 | 0.93 | 1.07 | 1.36 | 1.39 | 97 | 0.98 | −0.02 |
| Worst drawdown | 11.0% | 12.9% | 14.0% | 15.7% | 17.3% | 12.4% | 83 | 13.9% | 0.0 |
| Longest underwater (days) | 726 | 823 | 933 | 994 | 1047 | 731 | 87 | 839 | +6 |

None of the 30 lost money or hit the halt. Refit and fixed results correlate 0.94 (CAGR) and 0.91
(Sharpe) across draws. **The fixed-parameter picture holds**: the refit costs about a point of growth, as
it does for the real universe (19.5% to 18.2%), and the real universe stays in the top band (97th).

### Reading, against what was declared

- Real universe above the 90th percentile of A on walk-forward growth and Sharpe (100th, 97th): by the
  declared rule, **the result depends on the coins: lucky or volume-selected**, not typical.
- A0 closes about half the gap (real at 92nd on growth and 89th on Sharpe, just under the 90 line), so
  roughly half is the volume filter leaving random draws in cash. The remaining gap is not explained by the
  real coins rising more; turnover, exposure and cleaner trends in liquid coins are candidates (not tested).
- B is not far below A0 on growth but much worse on drawdown and halts: choosing from coins that were ever
  large matters mostly for risk.
- **Trend rules add value regardless of coins**: they beat buy-and-hold of the same coins on Sharpe in
  96–100% of draws and on drawdown in 100%, both above the declared 75%.
- **The fixed-parameter picture holds** under refitting (median within 1.1 points of CAGR and 0.02 of
  Sharpe; real in the same band).

What this means for the strategy: the 18.2% walk-forward figure should not be read as what the trend
rules earn on crypto in general. On a random 12 coins from the same candidates they earn about 9–15% a
year at a Sharpe near 1.0–1.2, still well ahead of buy-and-hold on risk. The volume ranking is an active
ingredient, not neutral plumbing, and it was chosen with this history in view; it deserves the same
suspicion as any other design choice. Nothing changes in the method.

### Caveats

The ones declared above apply: draws share one calendar history and one BTC filter (so they are not
independent, and in 2022 all of them are mostly in cash); 2018–2019 overlap; pool A is selected with
hindsight; thin coins have stale closes and pump wicks; delisted coins are sold at their last price; and
buy-and-hold pays no costs. In addition, the real universe's percentile is measured against draws that
share none of its turnover, so "lucky" and "volume ranking works" cannot be told apart from this run alone.

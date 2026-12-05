# Is the real coin universe lucky or typical? Random universes

**Date:** 5 December 2026
**Question:** the method trades the 12 most-traded coins of the day. Would it have done about as well on
any 12 coins, or did the real universe happen to be a good draw?
**Status:** declared, not yet run. Results will be added below the line.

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

(to be added after the run)

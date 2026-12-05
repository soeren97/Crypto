# The frozen method on coins it was never designed on

**Date:** 5 December 2026. Branch `worktree-agent-add6c8bbe9d1dceda` (research only).
**Question:** does the frozen method (fingerprint 9bef1ce88dc0, parameters in [model.json](../../model.json))
do anything useful on coins that played no part in designing it?

This is a **diagnostic of the unchanged method, not a variant**: no code in `cryptobot/` changes, the
parameters are not refitted for the headline rows, and `research.prior_trials` is not raised.

## Status: declared, not yet run

Everything below this line up to "Results" was written and committed before any strategy result on the
unseen coins was computed.

## The unseen coins

`data/` holds daily candles for every USDT pair Binance ever listed (719 files after build_candidates
skipped leveraged and pegged tokens). `data/universe.json` lists the 186 candidates (coins ever among the
30 most traded by 90-day median volume) that the method was designed and audited on. Every design decision
so far looked only at those coins.

The unseen set is built exactly as `universe.build_candidates` builds its pool (same `exclusion_reason`:
stablecoins/fiat, leveraged, pegged, too little history; same `split_at_gaps`), with the data cut at
2026-12-02, and then every coin and gap-split piece that is in the candidate list is removed. Result
(checked before declaring): **502 coins** (497 tickers plus 5 older gap-split pieces: CVC~2022, KEY~2023,
STRAX~2024, VEN~2018, VIDT~2022), 165 of which stopped trading before the end, 366 with 400+ days of history.
None is a leftover piece of a candidate ticker. The list is saved as
[unseen-coins-universe.json](unseen-coins-universe.json) (same shape as `data/universe.json`).

**BTC** stays in the panel as the regime coin (the market filter reads its close), but it is left out of
the volume ranking and its membership is False on every day, so it can never be bought and does not take
one of the 12 places.

## Setup

- Parameters: model.json as frozen (ensemble windows, `top_k` 5, `trail_stop` 0.2), `run_backtest`
  directly. Config as committed (dynamic-universe rules, 10,000 budget, fee 0.1%, slippage 0.05%,
  impact 1.0 unless a row says otherwise).
- All panels (baseline included) are cut at **2026-12-02**, the last day of model.json's data; the data files
  already hold 2026-12-03, which belongs to the frozen holdout and is not used.
- Two periods: **full history** (from the end of the 200-day warm-up, 2018-03-05) and the **walk-forward
  period 2020-03-04 to 2026-12-02**. The walk-forward-period figure is primarily the slice of the full-history
  run (same positions, like-for-like with how the baseline's stitched walk-forward curve is built); a run
  started fresh on 2020-03-04 (new capital, new breaker peaks) is also reported, mainly for clean order and
  breaker counts inside the window.
- Secondary: the harness walk-forward (`optimize.fit` with `save=False, use_cache=False`, 9-combination
  grid over `top_k` and `trail_stop`) on each panel, i.e. the whole fit-then-trade procedure run on the
  unseen coins.
- Benchmarks (no costs, daily rebalanced equal weight): `backtest.buy_and_hold` over **all** unseen coins
  (BTC left out), and an equal-weight basket of **the day's members** (membership lagged one day, no
  look-ahead) - the coins each row could actually have bought. Delisted coins drop out of these means after
  their last day without any loss booked, so the baskets are flattering too.
- Reported per row: CAGR, volatility, Sharpe, worst drawdown, longest time under water, per-year returns,
  orders, turnover, fees, breaker trips, days a hard-halt limit was breached (the backtest does not enforce
  the halt), average invested, share of days invested, distinct coins held, first invested day, average
  number of members and of eligible coins, and P&L by coin (best coins, share of the gain from the best one).

## Rows

| Row | Coins | Universe | `min_quote_volume` | Costs |
|---|---|---|---|---|
| 1 | real candidates (data/universe.json) | top 12 by volume | 5,000,000 | impact 1.0 (reference) |
| 1s | as 1 | | | 2x costs; fills a day late (reference stress) |
| 2 | unseen | top 12 by volume among them | 5,000,000 (default) | impact 1.0 |
| **3** | unseen | top 12 by volume among them | 0 | impact 1.0 |
| 4 | as 3 | | 0 | impact 0 (flat 0.05% slippage) |
| 5 | unseen | all of them (`universe_size` 1000) | 0 | impact 1.0 |
| 6a | as 3 | | 0 | 2x costs |
| 6b | as 3 | | 0 | fills a day late |

Row 2 is the literal method. It is not the primary row because the unseen coins rarely clear the 5,000,000
volume floor: at year ends, 1, 0, 7, 68, 3, 51, 104, 8 and 8 of them (2018-2026) had a 30-day median above
it, so row 2 is expected to sit in cash for long stretches. **Row 3 is the primary row**: the same trend,
momentum and BTC rules on the 12 most-traded unseen coins of each day, with the volume floor removed and the
square-root impact cost charging for the thinness instead.

## How the results will be read (declared before running)

Primary figure: row 3, walk-forward period (slice), model.json parameters.

- **Minimum activity.** A row is only graded if, in the walk-forward period, it is invested (more than 1%
  of equity) on at least 25% of days and holds at least 10 different coins. Otherwise it is reported as
  "too little activity to judge", whatever its Sharpe.
- **The method generalises** if row 3 has all of: Sharpe at least 0.8; CAGR above 0; worst drawdown at most
  25% (the hard-halt level); a positive total without its single best coin; positive returns in at least 4
  of the 7 calendar years 2020-2026 (2020 and 2026 partial); CAGR above 0 both at 2x costs (6a) and a day
  late (6b); and a higher Sharpe than the members basket with at most half its worst drawdown.
- **It does not generalise** if row 3 has any of: Sharpe below 0.4; CAGR at or below 0; worst drawdown
  above 25%; the gain gone without the best coin; CAGR at or below 0 at 2x costs.
- Anything in between is **inconclusive / weak**: some edge, not clearly portable.
- The other rows are read descriptively: 4 minus 3 is what thin-coin impact costs; 5 against 3 is whether
  the "most traded" filter matters; 2 is what the literal method would have done; the harness walk-forward
  shows whether refitting `top_k`/`trail_stop` on these coins changes the picture. For reference the
  baseline (row 1) walk-forward is 18.2% a year, Sharpe 1.39, worst drawdown 12.4%.

## What was looked at before declaring

Coin counts, years of first listing, yearly median volume, how many coins clear 5,000,000 at each year end,
and counts of extreme daily moves (116 days with a move above 100% in the unseen set; the largest single-day
rise is +468%). The baseline was reproduced (below) and one unseen-panel backtest was timed (2.9 s) without
looking at its result. No strategy return on the unseen coins was seen.

Baseline reproduction: the harness walk-forward on the cut panel gives 18.16% / Sharpe 1.394 / drawdown
12.43%, matching the README's impact-on figures. model.json's stored `oos_metrics` (18.23% / 1.399 / 12.35%)
are reproduced **exactly** with `costs.impact` 0, i.e. they were computed before the impact cost model was
added; the fitted parameters are the same.

## Caveats known in advance

- **Not independent market history.** Same calendar, same BTC filter, same crypto cycles: the unseen coins
  move with the candidates, so this tests the coin-picking and sizing rules on different coins, not the
  method on a different market.
- **The pool is defined with hindsight against trend winners.** "Never in the top 30 by volume" excludes
  any coin whose run made it big, which is exactly what a trend method wants to catch. That biases the
  result down.
- **Thin coins have stale closes and pump wicks.** A close on a thin day may not be a price one could trade
  at; one-day pumps of several hundred percent exist in this set. The square-root impact model charges for
  size relative to turnover but not for this.
- **Delisted coins are sold at their last close**, which is optimistic: in reality such coins often gap
  down on the announcement and liquidity dries up before the last candle.
- **Few unseen coins exist before 2020** (2 first listed in 2018, 27 in 2019), so full-history CAGR is
  diluted by cash years; the walk-forward period is the fairer window.
- The secondary harness walk-forward's early folds train on mostly flat curves, so their parameter choice
  is close to arbitrary.

## Reproduce

    python research/experiments/unseen_coins.py

(from the repository root; reads market data from the main checkout's `data/` via harness.py, writes
[unseen-coins-universe.json](unseen-coins-universe.json) and [unseen-coins.json](unseen-coins.json)).

## Results

(to be filled in after the run)

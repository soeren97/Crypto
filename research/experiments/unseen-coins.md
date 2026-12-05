# The frozen method on coins it was never designed on

**Date:** 5 December 2026. Branch `worktree-agent-add6c8bbe9d1dceda` (research only).
**Question:** does the frozen method (fingerprint 9bef1ce88dc0, parameters in [model.json](../../model.json))
do anything useful on coins that played no part in designing it?

This is a **diagnostic of the unchanged method, not a variant**: no code in `cryptobot/` changes, the
parameters are not refitted for the headline rows, and `research.prior_trials` is not raised.

**Answer: it does not generalise, by the rule declared in advance.** On the 12 most-traded unseen coins
(row 3) the frozen method makes 1.9% a year over the walk-forward period with a Sharpe of 0.23 and a worst
drawdown of 27.6% (baseline: 19.6%, 1.47, 12.0% on the same slice). It loses money in 2024, 2025 and 2026,
the years the real universe still made 6-26%. What does carry over is the protection: an equal-weight
basket of the same coins lost 47% a year with a 99.8% drawdown, and the method avoided almost all of that by
sitting mostly in cash. It keeps the losses small; it does not find gains in these coins.

## Status

Everything from here up to "Results" was written and committed (commit 8f540b6) before any strategy result
on the unseen coins was computed. The Results section was added after the run.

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

Run on 5 December 2026 (about 2 minutes). Raw output: [unseen-coins.json](unseen-coins.json). The baseline
check passed: with flat costs the harness walk-forward reproduces model.json's 18.23% / 1.399 / 12.35%
exactly, and with impact on it gives 18.16% / 1.394 / 12.43%.

### Walk-forward period, 2020-03-04 to 2026-12-02, model.json parameters

Slice of the full-history run. Orders, breaker trips and halt days are from the run started fresh on
2020-03-04 (its figures match the slice to within 0.2 points everywhere). "Halt days" are days the 25%
drawdown / capital-floor limit was breached; the backtest does not enforce it, but the live trader would
have stopped trading on the first one.

| Row | CAGR | Volatility | Sharpe | Worst drawdown | Avg invested | Days invested | Coins held | Orders | Breaker trips | Halt days (first) |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 baseline, real universe | 19.6% | 12.7% | 1.47 | 12.0% | 14.4% | 60% | 55 | 1,900 | 0 | 0 |
| 1s 2x costs | 17.2% | 12.6% | 1.32 | 12.9% | 14.2% | 59% | 54 | 1,886 | 2 | 0 |
| 1s a day late | 20.9% | 13.3% | 1.49 | 13.2% | 14.6% | 60% | 54 | 2,483 | 2 | 0 |
| 2 unseen, top 12, 5M floor | −0.8% | 8.0% | −0.06 | 27.4% | 4.4% | 40% | 92 | 1,115 | 2 | 401 (2025-10-10) |
| **3 unseen, top 12, no floor** | **1.9%** | **10.2%** | **0.23** | **27.6%** | 7.0% | 52% | 111 | 1,725 | 3 | 83 (2026-05-16) |
| 4 as 3, flat costs | 2.2% | 10.2% | 0.26 | 27.2% | 7.0% | 52% | 111 | 1,728 | 3 | 62 (2026-05-16) |
| 5 unseen, all coins, no floor | 2.9% | 15.7% | 0.26 | 41.1% | 12.5% | 62% | 290 | 3,521 | 10 | 787 (2023-08-17) |
| 6a row 3, 2x costs | 1.1% | 10.2% | 0.15 | 28.9% | 7.0% | 52% | 111 | 1,718 | 3 | 179 (2026-05-16) |
| 6b row 3, a day late | 3.6% | 10.8% | 0.38 | 30.5% | 7.1% | 51% | 110 | 2,196 | 4 | 414 (2025-10-10) |

The harness walk-forward (refitting `top_k` and `trail_stop` every 180 days on the panel itself) gives the
same picture: row 1 18.2% / 1.39 / 12.4%; row 2 −0.8% / −0.07 / 22.8%; row 3 2.1% / 0.27 / 21.4%; row 4
2.2% / 0.28 / 21.2%; row 5 4.7% / 0.37 / 41.6%. On the unseen coins the refits mostly chose no trailing stop
or 12 coins, unlike the real universe, but no choice in the grid rescues the result.

### Year by year (walk-forward period; 2020 from 4 March, 2026 to 2 December)

| | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|
| 1 baseline | +36.1% | +51.8% | −2.1% | +16.7% | +25.7% | +5.7% | +6.5% |
| 2 unseen, 5M floor | −0.9% | +19.8% | −0.7% | +5.4% | −11.7% | −11.4% | −2.4% |
| **3 unseen, no floor** | −0.1% | +39.5% | −0.5% | +7.6% | −11.7% | −10.1% | −4.2% |
| 4 as 3, flat costs | +0.7% | +39.8% | −0.4% | +8.2% | −11.6% | −10.0% | −3.9% |
| 5 unseen, all coins | +14.4% | +25.8% | −5.9% | +22.5% | −18.8% | −9.1% | −0.9% |
| 6a row 3, 2x costs | −1.7% | +38.0% | −0.6% | +6.9% | −12.0% | −10.4% | −5.5% |
| 6b row 3, a day late | +14.0% | +40.8% | −2.0% | +12.3% | −11.5% | −13.4% | −6.1% |
| Basket: day's top-12 unseen | −15.7% | +478.7% | −88.6% | +52.1% | −55.7% | −87.6% | −69.0% |
| Basket: all unseen coins | +39.3% | +522.3% | −74.6% | +97.4% | +7.3% | −76.8% | −49.0% |

### Buy and hold of the same coins (no costs, equal weight, daily rebalanced)

| Basket, walk-forward period | CAGR | Volatility | Sharpe | Worst drawdown |
|---|---|---|---|---|
| Day's top-12 unseen coins (what rows 2-4 could buy) | −46.7% | 96% | −0.15 | 99.8% |
| Day's unseen members, all coins (row 5) | +5.0% | 82% | 0.49 | 93.5% |
| All unseen coins (`backtest.buy_and_hold`) | −8.4% | 81% | 0.32 | 95.8% |
| For comparison: day's top-12 of the real universe | +2.7% | 81% | 0.45 | 92.2% |
| For comparison: all real candidates except BTC (185) | +17.6% | 87% | 0.64 | 90.9% |

The trend rules add a great deal over owning these coins: row 3 turns a basket that lost 47% a year and
nearly everything at its worst into a small gain with a 28% drawdown. But that is almost all avoidance. The
method held on average only 7% of equity in these coins (14% in the real universe) and caught +39.5% of
2021's +479%.

### Full history (2018-03-05 to 2026-12-02)

Almost no unseen coin had 90 days of volume before 2019 (2 listed in 2018, 27 in 2019), so the unseen rows
are in cash until February 2020 and the full-history figures are the walk-forward ones diluted by two flat
years: row 1 16.3% / Sharpe 1.32 / 12.3% (2,136 orders, 1 breaker trip); row 2 −0.6% / −0.05 / 27.4%;
row 3 1.4% / 0.20 / 27.6% (1,731 orders, 3 trips); row 4 1.7% / 0.23 / 27.2%; row 5 2.2% / 0.23 / 41.1%
(10 trips); 6a 0.8% / 0.13 / 28.9%; 6b 2.8% / 0.33 / 30.5%. Baseline stress: 14.4% / 1.19 at 2x costs,
18.2% / 1.39 a day late.

### Where the money came from

Row 3 made +1,311 on 10,000 over the whole history. TFUEL alone made +1,117 (85% of the total), then ANKR
+1,081, COTI +793, IMX +691, RLC +645; the biggest losers were RAY −438, RDNT −399 and WOO −340. Without
TFUEL the total is +194. Row 5's +2,093 is all TFUEL (+2,268); without it, −175. In the baseline the best
coin (BNB) is 26% of the total. Almost all of the unseen-coin gain is from 2021.

### Against the declared rule (row 3)

| Test | Needed to generalise | Row 3 | |
|---|---|---|---|
| Activity | invested ≥25% of days, ≥10 coins | 52%, 111 coins | graded |
| Sharpe | ≥ 0.8 (fail below 0.4) | 0.23 | **fail** |
| CAGR | > 0 | 1.9% | pass |
| Worst drawdown | ≤ 25% (fail above) | 27.6% | **fail** |
| Without the best coin | positive | +194 of +1,311 | pass, barely |
| Positive years 2020-2026 | ≥ 4 of 7 | 2 (2021, 2023) | fail |
| 2x costs / a day late | CAGR > 0 | 1.1% / 3.6% | pass |
| Against the members basket | higher Sharpe, ≤ half the drawdown | 0.23 vs −0.15; 27.6% vs 99.8% | pass |

Two of the declared "does not generalise" triggers fire (Sharpe below 0.4, drawdown above 25%), so the
verdict is **does not generalise**. Rows 2 (the literal method) and 5 are worse on Sharpe or drawdown. The
harness walk-forward agrees.

### What the other rows say

- **Costs are not the problem at this account size.** Flat costs instead of square-root impact (row 4 vs 3)
  add only 0.3 points a year: at 10,000 with 7% invested, positions are a few hundred USDT against coins
  trading millions a day. Doubling all costs (6a) costs 0.8 points. At much larger accounts impact on these
  coins would matter far more; that was not measured.
- **The volume floor barely matters.** The literal method (row 2) holds fewer coins (it is invested on 40%
  of days instead of 52%) and does slightly worse; the gap is mostly 2021 (+19.8% against +39.5%).
- **Opening the gate to every unseen coin (row 5) raises risk, not return:** 41% drawdown, 10 breaker
  trips, the 25% halt limit breached from August 2023 onwards, and the gain is one coin.
- **Filling a day late is again slightly better** (+1.7 points, as in the baseline). The experiments README
  already showed this is luck of the hour, not a signal.

### What this does and does not show

The parts of the method that limit damage (the BTC filter, the trend filter, volatility targeting, the
breaker) carry over to coins it never saw: they turned a −47% a year basket into roughly flat. The part
that makes money, picking the coins in the strongest trends, does not: in 2024-2026, when the real universe
still made 6-26% a year, the unseen top-12 lost 4-12% a year.

How much of that is the method and how much is the pool cannot be separated here. The pool was chosen with
hindsight as coins that **never** became big, which removes by construction the coins whose runs a trend
method lives on (and its members basket lost 47% a year, against +2.7% for the real top 12 over the same
days). A fair reading: the method's returns depend on trading coins that turn out to be major ones; on the
long tail it protects capital but earns nothing worth having. That is consistent with the ranking diagnostic
(modest predictive power, concentrated in strong-market weeks).

### Caveats

- Same calendar history and the same BTC filter as the design data, so this is not an independent market
  history; the unseen coins move with the candidates.
- The pool is biased against trend winners (above), so this result is pessimistic for the method.
- Thin coins have stale closes and pump wicks (116 days with a move above 100% in the set); fills at such
  closes may not have been possible. The impact model charges for order size, not for this.
- 165 of the 502 unseen coins stopped trading; positions in them are sold at their last close, which is
  optimistic. The buy-and-hold baskets also just drop a coin after its last day with no loss booked.
- The equal-weight baskets rebalance daily at no cost; with pump days in the data that flatters them
  (buying the dip and selling the spike every day), so they are not exact benchmarks.
- The halt is not enforced in the backtest. Every unseen row breaches it (rows 3, 4 and 6a from 2026-05-16,
  rows 2 and 6b from 2025-10-10, row 5 from 2023-08-17), so live trading would have stopped there pending a
  manual resume.

### Side finding

model.json's stored walk-forward figures (18.23%, Sharpe 1.399, drawdown 12.35%) are those of flat costs
(`costs.impact` 0). They predate the square-root impact model; the parameters are the same either way, and
with impact on the walk-forward is 18.16% / 1.394 / 12.43% (the figure the README quotes). Nothing changed.

The script was run twice (the second time after silencing a pandas warning in the basket code) with
identical figures; single process, about 2 minutes. Command: see "Reproduce" above.

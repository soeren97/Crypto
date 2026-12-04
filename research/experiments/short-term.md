# Short-term trades: only the ones that look likely to pay (research only)

**Date:** 4 December 2026
**Status:** declared – results appended below once run

This file is written in two steps, like the other write-ups here. The declaration was committed before any
result was computed; results and verdict are appended after.

## Declaration (written before running)

### Question

Can a short-term trade (held 4 hours to 3 days), taken only when a signal is unusually strong, earn more
than its costs, out of sample? This is the premise "only take the trades it deems likely to give a high
return": if it holds, net return should **rise with signal strength**, and the strongest bucket should clear
costs.

Research only: a standalone simulation on 4-hour candles (`short_term_sim.py`), not wired into `Engine`,
the backtester or the trader. The method fingerprint and the freeze are untouched.

### Already ruled out, so not repeated

- Daily dip-buying (2/3/5-day drops, 13 variants, rejected before the December review).
- Donchian breakouts and 4-hour candles for exits (`experiment/donchian-breakout`, `experiment/intraday-exits`).
- The 1-day and 7-day past returns were already looked at as ranking signals in
  [ranking-diagnostic.md](ranking-diagnostic.md); the signals below are on 4-hour bars and conditioned on
  volume, BTC or funding, so they are different conditions, but they are related.

### Data and rules (fixed up front)

- 4-hour Binance spot candles of the 79 coins ever in the universe (main checkout `data/intraday_4h/`),
  bar time = bar open, UTC. Funding rates from `data/funding/` (USDT-M perpetuals, every 8 hours).
- **Point-in-time universe:** a coin can only trigger on a bar of day d if it was a universe member at the
  close of day d−1 (`panel["member"]`, top 30 by 90-day median volume). Using all 79 coins would be hindsight.
- **Fills:** signal on the bar's close; buy at the next bar's open; sell at the close of the last bar of
  the holding period. No stops or targets (so the "both inside one bar" question does not arise).
- **Costs:** round trip 0.30% (fee 0.10% + slippage 0.05% per side, as `config.json`); stress 0.60%.
- **Holdout:** nothing on or after 2026-12-02 00:00 UTC is used (frozen design, holdout starts then).
- **Periods:** discovery 2018-01-01 to 2022-12-31, test 2023-01-01 to 2026-12-01. Thresholds and buckets
  below are fixed in signal units, not chosen from the data. A walk-forward "top 10% of past signals"
  rule is reported as well (threshold = 90th percentile of the signal over all prior bars, expanding).
- **Shared definitions:** `r` = log return of a 4-hour bar; `σ` = standard deviation of `r` over the
  previous 180 bars (30 days, excluding the current bar); `z = r / σ`; `V` = quote volume of the bar,
  `Vmed` = median quote volume over the previous 180 bars.

### Variants (research trials) – 4 signals × 3 holding periods = 12

| # | Signal | Fires when | Conviction (bucketed) |
|---|---|---|---|
| A | Volume-burst momentum (continuation) | `z ≥ 2` and `V ≥ 3·Vmed` | `z`: [2,3), [3,4), ≥4 |
| B | Capitulation bounce (reversal) | `z ≤ −2` and `V ≥ 3·Vmed` | `−z`: [2,3), [3,4), ≥4 |
| C | BTC-led catch-up (laggard after a strong BTC bar) | BTC bar `z_BTC ≥ 2` and coin's shortfall `s = (β·r_BTC − r)/σ ≥ 1` (β over the previous 180 bars), coin ≠ BTC | `s`: [1,2), [2,3), ≥3 |
| D | Negative-funding squeeze | latest funding rate `f ≤ −0.01%` per 8 h, entered on the first 4-hour bar after the funding time | `−f`: [0.01%,0.03%), [0.03%,0.1%), ≥0.1% |

Holding periods: 1 bar (4 h), 6 bars (1 day), 18 bars (3 days). Each signal is long only (spot).
Overlapping events of the same coin are all counted in the event study (one event per coin per bar);
the portfolio stage, if reached, holds at most one position per coin.

### What is measured (stage 1: event study)

Per variant, per conviction bucket, discovery and test separately and per year:

- number of events, mean net return per trade (1x and 2x costs), hit rate;
- **excess return** over the equal-weighted average return of all member coins over the same window
  (removes "the whole market went up that day");
- t-statistic **clustered by day**: event returns are averaged per calendar day first, then the t-statistic
  is taken over days, because extreme signals fire on the same few market-wide days across many coins;
- a matched baseline: the mean forward return of the same coin over the same horizon, from bars where it
  did not fire, in the same BTC trend state (BTC close above / below its 30-day mean of 4-hour closes).

### Gate to stage 2

Stage 2 (a sleeve on idle cash, combined with the trend method's daily P&L and judged by the repo's bar:
about +0.05 walk-forward Sharpe, ≤2 points of extra drawdown, survives 2x costs and late fills, not carried
by one year, trades per year reported) is built **only** if some variant's strongest bucket, in the test
period, has mean net return > 0 at 2x costs, a day-clustered t-statistic above 2, beats its matched
baseline, and is positive in at least 3 of the 4 test years. Otherwise the result is written up as a null.

The 12 variants count towards `research.prior_trials` (68 → 80) whatever the outcome; that change is left
to the owner, not made here.

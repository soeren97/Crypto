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

---

## Results (appended after running)

Runner: [short_term_sim.py](short_term_sim.py) (kept; reruns from a worktree or the main checkout and
rewrites [short-term.json](short-term.json)). 79 coins, bars from 2018-01-01 to 2026-12-01, nothing from the
holdout. One interpretation made while coding: the walk-forward "top 10%" threshold is the 90th percentile
of the conviction of **earlier events of the same variant** (at least 200 of them), not of all bars, since
every event already passes the firing threshold.

### Verdict: no variant passes the gate. Stage 2 was not built.

Strongest declared bucket, **test period 2023-01 to 2026-12-01**, per trade, after costs. "t (2x)" is the
day-clustered t-statistic at doubled costs; "vs market" is the return above the equal-weighted average of
all member coins over the same hours.

| Variant | Hold | Trades | Net | Net, 2x costs | Median net | Hit rate | vs market | t (2x) | Gate |
|---|---|---|---|---|---|---|---|---|---|
| A volume-burst momentum, z ≥ 4 | 4h | 346 | +0.17% | −0.13% | −0.33% | 44% | +0.27% | −2.66 | no |
| | 1d | 346 | −0.04% | −0.34% | −0.47% | 46% | −0.01% | −2.28 | no |
| | 3d | 346 | +1.83% | +1.53% | −0.25% | 49% | +0.33% | +0.31 | no |
| B capitulation bounce, −z ≥ 4 | 4h | 309 | +0.54% | +0.24% | +0.35% | 56% | −0.05% | −0.97 | no |
| | 1d | 309 | +1.78% | +1.48% | +1.09% | 60% | −0.34% | +0.49 | no |
| | 3d | 309 | +3.36% | +3.06% | +2.03% | 63% | +0.02% | +1.78 | no (t) |
| C BTC-led catch-up, shortfall ≥ 3σ | 4h | 30 | +0.24% | −0.06% | +0.34% | 63% | −0.07% | −0.02 | no |
| | 1d | 30 | +1.44% | +1.14% | +0.66% | 57% | −0.82% | +0.21 | no |
| | 3d | 30 | +3.98% | +3.68% | +3.76% | 73% | −2.70% | +0.29 | no |
| D negative funding, ≤ −0.1%/8h | 4h | 98 | −0.73% | −1.03% | −0.50% | 33% | −0.40% | −5.39 | no |
| | 1d | 98 | −0.19% | −0.49% | −0.64% | 41% | −0.72% | −0.40 | no |
| | 3d | 98 | −0.36% | −0.66% | −0.40% | 46% | −1.29% | −0.22 | no |

Full tables (every bucket, both periods, every year, the walk-forward top 10%) are in the JSON.

### What the numbers say

1. **Stronger signal does not reliably mean better trade.** The premise needs net return to rise with
   conviction in both periods. Only A at 3 days does (discovery +1.9% / +2.8% / +3.2%, test +0.9% / +1.2% /
   +1.8% across the three buckets), and there the median trade loses money: the mean is carried by a few
   large winners, with day-clustered t-statistics of 0.3–2.1. For B, C and D the strongest bucket in the
   discovery years is the *worst* one at 1 and 3 days (B 3d: +1.3%, −0.4%, −1.2%).
2. **The closest candidate, the 3-day capitulation bounce, is a bet on the whole market bouncing, not a
   coin pick.** In the test years its strongest bucket made +3.1% a trade at doubled costs, positive in
   all four years (2023 +0.6%, 2024 +5.3%, 2025 +5.2%, 2026 +1.3%). But its return over the market average
   is +0.02%: a coin crashing on heavy volume happens when everything crashes, and what was measured is
   the market's rebound. In the discovery years the same bucket lost (2018 −5.0%, 2022 −7.4%, all years
   −1.2%), because in a real bear market the rebound does not come. Its t-statistic (1.78) misses the bar,
   and with 12 variants × 3 buckets × 2 periods one row this good is expected by chance. It is a close
   cousin of the rejected daily dip-buying sleeve, at a shorter horizon, and fails for the same reason.
3. **At 4 hours nothing clears costs.** The 0.30% round trip is larger than any 4-hour edge found; most
   4-hour rows are negative before doubling costs.
4. **Negative funding is not a squeeze signal here.** Deeply negative funding preceded below-market returns
   at every horizon in the test years (−0.4% to −1.3% vs market).
5. **The walk-forward "top 10% of past signals" rule does not rescue anything.** It sharpens the test-period
   numbers for A and B at 3 days (B: +5.2% a trade, 74% hit rate, but 101 trades on only 31 days, t 1.69 at
   2x costs) and makes the discovery period worse (B 3d −2.2%, C 3d −3.3%). Picking the most extreme
   cases picks the most market-dependent ones.

### Post-hoc check (not declared, not a trial, does not change the verdict)

Is the bounce only good in some markets? Strongest bucket split by BTC trend (BTC above its 30-day mean of
4-hour closes): B at 3 days made +3.4% a trade at 2x costs with BTC down in the test years (t 2.05) but
−2.9% with BTC down in the discovery years. A at 3 days only worked with BTC up (test +2.4%, t 0.94).
The regimes flip between periods, so no filter suggested by this would be trustworthy without a fresh,
declared test on data not yet seen.

### What this means for the bot

- Nothing to add. Under the repo's bar no short-term variant reached stage 2, so its effect on the trend
  method's Sharpe, drawdown and order count was not simulated.
- The 12 declared variants count as trials: `research.prior_trials` 68 → 80 if this is recorded. That edit
  (in `cryptobot/config.py`) is left to the owner; this branch changes nothing under `cryptobot/`.
- Not tried, and why: 1-hour or faster candles (not downloaded; nothing at 4 hours suggests a faster
  edge that survives 0.30% costs, and faster trading only raises the cost share), order-book or trade-flow
  signals (no history available), and shorting (spot only, as the bot).
- If the idea is ever revisited, the one row worth a fresh declared test is B at 3 days restricted to the
  bot's own BTC filter being on, judged on post-freeze data only, and as a market-timing sleeve, not as
  coin selection.

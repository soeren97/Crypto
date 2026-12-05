# Short-term trades: only the ones that look likely to pay (research only)

**Date:** 4 December 2026
**Status:** measured – rejected (part 1: 4-hour bars and a sleeve; part 2: 1-hour bars; part 3: 15-minute bars)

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

## Results, stage 1 (appended after running)

Runner: [short_term_sim.py](short_term_sim.py) (kept; reruns from a worktree or the main checkout and
rewrites [short-term.json](short-term.json)). 79 coins, bars from 2018-01-01 to 2026-12-01, nothing from the
holdout. One interpretation made while coding: the walk-forward "top 10%" threshold is the 90th percentile
of the conviction of **earlier events of the same variant** (at least 200 of them), not of all bars, since
every event already passes the firing threshold.

Strongest declared bucket, **test period 2023-01 to 2026-12-01**, per trade. "Net" is the plain mean over
trades; "per day" is the mean of daily means (each signal day counts once, which is what the day-clustered
t-statistic tests, and closer to what a sleeve with limited money earns); "vs market" is the return above
the equal-weighted average of all member coins over the same hours.

| Variant | Hold | Trades | Days | Gross | Net | Net, 2x costs | Net per day | Median net | Hit rate | vs market | t | t (2x) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A volume-burst momentum, z ≥ 4 | 4h | 346 | 181 | +0.47% | +0.17% | −0.13% | −0.23% | −0.33% | 44% | +0.27% | −1.16 | −2.66 |
| | 1d | 346 | 181 | +0.26% | −0.04% | −0.34% | −0.58% | −0.47% | 46% | −0.01% | −1.50 | −2.28 |
| | 3d | 346 | 181 | +2.13% | +1.83% | +1.53% | +0.49% | −0.25% | 49% | +0.33% | +0.79 | +0.31 |
| B capitulation bounce, −z ≥ 4 | 4h | 309 | 106 | +0.84% | +0.54% | +0.24% | +0.04% | +0.35% | 56% | −0.05% | +0.13 | −0.97 |
| | 1d | 309 | 106 | +2.08% | +1.78% | +1.48% | +0.54% | +1.09% | 60% | −0.34% | +1.09 | +0.49 |
| | **3d** | 309 | 106 | +3.66% | **+3.36%** | **+3.06%** | +1.55% | +2.03% | 63% | +0.02% | **+2.21** | +1.78 |
| C BTC-led catch-up, shortfall ≥ 3σ | 4h | 30 | 14 | +0.54% | +0.24% | −0.06% | +0.29% | +0.34% | 63% | −0.07% | +0.62 | −0.02 |
| | 1d | 30 | 14 | +1.74% | +1.44% | +1.14% | +0.59% | +0.66% | 57% | −0.82% | +0.42 | +0.21 |
| | 3d | 30 | 14 | +4.28% | +3.98% | +3.68% | +0.84% | +3.76% | 73% | −2.70% | +0.46 | +0.29 |
| D negative funding, ≤ −0.1%/8h | 4h | 98 | 71 | −0.43% | −0.73% | −1.03% | −0.74% | −0.50% | 33% | −0.40% | −3.84 | −5.39 |
| | 1d | 98 | 71 | +0.11% | −0.19% | −0.49% | +0.07% | −0.64% | 41% | −0.72% | +0.13 | −0.40 |
| | 3d | 98 | 71 | −0.06% | −0.36% | −0.66% | +0.10% | −0.40% | 46% | −1.29% | +0.10 | −0.22 |

Plain means and per-day means differ, sometimes in sign (B at 4 hours: +0.54% per trade, +0.04% per day):
a few crowded days with many large moves dominate the plain mean. Full tables (every bucket, both periods,
every year, the walk-forward top 10%) are in the JSON.

### Gate: one cell passes, B at 3 days

The declared gate asks, for the strongest bucket in the test period: mean net > 0 at 2x costs, a
day-clustered t-statistic above 2, beating the matched baseline, and positive in at least 3 of 4 test
years. It does not say whether the t-statistic is taken at 1x or 2x costs. A first draft of this write-up
judged it at 2x and called everything a fail; that was a stricter reading chosen after seeing the numbers,
so it is withdrawn. On the declaration as written, **B at 3 days passes**: +3.06% a trade at 2x costs,
t = 2.21 (1.78 at 2x), +3.7% above its matched baseline, and positive in all four test years at 2x costs
(2023 +0.6%, 2024 +5.3%, 2025 +5.2%, 2026 +1.3%). No other cell passes. Stage 2 is therefore built for
B at 3 days only (declared below).

### What stage 1 says

1. **Stronger signal does not reliably mean better trade.** The premise needs net return to rise with
   conviction in both periods. Only A at 3 days does (discovery +1.9% / +2.8% / +3.2% across the three
   buckets, test +0.9% / +1.2% / +1.8%), and there the median trade loses money in the test period: the
   mean is carried by a few large winners, with day-clustered t-statistics at 2x costs between −1.2 and 2.1
   across buckets and periods. In the discovery years B's strongest bucket is its worst at 1 and 3 days
   (B 3d: +1.3%, −0.4%, −1.2% at 1x costs), and C's strongest is below its middle bucket at 3 days; for D the
   ordering flips between periods.
2. **B at 3 days looks like a bet on the whole market bouncing, not a coin pick.** Its return over the
   market average is +0.02%: a coin crashing on heavy volume happens when many coins crash, and what is
   measured is mostly the market's rebound. In the discovery years the same bucket lost: −1.2% a trade over
   2018–2022 at 1x costs, and at 2x costs 2018 −5.0% and 2022 −7.4%, years when the rebound did not come.
   With 12 variants × 3 buckets × 2 periods, one row this good is not unlikely by chance.
3. **At 4 hours nothing is significant.** Some 4-hour buckets gross more than the 0.30% round trip (B: +0.84%
   per trade), but none has a positive day-clustered t-statistic at 2x costs.
4. **Negative funding is not a squeeze signal here.** Deeply negative funding preceded below-market returns
   at every horizon in the test years (−0.4% to −1.3% vs market).
5. **The walk-forward "top 10% of past signals" rule does not rescue anything.** It sharpens the test-period
   numbers for A and B at 3 days (B: +5.2% a trade, 74% hit rate, but 101 trades on only 31 days, t 1.69 at
   2x costs) and makes the discovery period worse (B 3d −2.2%, C 3d −3.3%). Picking the most extreme
   cases picks the most market-dependent ones.
6. **Events whose exit bar is missing were dropped** (a coin that stops trading inside the holding period).
   B in the discovery years loses 29 events between the 4-hour and 3-day horizon, which flatters it; the
   stage-2 sleeve does not drop them (it exits at the last available close).

### Post-hoc check (not declared, not a trial)

Strongest bucket split by BTC trend (BTC above its 30-day mean of 4-hour closes): B at 3 days made +3.4% a
trade at 2x costs with BTC down in the test years (t 2.05) but −2.9% with BTC down in the discovery years.
A at 3 days only worked with BTC up (test +2.4%, t 0.94). The regimes flip between periods, so no filter
suggested by this would be trustworthy without a fresh declared test.

## Declaration, stage 2 (written before running)

One sleeve, **trial 81** (the 12 stage-1 variants are trials 69–80). Runner: `short_term_sleeve.py`.

- **Signal:** B as declared (4-hour `z ≤ −4` and `V ≥ 3·Vmed`, member at the previous day's close).
- **Trade:** buy at the next bar's open, sell at the close of the 18th bar (3 days). If the coin has no bar
  at that time (stopped trading or a gap), sell at its last available close at or before it. No stops.
- **Pool:** a separate pool split into 5 slots. A new trade gets 1/5 of the pool's equity at the previous
  bar's close, capped at the cash available; one position per coin (a new signal on a held coin is
  ignored); on a bar with more signals than free slots, highest conviction first; the rest are skipped.
  Idle cash earns nothing.
- **Costs:** 0.15% per side (fee + slippage); stress 0.30% per side. **Late fill:** everything one bar later
  (buy at the open of bar t+2, sell at the close of bar t+19).
- **Period:** pool from 2018-01-01 to 2026-12-01; daily equity = the pool at each daily close (00:00 UTC).
- **Combined account** (as [short_trend.md](short_trend.md)): `(1 − p) × trend walk-forward equity +
  p × pool equity`, both starting at 1 on the walk-forward start (2020-03-04), no transfers, to 2026-12-01.
  Pool size `p` = 10%, 20%, 30% is a reporting axis, not a variant. Control row: the pool held as cash.
- **Bar** (the repo's): at p = 20%, combined walk-forward Sharpe at least about 0.05 above the trend method
  alone, worst drawdown no more than 2 points deeper, still above the trend method at 2x costs and with
  the late fill, and the gain not carried by one year. Trades per year are reported (every sale is taxed).

## Results, stage 2 (appended after running)

Runner: [short_term_sleeve.py](short_term_sleeve.py); raw output [short-term-sleeve.json](short-term-sleeve.json).
Trend method alone, walk-forward 2020-03-04 to 2026-12-01: 18.2% a year, Sharpe 1.39, worst drawdown 12.4%.

### Verdict: rejected. The sleeve makes the account worse at every pool size.

Combined account, walk-forward window (growth a year / Sharpe / worst drawdown):

| Pool size | Sleeve, base costs | Sleeve, 2x costs | Sleeve, one bar late | Pool held as cash |
|---|---|---|---|---|
| 10% | 17.2% / 1.35 / 16.0% | 17.0% / 1.33 / 16.0% | 17.1% / 1.34 / 14.7% | 17.0% / 1.38 / 11.8% |
| 20% | 16.2% / 1.26 / 19.8% | 15.8% / 1.24 / 19.8% | 16.0% / 1.25 / 17.2% | 15.7% / 1.37 / 11.1% |
| 30% | 15.1% / 1.15 / 23.8% | 14.6% / 1.11 / 23.8% | 14.8% / 1.13 / 19.9% | 14.3% / 1.35 / 10.3% |

At 20% the Sharpe ratio falls from 1.39 to 1.26 (the bar asked for +0.05) and the worst drawdown deepens
from 12.4% to 19.8% (the bar allowed 2 points). It fails every part of the bar.

The sleeve on its own, 2018-01-01 to 2026-12-01, base costs: 1.2% a year, Sharpe 0.19, **worst drawdown
66.7%**, 452 trades (28–64 a year), mean trade +0.44%, median −0.06%, hit rate 49%; 168 signals were
skipped because all five slots were full.

| Year | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|---|---|
| Sleeve (base costs) | −21.0% | −3.6% | −6.2% | +72.3% | −62.0% | −4.1% | +45.9% | +55.2% | +9.7% |
| Sleeve (2x costs) | −22.3% | −7.3% | −9.7% | +67.2% | −63.0% | −7.4% | +41.4% | +51.0% | +6.7% |
| Combined, 20% pool | | | +16.6% | +58.4% | −12.4% | +14.7% | +26.9% | +9.2% | +6.8% |
| Trend method alone | | | +23.0% | +55.8% | −2.2% | +16.2% | +25.7% | +5.7% | +6.5% |

- **It earns in rebounds and loses in real bear markets.** 2021, 2024 and 2025 were very good; 2018 and
  2022 lost most of the pool. The worst single trade was LUNA bought on 9 May 2022 (−99.9%, a fifth of the
  pool): the signal "this coin just crashed on huge volume" cannot tell a capitulation from a collapse.
  2022 would still have been about −50% without it.
- **It does not fill the trend method's flat years.** 2025 and 2026 were up for the sleeve, but 2022 (the
  trend method's only losing year) was its worst, and in 2023 it lost while the trend method made 16%.
- **Stage 1 flattered it.** The event study averaged trades; the sleeve has to hold real money through
  crowded crash days (up to five at once, on the same day) and cannot skip the coins that never recover.

### Overall conclusion

Short-term trading taken only on strong signals does not help this bot. Of four signal families at three
holding periods, none showed net returns that reliably rise with signal strength in both the discovery and
the test years. The one cell that passed the declared stage-1 gate (3-day capitulation bounce) is a bet on
the whole market rebounding after a crash; as a sleeve it lost 62% in 2022, and adding it at any pool size
lowered the account's Sharpe ratio and deepened its drawdown.

This branch changes nothing under `cryptobot/`, `model.json`, `config.json` or `research/trials.jsonl`, and
the freeze is untouched. Trials used: 12 stage-1 variants plus 1 sleeve, so `research.prior_trials` would go
from 68 to **81** if recorded (in `cryptobot/config.py`; left to the owner, as that edit lands on main).

Not tried, and why: 1-hour or faster candles (not downloaded; nothing at 4 hours suggests a faster edge
that survives 0.30% round-trip costs, and faster trading only raises the cost share), order-book or
trade-flow signals (no history available), shorting (spot only, as the bot), and the BTC-trend filter on
the bounce (post-hoc; its effect flips between periods).

---

# Part 2: 1-hour candles, then 15-minute if 1-hour does better (declared before running)

**Question:** does seeing the market at a finer grain make these trades work? Two ways it could: the
entry comes sooner after the move (a 4-hour bar is seen up to 4 hours late), and holds shorter than 4
hours become possible.

### Data

1-hour (then, if reached, 15-minute) Binance spot candles of the same 79 coins, downloaded with
[fetch_bars.py](fetch_bars.py) from the same public endpoint the bot uses (`/api/v3/klines`) into the main
checkout's `data/intraday_1h/` (`intraday_15m/`), gitignored. Nothing on or after 2026-12-02.

### What changes, and what does not

Same runner (`short_term_sim.py 1h`, `short_term_sim.py 15m`), same universe rule, fills, costs (0.30%
round trip, stress 0.60%), periods, matched baseline and walk-forward top-10% rule as part 1.

- Windows scale with the bar: σ, `Vmed` and β over the previous 30 days of bars (720 at 1 hour, 2880 at 15
  minutes), at least 20 days.
- Thresholds and buckets are **unchanged, in units of the bar's own σ**: A `z ≥ 2` and `V ≥ 3·Vmed`; B
  `z ≤ −2` and `V ≥ 3·Vmed`; C BTC `z ≥ 2` and shortfall ≥ 1; buckets as in part 1.
- **D (negative funding) is dropped:** funding is paid every 8 hours whatever the candle size, so a finer
  bar adds nothing to it, and it lost at every horizon in part 1.
- Holding periods: at 1 hour 1h, 4h, 1d, 3d; at 15 minutes 15m, 1h, 4h, 1d.

Trials: 3 signals × 4 holds = 12 at 1 hour (trials 82–93) and, if run, 12 at 15 minutes (94–105).

### Gate (tightened, using what part 1 showed; every condition on the strongest bucket in the test years)

1. Mean net return per trade **and** per-day mean net return both above 0 at 2x costs.
2. Day-clustered t-statistic above 2 **at 2x costs** (part 1 left this ambiguous; it is fixed here).
3. It must pick coins, not only time the market: return above the market average > 0 with a
   day-clustered t-statistic above 1.
4. Per-day mean net return of the same bucket in the discovery years (2018–2022) above 0 at 1x costs.
5. Positive at 2x costs in at least 3 of the 4 test years.

A cell that passes goes to a sleeve test as in part 1, stage 2 (same pool rules and bar, with holds and
fills in the new bar size), declared before it is run.

### When to go down to 15 minutes

Only if 1 hour does better than 4 hours, meaning either (a) any 1-hour cell passes the gate, or (b) on the
9 cells both bar sizes share (A, B, C × hold 4h, 1d, 3d), the 1-hour version's strongest bucket has a higher
per-day mean net return at 2x costs in the test years than the 4-hour version in at least 6 of the 9.
Otherwise part 2 stops at 1 hour.

## Results, part 2: 1-hour candles (appended after running)

Data: 1-hour candles for all 79 coins (256 MB, `data/intraday_1h/`, coverage matching the 4-hour files).
Raw output [short-term-1h.json](short-term-1h.json); gate and comparison
[short-term-1h-decision.json](short-term-1h-decision.json) from
[short_term_compare.py](short_term_compare.py). The 4-hour run reproduces part 1 exactly with the
bar-size option added.

### Verdict: no 1-hour cell passes the gate, and 1 hour is not better than 4 hours. 15 minutes was not run.

Strongest bucket, test years 2023 to 2026-12-01 (A and B: |z| ≥ 4; C: shortfall ≥ 3σ). "Per day" is the
mean of daily means at 2x costs; "t (2x)" and "t vs mkt" are day-clustered; "disc." is the per-day mean
net return of the same bucket in 2018–2022 at 1x costs; "years" counts test years positive at 2x costs.

| Signal | Hold | Trades | Days | Net | Net, 2x | Per day, 2x | Median net | Hit rate | vs market | t (2x) | t vs mkt | Disc. | Years |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 1h | 1373 | 486 | −0.26% | −0.56% | −0.68% | −0.44% | 38% | −0.02% | −9.83 | −1.07 | −0.51% | 0 |
| B | 1h | 1430 | 358 | −0.25% | −0.55% | −0.38% | −0.03% | 49% | +0.02% | −5.49 | +0.55 | +0.20% | 0 |
| C | 1h | 158 | 58 | +0.23% | −0.07% | −0.08% | −0.06% | 48% | +0.21% | −0.39 | +2.48 | −0.28% | 1 |
| A | 4h | 1373 | 486 | −0.11% | −0.41% | −0.74% | −0.44% | 41% | −0.00% | −7.32 | −1.17 | −0.77% | 1 |
| B | 4h | 1430 | 358 | −0.02% | −0.32% | −0.26% | +0.06% | 52% | +0.03% | −2.46 | −0.15 | +0.70% | 1 |
| C | 4h | 158 | 58 | +0.29% | −0.01% | −0.54% | +0.06% | 52% | +0.09% | −1.80 | +0.30 | +1.10% | 1 |
| A | 1d | 1372 | 485 | +0.25% | −0.05% | −0.77% | −0.65% | 44% | +0.04% | −3.34 | −0.55 | −0.15% | 1 |
| B | 1d | 1430 | 358 | +1.08% | +0.78% | +0.33% | +0.51% | 55% | +0.07% | +1.37 | −0.80 | +1.21% | 4 |
| C | 1d | 158 | 58 | −0.09% | −0.39% | −0.05% | −1.01% | 40% | +0.16% | −0.05 | +0.96 | +0.32% | 2 |
| A | 3d | 1371 | 485 | +1.43% | +1.13% | −0.39% | −0.37% | 48% | +0.16% | −1.08 | −0.98 | +0.83% | 3 |
| B | 3d | 1430 | 358 | +2.10% | +1.80% | +0.69% | +0.91% | 58% | +0.10% | +1.87 | −1.36 | +1.43% | 4 |
| C | 3d | 158 | 58 | +2.79% | +2.49% | +2.46% | −0.17% | 49% | +1.24% | +1.91 | +1.55 | +2.52% | 3 |

**Did 1 hour do better than 4 hours?** On the 9 shared cells (per-day mean net return of the strongest
bucket, test years) the 1-hour version was better in 4 (B 4h by a rounding margin, A 1d, B 1d, C 3d) and
worse in 5. The declared rule needed 6 of 9 or a passing cell, so part 2 stops at 1 hour.

### What the 1-hour data says

1. **Shorter holds are worse, not better.** Every hold under one day loses after costs at 1 hour, most
   with strongly negative t-statistics (A at 1 hour: −0.56% a trade at 2x costs, t −9.8). Moves big enough
   to trigger in one hour partly reverse within the next few hours, and 0.30% a round trip is larger than
   anything left.
2. **Entering sooner did not improve the bounce.** B at 3 days, the part 1 candidate, is weaker on 1-hour
   bars (per day +0.69% at 2x costs against +1.25% on 4-hour bars) and still only times the market: its
   return over the market average has t −1.36.
3. **The closest call is C at 3 days (BTC-led catch-up).** It is the only signal so far where the return
   rises with conviction in both periods (per day, 1x costs: discovery −0.17%, +1.01%, +2.52% across the
   three buckets; test −0.18%, +0.75%, +2.76%) and that beats the market average (+1.24% a trade, t 1.55).
   It fails one condition: t at 2x costs is 1.91, not above 2. Reasons not to stretch the rule for it: the
   median trade loses (−0.17%), so a few large winners carry it; 158 trades on only 58 days in four
   years; 2022 −9.1% and 2025 −2.4% a trade at 2x costs; and in a split by BTC trend (post-hoc, as in
   part 1) it made +4.8% a trade with BTC up but −5.0% with BTC down in the test years. With 24 cells now
   measured on finer bars, one near-miss like this is expected by chance.

### Overall, after part 2

Finer candles do not make selective short-term trading work for this bot. 1 hour was no better than
4 hours, so going down to 15 minutes, where costs weigh even more on each trade, was not justified by the
declared rule and was not run.

Trials: 12 in part 1, 1 sleeve, 12 at 1 hour, so `research.prior_trials` would go from 68 to **93** if
recorded (left to the owner; this branch changes nothing under `cryptobot/`).

If anything is worth a fresh test, it is C at 3 days on 1-hour bars, unchanged, judged only on data after
the freeze (2026-12-02 onward) once a few months have accrued, as a sleeve with the part 1 stage 2 rules.
It should not be tuned (for example with a BTC filter) on the data already used here.

---

# Part 3: 15-minute candles (run at the owner's request)

The declared rule above said to stop at 1 hour. On 4 December the owner asked for 15-minute candles anyway
("short term only works on shorter term"). Nothing else changes: signals, thresholds, windows (30 days =
2880 bars), holds (15m, 1h, 4h, 1d), costs and the tightened part 2 gate are exactly as declared in part 2,
before any 1-hour result was seen. Trials 94–105. The comparison is made against both the 4-hour and the
1-hour results on the holds they share.

## Results, part 3: 15-minute candles (appended after running)

Data: 15-minute candles for all 79 coins (1.0 GB, `data/intraday_15m/`, coverage matching the 1-hour
files). Raw output [short-term-15m.json](short-term-15m.json); gate and comparisons
[short-term-15m-decision.json](short-term-15m-decision.json) (against 4 hours) and
[short-term-15m-vs-1h.json](short-term-15m-vs-1h.json). (A first run failed before producing anything:
pandas reads "15m" as 15 month-ends; the runner now converts it to "15min".)

### Verdict: no 15-minute cell passes the gate. Shorter is worse, not better.

Strongest bucket, test years 2023 to 2026-12-01, columns as in part 2 ("Gross" before costs).

| Signal | Hold | Trades | Days | Gross | Net, 2x | Per day, 2x | Median net | Hit rate | vs market | t (2x) | t vs mkt | Disc. | Years |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 15m | 5242 | 933 | +0.02% | −0.58% | −0.69% | −0.38% | 32% | −0.02% | −32.35 | −4.14 | −0.25% | 0 |
| B | 15m | 5221 | 791 | +0.11% | −0.49% | −0.47% | −0.13% | 43% | +0.01% | −21.59 | +1.30 | −0.08% | 0 |
| C | 15m | 598 | 156 | −0.09% | −0.69% | −0.59% | −0.33% | 35% | −0.03% | −7.39 | +0.33 | −0.21% | 0 |
| A | 1h | 5242 | 933 | +0.08% | −0.52% | −0.78% | −0.36% | 39% | −0.01% | −20.53 | −4.37 | −0.30% | 0 |
| B | 1h | 5221 | 791 | +0.25% | −0.35% | −0.34% | −0.07% | 48% | −0.01% | −9.56 | −0.32 | +0.19% | 0 |
| C | 1h | 598 | 156 | +0.16% | −0.44% | −0.55% | −0.20% | 42% | +0.03% | −4.19 | +0.67 | −0.20% | 0 |
| A | 4h | 5242 | 933 | +0.18% | −0.41% | −0.84% | −0.30% | 43% | +0.02% | −14.18 | −3.29 | −0.51% | 0 |
| B | 4h | 5220 | 790 | +0.37% | −0.23% | −0.18% | +0.07% | 52% | −0.02% | −2.85 | −1.37 | +0.55% | 1 |
| C | 4h | 598 | 156 | +0.46% | −0.14% | −0.52% | −0.11% | 49% | −0.00% | −2.58 | −0.51 | −0.01% | 2 |
| A | 1d | 5240 | 932 | +0.85% | +0.25% | −0.89% | −0.21% | 48% | +0.09% | −6.74 | −1.50 | −0.24% | 1 |
| B | 1d | 5220 | 790 | +1.23% | +0.63% | +0.29% | +0.27% | 53% | −0.02% | +2.11 | −1.37 | +1.19% | 4 |
| C | 1d | 598 | 156 | +1.33% | +0.73% | +0.02% | +0.06% | 50% | −0.09% | +0.05 | −0.67 | −0.48% | 3 |

Against the 1-hour results on the 9 shared holds (1h, 4h, 1d), 15 minutes was better in 4 and worse in 5;
against 4 hours on the 6 shared holds (4h, 1d), better in 2.

### What the 15-minute data says

1. **The very short trades lose clearly, and the cause is costs.** Every hold of 4 hours or less loses
   after costs, with t-statistics far below zero (A at 15 minutes: t −32). The signals are not useless
   before costs: for B held 15 minutes, gross return rises with conviction (+0.02%, +0.06%, +0.11% across
   the three buckets; +0.18% for the walk-forward top 10%). But the round trip costs 0.30%, and even the
   most selective bucket earns well under that. Breaking even would need a round trip below about 0.1%
   (roughly maker-only fills at a high fee tier with no slippage), far from this bot's market orders at
   the standard tier.
2. **The one row that clears most of the gate is the same market rebound again.** B on 15-minute bars held
   1 day passes four of five conditions (+0.29% a trade per day at 2x costs, t 2.11, positive in all four
   test years, positive in 2018–2022), but not "picks coins": its return over the market average is
   −0.02% (t −1.37). It is the crash-rebound effect that the part 1 sleeve turned into a 62% loss in 2022,
   and its test-year results are thin (2023 +0.0%, 2025 +0.2%, 2026 +0.1% a trade at 2x costs).
3. **The near-miss from 1 hour does not carry over.** C (BTC-led catch-up) at 15 minutes is negative or flat
   at every hold, and the strongest bucket is worse than the middle one.

### Overall, after part 3

Across 4-hour, 1-hour and 15-minute candles (36 signal-and-hold combinations, plus one sleeve), no
short-term trade taken only on strong signals passes. The idea that short-term trading works best at the
shortest horizons is contradicted by this data: the shorter the hold, the more surely costs eat the edge,
even though the strongest signals do predict the direction slightly over 15 minutes. Nothing was found
that would improve the bot, and nothing under `cryptobot/` was changed.

Trials: 12 (4h) + 1 (sleeve) + 12 (1h) + 12 (15m) = 37, so `research.prior_trials` would go from 68 to
**105** if recorded (left to the owner). The one candidate named after part 2 (C at 3 days on 1-hour bars,
to be judged only on post-freeze data) stands as it was; part 3 adds nothing for or against it, since
15-minute bars were not tested with a 3-day hold.

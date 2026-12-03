# Short trend-following in bear markets (research only)

**Date:** 3 December 2026
**Status:** measured – not worth building (verdict at the end)

This file is written in two steps. The declaration below was committed to disk before any simulation was
run; the results and verdict are appended after.

## Declaration (written before running)

### Idea

When the bot's BTC market filter is off, hold a volatility-targeted SHORT in USDT-M perpetual futures in a
separate, isolated pool beside the spot trend method. Research only: not wired into `Engine`, the
backtester or the live trader, because a short breaks the "spot only, long only, cannot go below zero"
guarantee.

### Variants (research trials) – at most 4, three declared

All use the bot's own `regime` (from `compute_signals`, BTC above its 50/100/150/200-day averages; values
0, 0.25, 0.5, 0.75, 1), known at the close of day t, traded at the futures open of day t+1. `vol` is the
30-day realised volatility of the coin's spot daily returns (the bot's `vol_window`), annualised.

| # | Name | Short weight (share of pool equity, as notional) |
|---|---|---|
| A | BTC, ensemble-scaled (primary) | `(1 − regime) × min(1, 0.40 / vol_BTC)` |
| B | BTC, only when fully bearish | `1[regime = 0] × min(1, 0.40 / vol_BTC)` |
| C | BTC + ETH, ensemble-scaled | per coin `0.5 × (1 − regime) × min(1, 0.40 / vol_coin)` |

Variant A is the pre-declared headline. Fixed up front and not tuned afterwards: target pool volatility
40% a year, cap 1x notional per pool, rebalance band 25% (a position is resized only if it is more than
25% off its target, or the target is zero, as in the bot).

**Reporting axes, not variants** (applied to every variant): pool size 10%, 20%, 30% of capital; costs
1x and 2x; and a "pool held as cash" row (spot method on (1 − p) of capital, the rest idle) to separate the
short's contribution from simple dilution.

### Model

- **Data:** Binance USDT-M daily futures candles (`/fapi/v1/klines`), daily mark-price candles
  (`/fapi/v1/markPriceKlines`) and funding history (`/fapi/v1/fundingRate`) for BTCUSDT and ETHUSDT,
  downloaded to `data/futures_short/` (not committed). Regime and volatility from the bot's spot panel.
- **Accounting:** units and cash. Pool equity = cash (margin balance) + unrealised P&L of the short at the
  futures close. P&L from futures open/close only, never from the futures high/low (futures candles have
  spikes that never traded on spot, e.g. ETH at 323 on 13 March 2020).
- **Daily order, day t:** (1) funding prints in `(open_t−1, open_t]` are applied to the units held before
  today's trade (the 00:00 print belongs to the position held overnight); shorts receive `rate × notional`
  when the rate is positive and pay when negative; notional uses the futures close of the previous day for
  the 00:00 print and the futures open/close of the day for the 08:00/16:00 prints (approximation: the daily
  candle, not the exact mark price at the print); (2) rebalance at the futures open to the weight decided at
  close t−1, paying costs on traded notional; (3) liquidation check at the day's **mark-price high** against
  the post-rebalance position; (4) mark to the futures close.
- **Costs:** base case 0.15% per side (the bot's fee 0.1% + slippage 0.05%). This is conservative: Binance
  USDT-M taker fees are about 0.05% at the lowest tier, so a realistic figure is about 0.10%. Stress case
  2x = 0.30% per side.
- **Margin model:** isolated pool, all of the pool's equity is margin. Maintenance margin 2.5% of notional
  (as in the funding study; Binance's tier-1 BTC rate is lower, about 0.4%, so this is conservative).
  Liquidated if equity at the mark high ≤ 2.5% × notional at the mark high. On liquidation the pool's equity
  is set to **zero** and the pool stays dead (nothing refilled) – conservative: the exchange keeps any
  remainder as a liquidation fee.
- **"Would have needed more margin":** a day on which, at the mark high, equity falls below 50% of the
  short's notional (effective leverage above 2x). At 1x or less with daily marking a liquidation needs
  roughly +95% in a day, so this softer threshold is the meaningful one. Also reported: the lowest
  equity/notional ratio at any mark high.
- **Combined account:** `(1 − p) × spot walk-forward equity + p × pool equity`, both starting at 1 on
  2020-03-04. Headline: **no transfers** between the two (the pool is isolated and is never topped up).
  Secondary: transfers once a year on 1 January back to the p / (1 − p) split.
- **Metrics:** the bot's own `compute_metrics` and `yearly_returns`. Headline period: the walk-forward
  period 2020-03-04 → 2026-12-02.
- **Whiplash:** pool P&L in 2023 H1 and in 2025, split into price, funding and costs, with the number of
  entries (flat → short) and trades.
- **Worst day:** worst close-to-close pool return and worst intraday drop to the mark high.
- **Sanity checks:** reproduced baseline must match 18.2% / 1.39 / 12.4%; an always-1x-short run with zero
  costs and zero funding must track the inverse of daily-rebalanced futures; futures dates must align 1:1
  with the panel dates.

## Results

**Variants run: 3** (A, B, C as declared; nothing else was tried). Each was run at 1x and 2x costs; pool
sizes, transfer rule and the cash row are reporting axes on the same three runs. Raw numbers:
`short_trend.json`. Reproduce with `python research/experiments/short_trend_sim.py` (after `--fetch`).

Sanity checks passed: the reproduced baseline is 18.2% a year, Sharpe 1.39, worst drawdown 12.4%, with
the year table above; an always-1x-short run with no costs or funding matches the analytic inverse of BTC
futures re-sized at each open to within 3e-15; futures data cover every day of the walk-forward window, and
mark-price candles are present on all of them, so the spot-high fallback was never used. Dates align: the
same-day futures close differs from the spot close by a median 0.05% (max 0.7% BTC, 1.0% ETH), against a
median 1.4–1.9% if shifted by one day.

The script depends on the shared evaluation harness ([harness.py](harness.py), in this folder) for the
spot panel and the trend method's walk-forward equity.

### 1. The short pool on its own (2020-03-04 → 2026-12-02)

| Variant | Growth per year | Volatility | Sharpe | Worst drawdown | Same, 2x costs: growth / Sharpe / drawdown |
|---|---|---|---|---|---|
| A: BTC, scaled by `1 − regime` | −1.1% | 26.0% | 0.08 | 55.3% | −2.8% / 0.02 / 59.5% |
| B: BTC, only when `regime = 0` | −0.1% | 23.0% | 0.11 | 47.0% | −1.9% / 0.03 / 51.7% |
| C: BTC + ETH, scaled | +0.8% | 25.0% | 0.16 | 44.2% | −0.7% / 0.09 / 48.9% |

Sharpe ratios of 0.08–0.16 over 6.75 years correspond to t-statistics of about 0.2–0.4: no edge that can
be told apart from zero. No variant regained its mid-March 2020 peak, so each pool was under water for
almost the whole period.

### 2. Year by year: does it fill the trend method's weak years?

Pool returns, base costs. 2020 starts on 4 March and 2026 ends on 2 December.

| Year | Trend method (walk-forward) | BTC buy and hold | A | B | C |
|---|---|---|---|---|---|
| 2020 | +23.0% | +230.5% | −3.3% | +11.3% | −5.6% |
| 2021 | +55.8% | +59.8% | −16.1% | −13.9% | −16.4% |
| **2022** | **−2.2%** | **−64.2%** | **+44.2%** | **+8.8%** | **+37.6%** |
| 2023 | +16.2% | +155.6% | −22.1% | −6.0% | −18.3% |
| 2024 | +25.7% | +121.3% | −21.6% | −17.3% | −12.1% |
| **2025** | **+5.7%** | **−6.3%** | **−3.1%** | **−3.8%** | **+5.0%** |
| **2026** | **+6.5%** | **−32.8%** | **+34.0%** | **+27.3%** | **+29.3%** |

It fills 2022 and 2026 (the two real bear markets). 2025 is mixed: C made +5.0%, A and B lost 3–4%. It
gives the gains
back in 2021, 2023 and 2024, when the market filter switched partly off during corrections inside bull
markets and the short was caught by the recovery. Variant B (short only when all four averages agree)
avoids most of that whiplash but enters and leaves 12 times in 2022 and keeps only +8.8% of that year.

### 3. Combined account vs baseline (walk-forward period, no transfers between the two)

"Cash" = the same share of capital left idle at 0%, to separate the short's effect from plain dilution.

| Account | 10% pool: growth / Sharpe / drawdown | 20% pool | 30% pool |
|---|---|---|---|
| Baseline (no pool) | 18.2% / 1.39 / 12.4% | – | – |
| Pool held as cash | 16.9% / 1.38 / 11.8% | 15.6% / 1.37 / 11.1% | 14.3% / 1.35 / 10.3% |
| + A | 16.9% / 1.37 / 12.4% | 15.6% / 1.31 / 12.6% | 14.1% / 1.22 / 13.0% |
| + B | 16.9% / 1.37 / 12.1% | 15.6% / 1.32 / 12.3% | 14.2% / 1.24 / 12.6% |
| + C | 17.0% / 1.37 / 12.1% | 15.7% / 1.33 / 11.9% | 14.4% / 1.25 / 11.8% |
| + A, 2x costs | 16.8% / 1.36 / 12.4% | 15.4% / 1.30 / 12.6% | 13.9% / 1.20 / 13.1% |
| + B, 2x costs | 16.9% / 1.37 / 12.1% | 15.5% / 1.31 / 12.4% | 14.0% / 1.22 / 12.7% |
| + C, 2x costs | 16.9% / 1.37 / 12.2% | 15.6% / 1.32 / 12.0% | 14.2% / 1.23 / 12.0% |
| + A, money moved back to the split each 1 January | 16.8% / 1.39 / 12.6% | 15.3% / 1.29 / 13.3% | 13.7% / 1.13 / 14.1% |
| + C, money moved back each 1 January | 16.9% / 1.40 / 12.0% | 15.6% / 1.32 / 11.8% | 14.1% / 1.17 / 13.8% |

Every combination is below the baseline on growth and Sharpe. Against the honest comparison (the same money
held as cash) the short adds at most 0.1 percentage point a year, lowers the Sharpe ratio everywhere except
the 10% pool with yearly transfers, where it is within 0.02 of the cash row (1.36–1.40 vs 1.38), and deepens the worst drawdown in every
cell. Moving
money back to the split each year (topping the pool up after its bull-market losses) makes it worse at
20–30%.

Combined, year by year, 20% pool, base costs:

| Year | Baseline | 20% as cash | + A | + C | + A, yearly transfers |
|---|---|---|---|---|---|
| 2020 | +23.0% | +18.4% | +17.8% | +17.3% | +17.8% |
| 2021 | +55.8% | +46.4% | +44.0% | +44.2% | +41.4% |
| 2022 | −2.2% | −1.9% | +2.3% | +1.5% | +7.1% |
| 2023 | +16.2% | +14.3% | +11.0% | +11.8% | +8.5% |
| 2024 | +25.7% | +23.1% | +21.2% | +22.2% | +16.2% |
| 2025 | +5.7% | +5.2% | +5.2% | +5.7% | +4.0% |
| 2026 | +6.5% | +6.0% | +8.0% | +8.0% | +12.0% |

The pool does turn 2022 and 2026 into better years, but the price is paid in 2021, 2023 and 2024.

### 4. Risk of the pool

| | A | B | C |
|---|---|---|---|
| Liquidations | 0 | 0 | 0 |
| Days that would have needed more margin (equity < 50% of notional at the mark high) | 0 | 0 | 0 |
| Lowest equity / notional at any mark high | 0.82 | 0.82 | 0.78 |
| Worst day, close to close | −9.7% (4 Feb 2022) | −9.7% (4 Feb 2022) | −9.3% (19 Aug 2026) |
| Worst intraday drop to the mark high | −10.6% (28 Feb 2022) | −10.0% (4 Feb 2022) | −11.2% (19 Aug 2026) |
| Share of days short / average size when short | 58% / 0.54x | 29% / 0.68x | 58% / 0.48x |
| Entries / trades | 42 / 303 | 49 / 122 | 84 / 618 |
| Funding received / costs paid (share of starting pool, whole period) | +7.0% / −9.7% | +3.4% / −10.7% | +6.0% / −9.1% |

At 1x or less, marked daily, liquidation was never close: the highest effective leverage reached was about
1.3x, and liquidation would have needed a rise of roughly 95% within a day. The real risk is not
liquidation but slow bleeding: a 44–55% drawdown of the pool, about four times the trend method's.
Funding received roughly paid for the trading costs, not more.

### 5. Whiplash in sideways markets (pool, base costs)

| Window | Variant | Return | Price | Funding | Costs | Entries / trades | Days short |
|---|---|---|---|---|---|---|---|
| 2023 H1 | A | −17.6% | −17.3% | +0.4% | −0.8% | 3 / 21 | 38% |
| 2023 H1 | B | −1.9% | −1.9% | +0.1% | −0.2% | 0 / 1 | 2% |
| 2023 H1 | C | −17.1% | −16.7% | +0.4% | −0.8% | 6 / 44 | 38% |
| 2025 | A | −3.1% | −1.9% | +1.4% | −2.6% | 9 / 72 | 56% |
| 2025 | B | −3.8% | −2.4% | +0.8% | −2.2% | 11 / 25 | 25% |
| 2025 | C | +5.0% | +6.1% | +1.1% | −2.2% | 18 / 143 | 56% |
| 2022 (reference) | A | +44.2% | +43.0% | +2.8% | −1.7% | 0 / 40 | 100% |

(Price, funding and costs are shares of the pool at the start of the window; they do not add exactly to the
return because of compounding within the window.) The 2023 H1 loss is not costs: the scaled short was on
while BTC recovered from its late-2022 low. 2025 was mostly a cost problem: 9–18 entries in one year.

## Verdict: not worth it

1. **No net improvement.** Over the walk-forward period the short pool earned about zero (−1.1% to +0.8% a
   year, Sharpe 0.08–0.16, not distinguishable from zero) with a 44–55% drawdown. Added to the trend method it
   is no better than leaving the same money in cash, and worse than the baseline at every size. With 2x costs
   it loses money in all three variants.
2. **It fills the right years, and gives it back.** The scaled variants (A, C) made +29% to +44% in 2022
   and 2026, but lost 12% to 22% in each of 2021, 2023 and 2024, because the same market filter that keeps
   the spot method out of corrections puts the short into them, and corrections in bull markets end with
   sharp recoveries. The stricter variant B loses less in those years (−6% to −17%) but keeps only +8.8% of
   2022. 2025 is mixed (C +5.0%, A and B −3% to −4%).
   The short's own contribution is the gap between the combined account and the "pool held as cash" row:
   at most +0.1 percentage point a year, with a lower Sharpe ratio and a deeper drawdown.
3. **The guarantee is not worth giving up for this.** The pool's losses never came near zero in this history
   (no liquidations, effective leverage at most 1.3x), but "cannot go below zero" becomes "the pool can lose
   everything in it": a rise of about 95% in a day, an exchange failure or a forced position reduction, none
   of which is in the sample. That trades a structural property for an empirical one, for no gain.
4. **Cost of building it.** A futures connector, a margin and liquidation model in the backtester, funding in
   the audit, and none of it testable without a futures account. In the EEA, retail access to crypto
   perpetuals is restricted (perpetuals are derivatives, regulated under MiFID II rather than MiCA, and
   large exchanges have limited them for retail users in several EEA countries; not re-verified for this
   note), so whether a Danish private account could trade them at all would have to be checked first.

The result rhymes with the funding study: the derivatives side does not give the trend method a free
complement. Here it pays in bear years and charges it back in bull-market corrections. If the goal is a
smoother account in bear years, holding part of the capital in cash gives the same growth with a better
Sharpe ratio (or one within 0.02 of it) and a smaller drawdown, with no derivatives.

## Limits of the measurement

- Simplified daily simulation written for this question, not part of the bot's backtester.
- One exchange (Binance USDT-M), two coins, about 6.75 years with two real bear phases (2022 and 2026).
  A long grinding bear like 2018 could look better; it is not in the futures data.
- Funding notional uses the daily candle (previous close for the 00:00 print, the day's open/close midpoint
  for the others), not the exact mark price at each print.
- Liquidation checked once a day against the mark-price high; for C both coins are assumed to hit their
  highs at the same moment (conservative). The 2.5% maintenance margin and the "pool goes to zero on
  liquidation" rule are assumptions, not exchange quotes.
- Costs of 0.15% per side are above real futures taker fees (about 0.05% plus slippage), so the base case is
  conservative; but even before costs and funding the pool's price P&L over the period was small (−4.5% for
  A, +6.6% for B, +8.9% for C, as shares of the starting pool).
- Exchange failure, withdrawal freezes, auto-deleveraging and margin-currency (USDT) risk are not modelled.
- Counts as **3 research trials** for the trial log (not added to `research/trials.jsonl` here).

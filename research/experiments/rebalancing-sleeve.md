# Experiment: threshold rebalancing sleeve (BTC/ETH/cash) next to the trend method

**Date:** 3 December 2026
**Verdict:** **not helpful. Do not adopt.** 4 variants run (all four that were declared).
**Raw harness output:** [rebalancing-sleeve.json](rebalancing-sleeve.json)

## Variants declared before running (4, the maximum)

Common to all: sleeve coins BTC and ETH; sleeve risk budget `sleeve_vol` = 0.05 (target weight per coin =
0.025 / its 30-day volatility, set when bought and refreshed at each rebalance; about one trend slot's budget,
`target_vol / top_k` = 0.04); rebalance threshold 25% of target (same as `rebalance_band`, fixed, not tuned);
brake = the Bitcoin `regime` dial from `compute_signals`; the trend method keeps priority under
`max_weight` / `max_exposure`; the trailing stop does not apply to the sleeve's share.

| Variant | Capital sharing (`sleeve_mode`) | Brake (`sleeve_min_regime`) |
|---|---|---|
| V1 | add (on top of the trend weights) | 0.5 (BTC above at least 2 of its 4 regime averages) |
| V2 | add | 0.25 (sells out only when BTC is below all 4 averages) |
| V3 | topup (fill BTC/ETH up to target only where the trend method holds less) | 0.5 |
| V4 | topup | 0.25 |

Judged combined with the trend method, through the shared harness (walk-forward refit of `top_k` /
`trail_stop` with the sleeve switched on). The final fit picked top_k 5 / trail_stop 0.2 in every variant, as in
the baseline; the per-fold walk-forward picks vary a little (top_k 8 in the first one or two folds, trail 0.3
or 0.0 in some 2020–2024 folds), much like the baseline's own folds.

## How it is built

- `risk.sleeve` (default `False`) plus `sleeve_coins`, `sleeve_vol`, `sleeve_threshold`, `sleeve_min_regime`,
  `sleeve_mode` in `config.py` DEFAULTS. All logic is in `Engine.decide` (`_sleeve_targets`); `decide` gets a
  new optional `regime` argument, passed by both `backtest.py` and `trader.py`.
- **Sharing one account:** the Engine remembers which share of each coin's holding belongs to the sleeve
  (`sleeve_frac`, persisted in the trader's state). The trend method runs on the rest only, so it never sells
  the sleeve's coins, never puts a trailing stop or stop cooldown on them, and its keep-buffer is unaffected.
  When the trend method holds none of a coin, the whole holding is the sleeve's (no phantom dust positions).
- **Capital:** in practice both modes use only idle cash — the trend method is on average 12% invested, so
  `max_exposure` (90%) never binds; `max_weight` (25%) can bind in "add" mode, and then the sleeve gets less.
- **Brake:** below `sleeve_min_regime` the sleeve sells out; breaker and halt clear it as well.
- **Flag off:** the harness output is identical to `baseline.json`, and the raw arrays (walk-forward equity,
  daily returns of all 9 grid combinations, full-history equity and daily weights, 2x-cost and 1-day-late
  equity) are **byte-identical** to the unchanged code at commit 544a1c9.

## Results vs baseline (dynamic universe)

| Measure | Baseline | V1 add / 0.5 | V2 add / 0.25 | V3 topup / 0.5 | V4 topup / 0.25 |
|---|---|---|---|---|---|
| **WF CAGR** | 18.2% | 23.5% | 23.3% | 20.1% | 19.7% |
| **WF Sharpe** | **1.39** | **1.40** | **1.36** | **1.40** | **1.36** |
| WF volatility | 12.5% | 16.1% | 16.4% | 13.7% | 13.9% |
| **WF max drawdown** | 12.4% | 13.8% | 15.2% | 15.3% | 16.2% |
| WF longest without new high (days) | 731 | 452 | 729 | 731 | 827 |
| WF 2020 | +23.0% | +35.3% | +37.0% | +34.5% | +41.0% |
| WF 2021 | +55.8% | +59.2% | +60.3% | +55.2% | +54.7% |
| **WF 2022** | −2.2% | −3.5% | −6.9% | −3.5% | −6.8% |
| WF 2023 | +16.2% | +33.3% | +30.3% | +17.4% | +11.3% |
| WF 2024 | +25.7% | +37.5% | +36.7% | +34.8% | +35.8% |
| **WF 2025** | +5.7% | +4.1% | +6.2% | +3.6% | +3.5% |
| **WF 2026** (to 2 Dec) | +6.5% | +5.1% | +6.2% | +4.0% | +5.8% |
| Full CAGR / Sharpe | 16.3% / 1.32 | 21.3% / 1.32 | 21.4% / 1.31 | 17.8% / 1.32 | 16.8% / 1.24 |
| Full max drawdown | 12.3% | 16.6% | 15.2% | 14.7% | 15.7% |
| Full 2x costs CAGR / Sharpe | 14.4% / 1.19 | 20.8% / 1.29 | 20.1% / 1.24 | 15.0% / 1.15 | 14.8% / 1.12 |
| Full 1 day late CAGR / Sharpe | 18.2% / 1.39 | 23.1% / 1.38 | 22.4% / 1.33 | 17.7% / 1.27 | 17.5% / 1.24 |
| Orders (full) | 2136 | 2253 (+5%) | 2394 (+12%) | 2301 (+8%) | 2409 (+13%) |
| Turnover per year (full) | 7.55x | 8.47x | 8.98x | 7.47x | 7.80x |
| Fees (full, on 10,000 start) | 1481 | 2171 | 2298 | 1616 | 1594 |
| Average invested (full) | 12.3% | 17.5% | 18.7% | 14.7% | 15.6% |
| Breaker trips (full) | 1 | 5 | 6 | 2 | 3 |
| Breaker trips (full, 2x costs / 1 day late) | – | 5 / 4 | 6 / 5 | 4 / 4 | 4 / 4 |

### Sleeve diagnostics (full history, fitted params)

Sleeve P&L is approximate and before costs: the weight held before each decision times the overnight move
(close to next open), plus the weight after the decision times the next day's open-to-close move (orders fill
at the open). Sleeve plus trend P&L tracks the actual daily equity returns with correlation 1.00. These are
the same four variants re-measured at their stored parameters, not new trials.

| | V1 | V2 | V3 | V4 |
|---|---|---|---|---|
| Sleeve average weight | 5.3% | 6.5% | 2.3% | 3.3% |
| Days the sleeve holds coins | 55% | 66% | 38% | 48% |
| **Days the sleeve holds coins while the trend method is all cash** | **3.0%** | 10.1% | 3.0% | 10.5% |
| Brake entries / coin exits | 38 / 68 | 66 / 120 | 41 / 79 | 67 / 128 |
| Threshold rebalances (coin-level) | 43† | 62† | 269* | 293* |
| Sleeve P&L 2022 | −1.2% | −4.6% | −1.3% | −4.5% |
| Sleeve P&L 2025 | −0.6% | +1.1% | −2.3% | −2.0% |
| Sleeve P&L 2026 | −1.0% | +0.5% | −2.3% | −0.2% |
| Sleeve P&L 2023 / 2024 (for contrast) | +11.1% / +8.1% | +12.1% / +8.6% | +0.7% / +6.9% | +1.4% / +6.8% |
| Correlation of sleeve P&L with trend P&L (daily) | 0.78 | 0.73 | 0.35 | 0.29 |

\* In topup mode most "rebalances" are the sleeve's effective target moving because the trend method's
BTC/ETH weight changed, not price drift.
† Upper bound: while `max_weight` binds, the code counts a "rebalance" every day (see known issues).

## Why it does not help

1. **No Sharpe gain.** Best walk-forward Sharpe is 1.40 (V1, V3) against 1.39 — far short of the +0.05 bar,
   and both cost 1.4–2.9 pp more drawdown. The loose brake (V2, V4) lowers Sharpe to 1.36. The 1-day-late row
   is worse than baseline in every variant (Sharpe 1.24–1.38 vs 1.39).
2. **It is extra beta, not a harvest.** With the regime brake, the sleeve is on almost exactly when the trend
   method is already invested: with the 0.5 brake it holds coins while the trend method is in cash on only
   3% of days (0.3% in 2022, 0% in 2026). In V1 there were 43 threshold rebalances in 8.7 years against 38 brake
   entries and 68 coin exits — the sleeve is driven by the brake switching on and off, i.e. it is a second,
   un-ranked BTC/ETH position on the same Bitcoin trend signal. Daily correlation of its P&L with the trend
   method's is 0.76.
3. **V1 only buys return with proportional risk.** CAGR 18.2% → 23.5% but volatility 12.5% → 16.1%; return per
   unit of volatility is unchanged (full history 1.36 → 1.37). Raising `target_vol` would be expected to do
   the same more simply (not tested; it would be another trial). It also trips the circuit breaker 5 times
   instead of once.
4. **It does not fill the flat years it was meant for.** In the walk-forward year table 2022, 2025 and 2026 are
   worse or flat in every variant (best case V2: 2025 +6.2% vs +5.7% and 2026 +6.2% vs +6.5%, paid for with
   2022 −6.9% vs −2.2%). Before costs the sleeve made between −2.3% and +1.1% in 2025 and 2026 and lost in
   2022 in every variant; it earned its money in the 2023–24 uptrend, where the trend method was already
   invested. Chop around Bitcoin's moving averages flips the brake (5–13 times a year), so the sleeve tends to
   buy after rises and sell after falls — the opposite of harvesting.
5. **Longest time without a new high:** only V1 shortens it (731 → 452 days in walk-forward), because 2023–24
   gains were larger and lifted the peak earlier; it is a by-product of the extra beta, not of filling flat
   periods, and V4 lengthens it to 827 days.
6. **Turnover and tax:** 5–13% more orders and up to +19% turnover; every brake exit is a taxable sale.

The 2x-cost row looks better than baseline for V1/V2 (Sharpe 1.29 / 1.24 vs 1.19; V1 loses only 0.5 pp of
CAGR to doubled costs against the baseline's 1.9 pp). This is not explained: the number of breaker trips is
the same at 1x and 2x costs (5 and 6), so it is not simply extra trips. It cannot be a cost advantage — the
sleeve adds fees (1481 → 2171) — and it does not change the verdict, which rests on the walk-forward rows.

## Number of research trials

4 variants run (V1–V4), all declared above before running. The flag-off identity check is not a trial.
Add 4 to `research.prior_trials` if this is recorded.

## Notes for the code

- The feature defaults to off and leaves results byte-identical, but new keys in `DEFAULTS["risk"]` change
  the grid-cache and research method fingerprints even when it is off (if merged, the next `analyze` logs a
  new fingerprint and `fit` rebuilds the grid cache).
- Recommended: merge only `research/experiments/*` (or nothing) and add 4 to `research.prior_trials`.
- Known issues if the code were kept (left as tested, so the results match the committed code):
  - When `max_weight` binds in "add" mode, the sleeve is re-capped and flagged as changed every day, so the
    coin is re-traded to target daily (bypassing the trend method's 25% band) and counted as a "rebalance".
  - With `exec_delay=1` the sleeve/trend split is updated a day before the fill, so the 1-day-late row carries
    a small attribution artifact; do not read much into that row for this feature.
  - The sleeve does not see the live trader's `tradable` mask (BTC/ETH are always tradable on Binance), and
    after downtime the trader's catch-up decisions update the sleeve split without trading, as they already
    do for the stop state.
- Side finding: at current main the baseline full-history backtest trips the circuit breaker **once**;
  `docs/strategy-review-2026-12.md` says history never tripped it (probably written before the market-impact
  cost change).

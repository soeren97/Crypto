# Experiment: strength relative to Bitcoin

**Date:** 3 December 2026
**Status:** run; **verdict: does not help, not adopted** (setting stays off)
**Variants run: 3** (declared below before any real-data run; declaration committed separately as 7c20a27)
**Raw harness output:** [relative-strength-btc.json](relative-strength-btc.json) (flag-off run + 3 variants)

## Declared variants (written and committed before any real-data run)

Setting: `risk.rank_by` (default `"momentum"` = current behaviour). All variants keep the existing
eligibility (own trend x own absolute momentum x BTC regime, history, liquidity, point-in-time
membership), vol-targeted / correlation-scaled sizing, trailing stop, breaker and halt. The harness
(`harness.evaluate`, dynamic universe, `use_cache=False`) is run exactly once per variant.

| # | Name | Form | Definition |
|---|---|---|---|
| V1 | `relative_btc` | (a) | Rank score = mean over the `mom_window` ensemble of `(r_w - 1) / (vol_rel * sqrt(w/365))`, where `r_w = (close/close_BTC)_t / (close/close_BTC)_{t-w}` and `vol_rel` is the annualised `vol_window`-day std of the daily returns of `close/close_BTC`. BTC's relative score is set to exactly 0 (it is held only when the alternatives are weaker than BTC itself on that measure). Eligibility and strength are computed from the absolute score exactly as today; only the ranking changes. Sizing still uses each coin's own volatility. |
| V2 | `eth_btc` | (b) | Only BTC and ETH can be held. `ratio_trend` = share of the `trend_window` ensemble for which ETH/BTC is above its moving average (5 windows, so never exactly 0.5). Score ETH = `ratio_trend`, BTC = `1 - ratio_trend`; one slot (`top_k` forced to 1, `keep_buffer` forced to 0 so the holding can actually switch). If the preferred coin is not eligible (own trend/momentum/BTC regime), the other is held if eligible. Sizing: target_vol / vol of the coin, capped at `max_weight` (0.25), scaled by conviction. The `top_k` grid becomes inert; only `trail_stop` is fitted. |
| V3 | equal-risk basket | reference | No ranking: hold every eligible coin. The dynamic universe has at most 12 members per day (mean 11.7), so `top_k = 12` already selects every eligible coin with an equal risk budget of `target_vol/12` each (correlation-scaled). Run as `cfg["grid"]["top_k"] = [12]`; no code change. |

Number of variants: **3** (of at most 4 allowed). No further variants will be run.

Measures, besides the harness rows: rank IC (`analysis.signal_power`, horizon 7) of the V1 score vs
the baseline's −0.019. V2 cannot be measured by `signal_power` (needs ≥4 scored coins per day); for
it the correlation of `ratio_trend - 0.5` with the next week's ETH/BTC ratio return is reported
instead (not comparable to the cross-sectional IC). V3 has no score.

## Checks before the variants

- With `rank_by = "momentum"` (the default) the harness output is **byte-identical** to
  `baseline.json` (all fields except `label` and `seconds` compared as sorted JSON).
- `signal_power` on the flag-off score reproduces the baseline IC: −0.0186 (t −1.64, 455 weekly samples).
- 9 new unit tests (`tests/test_relative_strength.py`); full suite 73 tests, all pass.

## Results

Walk-forward 2020-03-04 → 2026-12-02 (the honest number); full history 2018-03-05 → 2026-12-02 at the
final fitted parameters; stress rows are full history.

| | Baseline (momentum) | V1 relative_btc | V2 ETH/BTC rotation | V3 equal-risk basket |
|---|---|---|---|---|
| **WF CAGR** | 18.2% | 16.6% | 12.2% | 11.8% |
| **WF Sharpe** | **1.39** | 1.31 | 1.22 | 1.18 |
| **WF max DD** | 12.4% | 13.4% | 8.3% | 10.2% |
| WF volatility | 12.5% | 12.4% | 9.9% | 9.9% |
| WF longest underwater | 731 d | 731 d | 819 d | 736 d |
| Full CAGR / Sharpe / DD | 16.3% / 1.32 / 12.3% | 15.0% / 1.24 / 13.5% | 11.7% / 1.18 / 10.0% | 10.1% / 1.09 / 10.2% |
| 2x costs CAGR / Sharpe / DD | 14.4% / 1.19 / 12.9% | 13.5% / 1.12 / 17.2% | 10.7% / 1.08 / 10.1% | 9.3% / 1.01 / 11.1% |
| 1 day late CAGR / Sharpe / DD | 18.2% / 1.39 / 13.2% | 18.0% / 1.39 / 14.7% | 12.6% / 1.26 / 8.0% | 11.0% / 1.14 / 9.6% |
| Orders (full) | 2136 | 2187 | 452 | 2532 |
| Turnover / year | 7.55x | 7.84x | 6.01x | 4.36x |
| Fees (10k account) | 1481 | 1511 | 986 | 635 |
| Avg invested | 12.3% | 11.3% | 9.3% | 8.8% |
| Fitted top_k / trail_stop | 5 / 0.2 | 5 / 0.2 | (inert, 1 slot) / 0.2 | 12 / 0.3 |
| Rank IC vs next week (t) | −0.019 (−1.64) | **−0.037 (−3.38)** | n/a, see below | n/a |

Walk-forward year by year:

| Year | Baseline | V1 relative_btc | V2 ETH/BTC rotation | V3 equal-risk basket |
|---|---|---|---|---|
| 2020 | +23.0% | +32.8% | +33.5% | +18.7% |
| 2021 | +55.8% | +53.9% | +23.2% | +35.6% |
| 2022 | −2.2% | −2.2% | −1.3% | −1.5% |
| 2023 | +16.2% | +13.5% | +10.8% | +10.2% |
| 2024 | +25.7% | +15.8% | +9.0% | +18.3% |
| 2025 | +5.7% | +0.5% | +11.0% | −1.1% |
| 2026 (to 2 Dec) | +6.5% | +6.8% | −0.2% | +4.1% |

V2 predictive check (not comparable with the cross-sectional IC): rank correlation of
`ratio_trend − 0.5` with the next week's ETH/BTC return is +0.006 (t ≈ 0.13, 456 weekly samples);
direction hit rate 50.0%; next-week ratio return averages +0.06% when ETH is preferred and −0.03% when
BTC is preferred. The ETH/BTC trend has no detectable weekly predictive power.

## Verdict

**None of the three variants meets the adoption bar; the setting stays off (`rank_by = "momentum"`).**

- **V1 (rank by return against BTC)** is worse on every honest measure: walk-forward Sharpe 1.31 vs
  1.39, drawdown 1 pp worse, CAGR −1.6 pp, worse at 2x costs (and drawdown 17.2% there) and equal only
  in the 1-day-late row. The gain is essentially one year (2020, +9.8 pp; 2026 +0.3 pp); 2023–2025 are
  all worse. Structurally, form (a) can barely change the ranking: dividing every coin by the same BTC
  price does not reorder a cross-section, so V1 differs from the baseline only by re-centring on BTC's
  return (which lets BTC, at score 0, outrank coins that lagged it) and by normalising with the
  volatility of the ratio instead of the coin. Its score's rank IC with next-week returns is −0.037
  (t −3.4), measured; more negative than the current −0.019. Ranking the other way round would be a
  new, post-hoc hypothesis (and another trial) and was **not** tested.
- **V2 (ETH/BTC rotation)** cuts the order count by about 79% (452 vs 2136; attractive under Danish
  per-sale tax), though turnover only falls from 7.55x to 6.01x a year (fewer but larger sales), and lowers the drawdown to 8.3%, but walk-forward Sharpe falls to 1.22 and CAGR to 12.2%. It is
  carried by 2020 (+33.5%) and 2025 (+11.0%), and lost in 2026. The ratio trend has no measurable
  predictive power for the next week (t ≈ 0.1). Part of the lower return is simply less risk (one
  position capped at 25%, 9.3% invested on average), but the Sharpe ratio, which ignores the scale,
  is still lower.
- **V3 (equal-risk basket of every eligible coin, no ranking)** has the lowest Sharpe (1.18). It is a
  restriction of the existing grid (`top_k = 12` was already available and the fit chose 5), so the
  result mainly confirms the fit's choice. It does **not** settle whether ranking is worth having:
  `top_k` also sets the per-coin risk budget (`target_vol/top_k`) and therefore how exposure scales
  with the number of eligible coins (8.8% invested vs 12.3%). A basket with the baseline's per-coin
  budget was not run (it would be a fourth, undeclared variant).

What this says about the weak-ranking finding: replacing absolute momentum with strength against BTC,
or rotating BTC/ETH on their ratio's trend, does not fix it. Whether dropping ranking altogether would
cost anything remains open; V3 in the form declared here did worse.

## Merge note

The code is dead with the default setting (byte-identical harness output), but `research.method_fingerprint`
hashes the AST of `strategy.py` and every `risk` key, so merging `strategy.py`/`config.py` changes the
method fingerprint: the next `analyze` logs a new fingerprint (counted as a trial) and it would void a
freeze. The repo's precedent for a rejected idea (staged trailing stop) was to remove the code. Option:
merge only `research/experiments/relative-strength-btc.*` and leave the code on this branch.

## For the trial count

3 variants run (V1, V2, V3), each exactly once, plus one flag-off run that reproduces the baseline and
is not a new trial. Add 3 to `research.prior_trials` (or log them) if this branch is merged.

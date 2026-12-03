# Does the coin ranking predict? A diagnostic

**Date:** 3 December 2026
**Question:** the audit warns that ranking coins by momentum barely predicts the next week's return. Is the
ranking broken, and is it worth improving?
**Answer: no change.** The ranking is not broken. It predicts in the weeks when the bot is invested and
says nothing in the weeks when it sits in cash, which is most of what the audit averages over. The signal
is modest and uneven by year, so the audit's warning stays and the method stays as it is.

This is a measurement, not a variant: nothing in the method changed and `research.prior_trials` is not
raised. But eight candidate signals were looked at (section "Signals looked at"), so any later experiment
built on them should say it is not a clean pre-declaration.

## Method

- Current parameters ([model.json](../../model.json)), dynamic universe, cached prices to 2026-12-02.
- Rank correlation (IC) between a signal and each coin's next-week return, on that day's universe members
  only (about 12 coins), on non-overlapping weekly samples: the same measure as the audit's
  `analysis.signal_power` since commit 52f8897.
- Walk-forward period 2020-03-04 to 2026-12-02 (not used to fit the model); full history from 2018.
- Script: [ranking_diagnostic.py](ranking_diagnostic.py) (run from the repository root). Raw output:
  [ranking-diagnostic.json](ranking-diagnostic.json).

## Results

### The ranking only decides holdings part of the time

Walk-forward period, at current parameters (top 5, a held coin is kept down to rank 7; the folds chose
`top_k` from 5, 8 and 12, so this is indicative):

| Days when | Share |
|---|---|
| No coin is eligible (all cash) | 37% |
| 1–5 coins are eligible (all are held, order irrelevant) | 17% |
| More than 5 are eligible (the ranking chooses) | 45% |
| More than 7 are eligible (the ranking can also force a sale) | 36% |

### Where it acts, it predicts

Current score, next-week return, universe members:

| Weeks | Walk-forward IC | t | Full-history IC | t |
|---|---|---|---|---|
| All (what the audit grades) | +0.029 | 1.48 | +0.036 | 1.99 |
| All, without 2025 | +0.015 | 0.68 | | |
| BTC filter fully on | **+0.094** | **2.99** | +0.081 | 2.75 |
| BTC filter fully on, without 2025 | +0.071 | 2.09 | | |
| BTC filter partly or off | −0.017 | −0.69 | +0.009 | 0.41 |
| More than 5 eligible, ranked among the eligible | +0.071 | 2.21 | +0.064 | 2.09 |

These splits were chosen after seeing the data, so the t-statistics are somewhat flattering. Year by year
the "filter fully on" figure is uneven: +0.22 in 2020, +0.09 in 2021, −0.02 in 2023, 0.00 in 2024, +0.21 in
2025 and +0.16 in 2026 (the filter was never fully on in 2022). Over all weeks, 2025 carries most of it.

Supporting evidence that costs no new trial: holding every eligible coin with no ranking (the equal-risk
basket in [relative-strength-btc.md](relative-strength-btc.md)) gave a walk-forward Sharpe of 1.18 against
1.39.

### Horizon

Full history, all weeks: next 1 day +0.004 (t 0.6), 3 days +0.027 (t 2.4), 7 days +0.036 (t 2.0),
14 days +0.027 (t 1.1), 28 days +0.023 (t 0.7). The signal is weak at every horizon; fewer independent
samples at long horizons make those t-statistics small regardless.

### Signals looked at

| Signal | Walk-forward IC | t |
|---|---|---|
| 20-day momentum alone | +0.034 | 1.69 |
| 30-day | +0.032 | 1.68 |
| 60-day | +0.026 | 1.36 |
| 90-day | +0.020 | 1.04 |
| 120-day | +0.015 | 0.79 |
| Past 7-day return | −0.001 | −0.06 |
| Past 1-day return | +0.033 | 1.67 |
| Volatility | −0.131 | −5.56 |

- **Every window is weakly positive.** The five are highly correlated and there is no paired test, so
  "shorter is better" is not established; reweighting them would be a new variant.
- **No weekly reversal** among universe members (past 7-day return −0.001).
- **Volatility:** high-volatility coins have a lower *median* weekly return than low-volatility ones
  (−1.08%, t −4.03) but not a clearly lower *mean* (−0.45%, t −1.26; with the BTC filter fully on −0.45%,
  t −0.59). Profit follows the mean. The mean estimate is still negative, just noisy, and the bot already
  sizes positions inversely to volatility.

## What it means

- **The audit's weak figure is mostly dilution.** It averages over all weeks, and in the weeks when the BTC
  filter is off the bot is mostly in cash and the ranking does nothing.
- **Rank correlation is a blunt measure here.** It follows medians while profit follows means, and the
  score correlates +0.22 with volatility, which has a strong median effect. Read the audit's figure as an
  indicator, not a profit estimate.
- **No strategy change.** The ranking works where it acts, modestly and unevenly. In line with the audit:
  stop adding variants and freeze the design.
- **The audit stays as it is.** Grading only invested weeks would raise the score, but it would be a
  second change to the measure in the direction that raises the score, decided after seeing the result.

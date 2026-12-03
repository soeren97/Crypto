# Donchian breakout as a second trend voice

Status: **run 3 Dec 2026. Verdict: does not help, not adopted.** 2 variants were run, both of
them declared up front (2 research trials). The "Feature" and "Variants" sections below were committed
(c6e643e) before any variant was evaluated. Results follow them.

## Feature

Per coin and channel pair (N, M), a breakout state:

* becomes **in** on day t when `close[t] > max(close[t-N .. t-1])` (a new N-day closing high; today's
  close is not part of its own channel),
* becomes **out** when `close[t] < min(close[t-M .. t-1])` (a new M-day closing low),
* otherwise keeps yesterday's state; it starts **out**, and is forced **out** on any day with no close
  (data gap, reused ticker), so a stale "in" never survives a gap.

Channels from closes only (fixed before looking at results; consistent with the close-based moving
averages, and avoids intraday wicks). Channel pairs fixed from common practice (Turtle system 1 and 2,
plus a slow pair), not tuned: **(20, 10), (55, 20), (100, 50)**. The breakout share = average state
over the three pairs (0, 1/3, 2/3, 1).

Implemented in `cryptobot/strategy.py` (`breakout_share`, used inside `compute_signals`), switched by
`risk["breakout"]` (default `"off"`) and `risk["breakout_channels"]`. Momentum and regime parts unchanged;
`min_strength`, grid, and all other settings unchanged.

## Variants (declared up front: 2)

| id | `risk.breakout` | trend component used in strength = trend x mom x regime |
|----|-----------------|----------------------------------------------------------|
| A  | `"average"`     | 0.5 x MA share + 0.5 x breakout share |
| B  | `"agree"`       | MA share x breakout share (share of (MA window, channel) combinations that both say "hold") |

Measurement caveat noted in advance: B lowers strength mechanically (product of two shares), so it
holds less; a Sharpe/drawdown gain with a CAGR drop would be de-risking, not signal. Avg invested is
reported for that reason.

Not a trial: correlation of the breakout share with the MA share (pooled over tradable coin-days).

## Results

Shared harness (`harness.py`, dynamic universe, `use_cache=False`); data through 2026-12-02. Raw output:
[donchian-breakout.json](donchian-breakout.json). Element 0 holds the correlation diagnostic; the
remaining elements are the harness results for off, A and B.

**Switch off = baseline, byte for byte.** With `risk.breakout = "off"` the harness result (all metrics,
years, orders, fees, fitted params) serialises to exactly the same JSON as `baseline.json`. Before the
change, the unmodified worktree also reproduced `baseline.json` exactly.

### Headline (walk-forward = the honest number; full/stress rows at each variant's fitted params)

| | Baseline (off) | A: average | B: agree |
|---|---|---|---|
| Fitted top_k / trail_stop | 5 / 0.20 | 5 / 0.20 | 5 / **0.00** |
| **WF CAGR** | 18.2% | 15.8% | 15.5% |
| **WF Sharpe** | 1.39 | 1.34 (−0.05) | 1.41 (+0.01) |
| **WF max DD** | 12.4% | 11.5% | 11.8% |
| WF volatility | 12.5% | 11.4% | 10.6% |
| Full CAGR / Sharpe / DD | 16.3% / 1.32 / 12.3% | 15.7% / 1.36 / 11.1% | 15.0% / 1.40 / 11.8% |
| 2x costs CAGR / Sharpe | 14.4% / 1.19 | 13.6% / 1.20 | 14.2% / 1.33 |
| 1-day-late fills CAGR / Sharpe | 18.2% / 1.39 | 16.1% / 1.35 | 16.2% / 1.42 |
| Orders (full) | 2136 | 1912 (−10%) | 1663 (−22%) |
| Turnover / year (full) | 7.55x | 6.35x | 5.59x |
| Fees (full, on 10k) | 1,481 | 1,225 | 1,036 |
| Avg invested (full) | 12.3% | 10.9% | 9.5% |

### Walk-forward year by year

| | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|
| Baseline | +23.0% | +55.8% | −2.2% | +16.2% | +25.7% | +5.7% | +6.5% |
| A: average | +19.1% | +45.4% | −2.5% | +15.9% | +26.7% | +2.8% | +5.4% |
| B: agree | +19.9% | +47.1% | −1.7% | +9.7% | +27.8% | +0.6% | +7.9% |

Full history, same params (for reference): baseline 2018 −0.9%, 2019 +14.5%, 2020 +34.9%, 2021 +51.8%,
2022 −2.1%, 2023 +16.7%, 2024 +25.7%, 2025 +5.7%, 2026 +6.5%. A is within about 3 pp of baseline in every
year. B: −0.3%, +15.8%, +25.2%, +56.5%, −1.7%, +10.0%, +28.2%, +0.6%, +7.9%.

### Is the breakout a different voice? (diagnostic, not a trial)

The comparison is pooled over 33,397 tradable coin-days: in the dynamic universe, liquid, with enough
history and a score, after warm-up.

| | value |
|---|---|
| Pearson / Spearman correlation, MA share vs breakout share | 0.83 / 0.85 |
| Mean MA share / mean breakout share | 0.49 / 0.34 |
| Same "majority in" call (both > 0.5 or both ≤ 0.5) | 80% of coin-days |
| Shares differ by ≥ 1/3 / ≥ 1/2 | 17% / 8% |
| MA says something, breakout says nothing | 15% |
| Breakout says something, MA says nothing | 1% |
| Correlation of day-to-day changes (when either moves) | 0.28 |
| Changes of the share per coin-year: MA / breakout | 72 / 22 |

The two voices are highly correlated in level (0.83). Where they disagree, it is almost always the
breakout being more cautious: the MA share says "partly in" while no channel has broken out yet (15% of
coin-days). The opposite case, a channel still "in" after every average has turned, is rare (1%). The
breakout voice is close to a lagged, stickier, more pessimistic copy of
the MA share. It is not an independent opinion. Its stickiness (22 vs 72 changes a year) likely contributes to the fall in
orders, together with lower exposure and fewer coins clearing `min_strength`.

## Verdict: does not help

Against the adoption bar:

* **WF Sharpe +0.05 or more: fails.** A loses 0.05. B gains 0.01, which is well inside noise and below
  the bar.
* **Not carried by one year: moot, because there is no improvement to carry.** B's year pattern is mixed:
  it gains in 2022, 2024 and 2026 but loses 6.5 pp in 2023, 5.1 pp in 2025 and 8.7 pp in 2021.
* **Stress rows.** B looks better on 2x costs (Sharpe 1.33 vs 1.19) and slightly better on delay
  (1.42 vs 1.39). These full-history rows are not like-for-like, though: B's fit chose trail_stop 0.0
  rather than 0.2. They also come from the in-sample full-history fit, not the walk-forward. The
  walk-forward number, the honest one, does not move.
* **Turnover: improves.** That is the one real benefit. Orders fall 10% (A) and 22% (B), and turnover falls
  from 7.6x to 6.4x and 5.6x a year, which would matter after Danish per-sale tax.

What happened is mostly de-risking, not new information. Both variants lower conviction: the breakout share
averages 0.34 against 0.49 for the MA share, and "agree" multiplies the two. Average invested falls from
12.3% to 10.9% (A) and 9.5% (B), and walk-forward volatility from 12.5% to 11.4% and 10.6%. CAGR falls by
2.4 to 2.7 pp, with drawdown only about 1 pp lower and Sharpe flat or worse. A lower `target_vol` would be
expected to give the same de-risking without new code (not tested here).

The lower turnover is real but bought with return. If turnover after tax is the concern, it is better
pursued directly, for example with a wider rebalance band or hysteresis on the MA share, as its own
declared experiment.

**Research trials used: 2** (A and B). The "off" run is the baseline, and the correlation check is a
diagnostic. Add 2 to `research.prior_trials` if this result is kept on record.

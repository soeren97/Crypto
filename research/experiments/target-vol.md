# Raising the volatility budget (`risk.target_vol`)

Branch `worktree-agent-ab5fe78d25ad95eb4`; runner [target_vol.py](target_vol.py), raw output
[target-vol.json](target-vol.json). Config-only: no file in `cryptobot/` changes, so the method
fingerprint and the freeze are untouched (holdout after 2026-12-03; every panel is cut there).

## Question

`risk.target_vol` (0.20) is the portfolio volatility the sizing aims for with all `top_k` slots filled at
full conviction. Raising it buys more of the same bets, so it is expected to add **risk, not edge**: how
much more return, how much more risk, and what is left after Danish tax at 37%? The caps (`max_weight`
0.25 per coin, `max_exposure` 0.90 in total) bind more often as the budget grows, so the scaling should be
less than proportional; the measurement has to show that and the risk side clearly.

## Declaration (committed before any variant was run)

### Variants (fixed; 4 counted trials)

| Key | `target_vol` | `breaker_drawdown` | Counted |
|---|---|---|---|
| tv0.20 | 0.20 | 0.12 | no (baseline, the live setting) |
| tv0.25 | 0.25 | 0.12 | yes |
| tv0.30 | 0.30 | 0.12 | yes |
| tv0.40 | 0.40 | 0.12 | yes |
| tv0.30_b0.18 | 0.30 | 0.18 (breaker scaled with the budget, 0.12 x 0.30/0.20) | yes |

Everything else unchanged: `max_weight` 0.25, `max_exposure` 0.90, `halt_drawdown` 0.25,
`capital_floor` 0.80, costs, universe (dynamic), grid, walk-forward settings.

### Baseline reproduced first (before declaring)

Full history at the live parameters (`model.json`: top_k 5, trail_stop 0.2) must give final equity
37,574.29 with 2,136 orders; harness walk-forward 18.16% / Sharpe 1.394; after tax at 37% about 10.3%
(USDT as crypto) and 11.2% (USDT as money). `target_vol.py check` gave: 37,574.29 and 2,136 orders
(exact); walk-forward 18.15% / 1.394 / drawdown 12.4% (panel to 2026-12-03, the harness's cut; see
Deviations for 12-02); after tax at 37%, kept: 10.27% (USDT as crypto), 11.16% (USDT as money), 18.07%
before tax in DKK. A baseline-only smoke run of the whole pipeline (no variant) was made before this
declaration was committed, to catch code errors. Disclosure: that run showed the baseline's own figures,
among them a 35% one-day gap loss of 24.4% at its highest-exposure date (2025-07-27, 73% invested), just
inside criterion 3 below; the criteria were written before that run and were not changed after it.

### Measured for each variant

1. **Harness** `h.evaluate`: refit walk-forward (the honest number), full history at the fitted
   parameters, 2x costs, fills one day late. The walk-forward goes through `optimize.fit` → `run_grid` →
   `run_backtest(..., record=False)` with no `enforce_halt`, i.e. the default **False**: the harness
   walk-forward does *not* enforce the hard halt or the capital floor. So it is also run with every grid
   backtest forced to `enforce_halt=True` (patched from outside), and both are reported.
2. **Full history at fixed live parameters** (model.json params, the same for every variant), with and
   without `enforce_halt`; 2x costs and one-day-late fills, both ways.
3. **Sizing**: average invested share (all days, and days with a position), peak invested share and
   its date; on days the engine wants a position, the share of days where `max_weight` binds (some
   selected coin's volatility-based weight ≥ 0.25) and where `max_exposure` binds (sum of capped
   weights > 0.90 before scaling). Recomputed beside the unchanged `Engine.decide` and asserted equal to
   its output.
4. **Risk**: breaker trips (count, dates), days past a hard limit and whether the halt/floor fires with
   `enforce_halt=True`, and why (floor = equity at or below 8,000, i.e. 80% of the 2018 start; otherwise
   the 25% drawdown), worst drawdown, longest underwater stretch, worst calendar year. If the halt fires,
   the enforced run is flat afterwards, so sizing figures are read from the run without enforcement and
   enforced figures are labelled as such. For the enforced walk-forward: which of the 9 grid combinations
   halted (date, reason) and the per-fold parameters of both fits.
5. **Injected crashes**: `analysis.crash_scenarios` called directly (fixed params; slow -39% over 6 days,
   same slide in the largest holding, and a 35% one-day gap), at each variant's own three
   highest-exposure dates. For the gap, also: loss from the day, drawdown from the all-time high, and
   whether the 25% halt or 80% floor fires within 60 days (all protections on). Because each variant
   picks its own dates (with exposure near the 0.90 cap the pick is close to arbitrary), the gap is also
   run at the **baseline's three dates** for every variant (paired). Highest-exposure dates are taken from
   the run without the halt enforced.
6. **Monte Carlo**: `analysis.monte_carlo` on the walk-forward daily returns (halt not enforced, as in
   `analyze`): chance of a losing year, chance of touching the 25% halt within a year, 5th percentile
   year, 95th percentile one-year drawdown.
7. **After tax** at fixed params (orders captured with `enforce_halt=True`; captured orders asserted equal
   to `n_orders`): private person, gains 37%, losses 26%, netting "runs", both `quote_is_asset`
   readings; FX from the cached `data/fx_USDDKK.csv`, never downloaded. Growth per year "kept" (what
   the README's 10.3% / 11.2% are) and sold at the end. Also return per unit of drawdown (CAGR / max DD) and Sharpe against the baseline.
8. **Six close hours** at fixed params (`tranches.shifted_panel` from `experiment/tranches`, 4-hour bars
   cut before 2026-12-04 00:00 UTC, common last day label for all hours, `enforce_halt=True`, each copy
   on its own clock): variant − baseline per hour for CAGR, max drawdown, breaker trips (and Sharpe),
   with sign counts. Control: h = 0 rebuilt from 4-hour bars must match the daily panel on the same window.

### Reading (fixed in advance)

A higher `target_vol` is **not** better edge, and no result here is a case for changing the default on
its own. It is "**adoptable**" only as a deliberate risk choice by the owner, and only if **all** hold:

1. Walk-forward Sharpe (harness, refit) no more than **0.05** below the baseline's.
2. Worst drawdown **≤ 18%** (clearly inside the 25% halt) in the walk-forward (both halt settings) and in
   the full history at fixed params.
3. The **35% one-day gap** loss (all protections on, worst of the three highest-exposure dates) stays
   **below 25%**.
4. The hard halt / floor fires in **no historical run**: full history at fixed params (normal, 2x costs,
   one day late), the six close hours, and the walk-forward (drawdown < 25%, enforced run identical).

If a variant fails any of these, the answer is the largest `target_vol` that meets all four (the
baseline if none does). Reported but not part of the rule: P(halt within a year), after-tax growth,
2x costs / late fills, and how many of the six hours agree in sign. A fresh live account has its 80%
floor at the starting capital, so a gap loss above 20% in the first months would stop it even though
the 25% halt would not; reported as context.

## Summary

**Reading: none of the four variants meets the declared bar, so the answer is the largest budget that
does, 0.20, the current setting.** A larger budget gives more return for about proportionally more risk,
as expected. The test that every variant fails is the 35% one-day gap: the baseline already loses 24.4%
in it, at 73% invested, so any budget that lifts peak exposure pushes the gap loss past the 25% halt
(29.9% at 0.25, 34.1% at 0.30, 36.6% at 0.40 on the baseline's dates). Each variant also fails at least
one other test: 0.25 loses 0.07 of walk-forward Sharpe, 0.30 reaches a 22.5% drawdown and fires the halt
at the 16:00 close hour, 0.40 fires the halt in the walk-forward itself, and 0.30 with an 18% breaker
reaches an 18.6% drawdown.

## Results

All figures below run to 2026-12-03 (the six-hour rows to 2026-12-01, the last day label complete at
every hour). "Fixed" means the live parameters from model.json (top_k 5, trail_stop 0.2) for every
variant. "WF" is the harness walk-forward (refit, 2020-03-04 onward). After-tax growth is per year,
"kept", for a private person at gains 37% / losses 26%, with orders captured with the halt enforced.

| | 0.20 (base) | 0.25 | 0.30 | 0.40 | 0.30, breaker 0.18 |
|---|---|---|---|---|---|
| WF CAGR / Sharpe / max DD | 18.2% / 1.39 / 12.4% | 21.3% / 1.32 / 14.5% | 29.5% / 1.46 / 17.1% | 39.6% / 1.47 / 25.3% | 27.1% / 1.38 / 17.9% |
| WF with halt enforced | identical | identical | identical | **31.9% / 1.30 / 27.5%** | identical |
| WF CAGR / max DD | 1.46 | 1.47 | 1.73 | 1.57 (1.16 enforced) | 1.51 |
| WF fitted params (final) | 5 / 0.2 | 5 / 0.2 | 5 / 0.3 | 5 / 0.2 | 5 / 0.2 |
| Fixed: CAGR / Sharpe / max DD | 16.3% / 1.32 / 12.3% | 20.6% / 1.32 / 14.5% | 24.0% / 1.29 / 22.5% | 34.6% / 1.39 / 25.3% | 24.2% / 1.30 / 18.6% |
| Fixed with halt enforced | identical | identical | identical | **26.4% / 1.23 / 25.3%, halted 2024-10-25** | identical |
| Fixed CAGR / max DD | 1.33 | 1.42 | 1.07 | 1.37 (1.04 enforced) | 1.30 |
| Fixed, 2x costs: CAGR / max DD | 14.4% / 12.9% | 18.8% / 16.1% | 22.6% / 21.9% | 30.5% / 26.5% (23.2% enforced, halts) | 20.7% / 20.1% |
| Fixed, fills a day late: CAGR / max DD | 18.2% / 13.2% | 23.2% / 22.2% | 29.4% / 19.9% | 36.4% / 26.1% (22.3% enforced, halts) | 29.0% / 21.0% |
| Avg invested (all days / days with a position) | 12.3% / 22.0% | 15.3% / 27.8% | 17.9% / 32.8% | 23.0% / 42.9% | 18.2% / 32.6% |
| Peak invested (date) | 73% (2025-07-27) | 89% (2025-07-27) | 88% (2024-03-04) | 99% (2024-03-03) | 88% (2024-03-04) |
| `max_weight` binds (share of days with a position) | 2.0% | 3.4% | 8.9% | 23.8% | 8.7% |
| `max_exposure` binds | 0.0% | 0.2% | 1.1% | 3.5% | 1.1% |
| Breaker trips, fixed | 1 | 4 | 6 | 9 (7 before the halt) | 1 |
| Halt or floor fires (fixed, 2x, late, six hours, WF) | no | no | **yes, 16:00 hour** | **yes: WF, fixed, 2x, late, 5 of 6 hours** | no |
| Longest underwater, WF / fixed (days) | 731 / 452 | 465 / 452 | 731 / 731 | 731 / 465 (993 enforced) | 731 / 731 |
| Worst year, WF / fixed | 2022: −2.2% / −2.1% | −2.5% / −2.3% | −3.1% / −2.9% | −4.4% / −2.8% | −3.1% / −2.9% |
| 35% gap, own 3 dates: avg / worst loss | 22.5% / 24.4% | 27.6% / 29.9% | 32.1% / 34.1% | 21.1% / 32.3% (diluted, see below) | 32.1% / 34.1% |
| 35% gap, baseline's dates: worst loss | 24.4% | 29.9% | 34.1% | 36.6% | 34.1% |
| Halt fires after the gap | at no date | at all 3 | at all 3 | at all 3 | at all 3 |
| Slow 39% slide (6 days), worst loss, all protections on / off | 11.0% / 11.5% | 13.3% / 14.6% | 12.6% / 17.8% | 16.9% / 20.6% | 17.0% / 17.8% |
| Monte Carlo (WF returns): P(losing year) | 12.7% | 14.4% | 12.7% | 12.9% | 13.9% |
| P(25% halt within a year) | 0.0% | 0.35% | 1.6% | 6.3% | 1.65% |
| 5th percentile year / 95th pct 1-year drawdown | −5.8% / 14.1% | −8.6% / 18.0% | −9.2% / 20.9% | −12.1% / 26.0% | −9.9% / 21.0% |
| Before tax in DKK (fixed) | 18.1% | 22.4% | 25.9% | 28.3% enforced (36.6% not) | 26.0% |
| After tax 37%, USDT as crypto | 10.3% | 12.9% | 14.9% | 17.9% enforced (22.1% not) | 14.9% |
| After tax 37%, USDT as money | 11.2% | 13.9% | 15.9% | 19.1% enforced (23.1% not) | 15.9% |
| Orders (fixed) | 2,136 | 2,199 | 2,239 | 2,233 (1,718 enforced) | 2,306 |

**Six close hours** (fixed params, halt enforced, each on its own clock), variant − baseline:

| Hour (UTC) | 0.25: CAGR / DD / trips | 0.30 | 0.40 | 0.30, breaker 0.18 |
|---|---|---|---|---|
| 00 | +4.3 / +2.2 / +3 | +7.7 / +10.2 / +5 | +10.1 / +13.0 / +6 (halts) | +7.8 / +6.2 / 0 |
| 04 | +4.4 / +1.9 / +3 | +9.2 / +4.5 / +6 | +17.2 / +10.6 / +9 | +8.4 / +5.1 / −1 |
| 08 | +3.3 / +3.8 / +4 | +8.8 / +8.8 / +6 | +0.8 / +11.7 / +4 (halts) | +9.1 / +6.8 / 0 |
| 12 | +3.6 / +4.4 / +4 | +8.3 / +7.5 / +6 | +11.3 / +12.5 / +6 (halts) | +7.8 / +6.3 / 0 |
| 16 | +4.1 / +0.8 / +1 | +3.3 / +9.1 / +4 (halts) | +4.8 / +8.6 / +4 (halts) | +7.5 / +6.8 / 0 |
| 20 | +4.8 / +2.3 / +2 | +6.9 / +8.4 / +5 | +13.4 / +9.3 / +7 (halts) | +6.3 / +7.2 / 0 |
| Higher CAGR / higher DD / more trips / higher Sharpe | 6 / 6 / 6 / 4 of 6 | 6 / 6 / 6 / 2 | 6 / 6 / 6 / 2 | 6 / 6 / 0 / 0 |

Baseline per hour (CAGR / DD / trips): 00 16.4% / 12.3% / 1, 04 16.8% / 12.3% / 1, 08 18.6% / 14.0% / 2,
12 16.5% / 13.5% / 2, 16 16.2% / 17.1% / 2, 20 17.1% / 15.7% / 2. Control passed: h = 0 rebuilt from 4-hour
bars and cut to 2026-12-01 gives 37,574.29 and 2,136 orders, the same as the daily panel.

### Against the declared bar

| Test | 0.25 | 0.30 | 0.40 | 0.30, breaker 0.18 |
|---|---|---|---|---|
| 1. WF Sharpe ≥ 1.344 (baseline 1.394 − 0.05) | **fail** (1.32) | pass (1.46) | pass (1.47; 1.30 enforced) | pass (1.38) |
| 2. Worst DD ≤ 18% (WF both ways, fixed) | pass (14.5%) | **fail** (fixed 22.5%) | **fail** (27.5%) | **fail** (fixed 18.6%) |
| 3. 35% gap loss < 25% | **fail** (29.9%) | **fail** (34.1%) | **fail** (36.6%) | **fail** (34.1%) |
| 4. Halt fires in no historical run | pass | **fail** (16:00 hour) | **fail** (everywhere) | pass |

Largest `target_vol` meeting all four: **0.20**. Test 1 does not discriminate well here: the walk-forward
Sharpe moves with the stop the refit picks in each fold (0.25: 1.325 walk-forward but 1.324 at fixed
parameters against the baseline's 1.319; 0.30: 1.455 walk-forward, 1.291 fixed), so the 0.25 shortfall
and the 0.30 / 0.40 gains are both fit-path effects. Even setting the gap aside, neither 0.25 nor 0.30 /
0.18 is a near miss on drawdown: 0.25 reaches 22.2% with fills a day late and 17.8-18.1% at four of the
six hours; 0.30 / 0.18 reaches 20.1% at 2x costs, 21.0% a day late and up to 23.9% across the hours.

## What the numbers say

- **Scaling is close to linear on average; the caps only clip the peaks.** The average invested share on
  days with a position rises 22% → 28% → 33% → 43%, about 1.1x the budget each time. `max_weight` binds on
  2% of those days at 0.20 and 24% at 0.40; `max_exposure` on at most 3.5%. The caps do not hold the
  risk back in normal times, only at the peaks, which is where the gap test bites.
- **Return per unit of risk does not improve at fixed parameters.** Full-history Sharpe 1.32, 1.32, 1.29,
  1.39 (1.23 once the halt fires), 1.30; CAGR per point of drawdown 1.33 at the baseline, 1.04-1.42 for
  the variants. The walk-forward Sharpe of 0.30 (1.46) and 0.40 (1.47) is higher than the baseline's, but
  it comes from the refit: at 0.30 the fit holds the 0.3 stop from 2021-08 onward (the baseline returns to
  0.2 in 2023-08), and at fixed parameters the same budget gives 1.29. Read it as fit-path luck, not as
  budget edge.
- **The unscaled breaker trips often and does not reduce historical drawdown.** At 0.30 the 12% breaker
  trips 6 times (6-8 at the six hours) and the fixed worst drawdown is 22.5%; scaled to 18% it trips once,
  with a similar return (24.2% against 24.0%) and a smaller worst drawdown (18.6%); presumably the 12%
  breaker sells near lows and re-enters into further falls (not checked). It does help in the injected slow 39% slide
  (12.6% loss at 0.30 / 0.12 against 17.0% at 0.30 / 0.18). The 18% breaker has a lower Sharpe at all
  six hours and a 17.9% walk-forward drawdown, just under the 18% bar.
- **Realised exposure can exceed `max_exposure`.** Peak invested reaches 99% at 0.40 against the 0.90 cap:
  the cap scales target weights, but positions within `rebalance_band` (25%) of their target are not
  resized, and held coins drift up between decisions. The gap test acts on the realised weights, so the
  cap does not bound the gap loss at 0.90 x 35%.
- **0.40 is not viable with the current halt.** It touches the 25% halt in the walk-forward (3 of 9 grid
  combinations halt, in 2023-11 and 2024-10) and in the full history (2024-10-25, a 25.3% drawdown); with
  the halt enforced it sits in cash afterwards and ends at 26.4% instead of 34.6% a year. It also halts at
  5 of 6 hours, with 2x costs and with late fills. Its Monte Carlo halt chance is 6.3% a year.
- **The halt never fires because of the floor.** Every hard-limit breach in every run is the 25% drawdown;
  none was the floor (8,000, 80% of the 2018 start). But a fresh live account has its floor at 80% of the
  starting capital, and every variant, the baseline included (24.4%), loses more than 20% in the gap test:
  in the first months, before any profit, a 35% gap at peak exposure would stop even the current setting.
- **After tax** the extra growth largely survives: 37% on gains takes about 43% of the before-tax DKK
  growth at every budget (18.1% → 10.3% at 0.20, 25.9% → 14.9% at 0.30), and orders barely rise
  (2,136 → 2,199-2,306), so about 0.6 of each extra before-tax point is kept at 0.25-0.30 (0.64 at 0.40 without the halt). Tax does not
  change the reading; it is a risk question.
- **Every hour agrees on the direction** (higher CAGR and higher drawdown at 6 of 6 hours for every
  variant), so the trade-off is not an artefact of 00:00.

## Counted trials, deviations and notes

- **4 counted variants** (0.25, 0.30, 0.40, 0.30 with breaker 0.18). `research.prior_trials` was not
  changed here (it stays 105; recording these would make it 109). No post-hoc variant was run. The
  per-variant gap at the baseline's dates, the halt reasons, the enforced walk-forward diagnostics and the
  baseline-only smoke run were all added to the declaration before it was committed.
- **Harness walk-forward and the halt.** `h.evaluate` → `optimize.fit` → `run_grid` → `run_backtest` with
  the default `enforce_halt=False`: the harness walk-forward does not enforce the halt or the floor. With
  it forced on, the walk-forward is identical for 0.20, 0.25, 0.30 and 0.30 / 0.18 and differs only at
  0.40.
- **Walk-forward 18.15% vs 18.16%**: the harness cuts at 2026-12-03 (the freeze's holdout_start), the
  README's figure ends 2026-12-02; cut at 12-02 the walk-forward gives 18.16% / 1.394 (`target_vol.py
  wf1202`).
- **The gap rows at 0.40 are diluted**: `crash_scenarios` runs "all protections on" with the halt
  enforced, and at 0.40 the account has already halted (2024-10-25) by 2025-07-27, so that date shows a
  0% loss. The worst figure (32.3% at its own dates, 36.6% at the baseline's) is the meaningful one.
- Highest-exposure dates for the crash tests come from the run without the halt enforced; for 0.20-0.30
  both runs are identical.
- The Monte Carlo uses the walk-forward returns without the halt enforced, as `analyze` does.
- The six-hour rows need `cryptobot/tranches.py` from `experiment/tranches`, checked out into the working
  tree for the run and not committed (method files unchanged; it is not imported by anything else).
- The baseline's per-hour rows at 12, 16 and 20 UTC differ slightly from the fixed-parameter table in
  tranches.md (e.g. 12:00 16.5% / 13.5% here against 16.3% / 13.9% there), most likely because
  `universe.py` changed on 6 December. The h = 0 control matches exactly, and the hour comparisons here
  are paired against this run's own baseline, so they are unaffected.
- 2x costs and late-fill rows in the results table are at fixed parameters; the harness's own stress rows
  (at each variant's fitted parameters) are in the JSON under `harness`.
- Runtime: 1.5 to 44 minutes per variant (the first two ran while the machine was busy with other work).

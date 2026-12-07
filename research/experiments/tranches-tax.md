# Re-measurement: trading-time tranches after Danish tax

**Date:** 7 December 2026
**Status:** run. The declaration below was committed before the first run (commit e7d9b12); results
follow it. Raw numbers: `tranches-tax.json`; runner: `tranches_tax.py` (reproduces the JSON, about 75
minutes on a laptop on battery).

## What is re-measured

[tranches.md](tranches.md) (branch `experiment/tranches`) measured K copies of the strategy, each with 1/K
of the capital, deciding on daily candles that close at different hours. Before tax: K = 3 walk-forward
Sharpe 1.46, K = 6 1.44, baseline 1.39, with about 6x the orders. It was not adopted, partly because the
after-tax cost of many small sales was never measured ("revisit only if the tax cost of many small sales
is shown to be negligible"). This note measures that cost.

**No new trial.** Only the already-counted variants are run, exactly as defined in tranches.md: V1 K = 6
(00/04/08/12/16/20 UTC) and V2 K = 3 (00/08/16), plus the baseline K = 1 at 00:00 and the six single
hours as diagnostics of the unchanged method. The tax rules are applied after the fact (scenarios of the
tax calculation, not of the method). `research.prior_trials` is not changed. No new variant (e.g. tranches
with a wider rebalance band) is run; any such idea is only proposed.

## Code and data

- `cryptobot/tranches.py` and `tests/test_tranches.py` are taken unchanged from `experiment/tranches`
  (`git checkout experiment/tranches -- <path>`); the test of `tranche_hours` sets the `tranches` config
  key itself, since `config.py` from that branch (which predates later `prior_trials` changes) is not
  brought in. Not in `research.METHOD_FILES`; the method fingerprint must stay at the frozen
  `44935109dc9d` (asserted).
- Harness imported from the main checkout; 4-hour bars from the main checkout's `data/intraday_4h`, cut by
  timestamp so no bar opening at or after 2026-12-04 00:00 UTC is used (asserted). The 1d panel is cut at
  the freeze's `holdout_start` (2026-12-03) by the harness.
- Common last day label 2026-12-01 for every offset, as in tranches.md (the 16:00 and 20:00 days of
  2026-12-02 are not complete in the bar files).
- Tax module (`cryptobot/tax.py`) pointed at the main checkout's `data/` for cached ECB rates; never
  downloads (`load_fx(..., update=False)`). `cmd_tax` itself is not called (it writes report files); its
  steps are replicated: `backtest_with_fills`, `load_fx`, `after_tax`.

## Controls (must pass before any tranche number is read)

1. Baseline, harness panel (to 2026-12-03), live params top_k 5 / trail_stop 0.2: final equity 37,574.29,
   2,136 orders; harness walk-forward 18.16% / Sharpe 1.394; after tax at 37% about 10.3% (USDT as crypto)
   and 11.2% (USDT as money) a year in DKK. If off, stop.
2. h = 0 rebuilt from 4-hour bars, to the common end 2026-12-01: equity equal day by day to the daily-panel
   run on the same window (to the cent), 2,136 orders, identical fills.
3. Pre-tax regression against tranches.json: orders per copy 2136/2112/2055/2113/2091/2234 (12,741 for
   K = 6, 6,282 for K = 3) and walk-forward Sharpe 1.44 / 1.46. If later commits on main (late-candle fix,
   universe filters) moved these, report it rather than chase it.

## Tax set-up

- Private person, `gain_rate` 0.37, `loss_rate` 0.26, netting `"runs"`, tax paid in July of the next year
  (config defaults otherwise). Both readings: `quote_is_asset` True (USDT is crypto, every buy is a USDT
  sale) and False (USDT is money).
- **One taxpayer, one FIFO ledger.** Fills of every copy are captured with `tax.backtest_with_fills`-style
  spying on `backtest.rebalance` (captured count asserted equal to `n_orders` for each copy), dated at the
  moment they execute, i.e. the open of the copy's shifted day = day label + h hours, merged and
  stable-sorted by that timestamp (each copy's sells stay before its buys) and booked into one ledger.
  Each copy's equity and the summed equity marked at 00:00 UTC are asserted equal to `run_tranches`.
- `after_tax` gets the combined tranche equity (marked at 00:00 UTC), and the 00:00 closes of the last
  day as the prices for selling everything at the end. Unmatched sales must be 0 (asserted).
- After-tax figures are computed for the **full history at the fixed live parameters** (top_k 5 /
  trail_stop 0.2, which is also what tranche calibration chose at the end); the walk-forward is reported
  before tax only (its equity is stitched from different parameters per fold, so there is no single
  sequence of fills to tax). After tax is also computed for the 2x-costs and 1-day-late runs.

## Metrics, per portfolio (K = 1 at 00:00, K = 3, K = 6)

Walk-forward CAGR / Sharpe / max drawdown (pre-tax, tranche walk-forward via `fit_tranches` as before);
full history CAGR / max drawdown; 2x costs and 1-day-late CAGR; orders; fees; taxable sales (coin sales,
USDT sales on buys, total, and after `"runs"` netting); pre-tax DKK growth; after-tax growth at 37% for
both readings, both "kept" (holdings not sold, tax owed subtracted) and "sold at end"; and the after-tax
gap and the **extra tax drag** (pre-tax DKK growth minus after-tax growth, minus the same for K = 1) vs
the baseline K = 1 at 00:00 **on the same 2026-12-01 window**.

**Single hours (the hour lottery after tax):** K = 1 at each of 00/04/08/12/16/20, full capital, fixed
params, marked at 00:00 UTC, pre-tax and after-tax both readings; min / median / mean / max.

**Where the tax cost comes from (tax-rule scenarios on identical fills, not variants):**
- pooling: one ledger vs each copy taxed on its own (end values summed);
- netting: `"none"` vs `"runs"` (purchases by other copies break the nettable runs);
- asymmetry: `loss_rate` = `gain_rate` = 0.37 (losses deducted at 26% vs gains taxed at 37%);
- gross realised gains and losses per year, and the number and size of sales.

## Reading (fixed before running)

- The tax cost of tranches is the **extra tax drag** vs K = 1 at 00:00 on the same window. It counts as
  **negligible** if it is at most 0.3 percentage points a year in both readings, **material** if at least
  1 point a year in either reading; in between, small but real.
- If negligible, the tax objection in tranches.md falls away and the verdict rests on the pre-tax
  findings (no drawdown gain, live side not built). If material, the tranche result after tax is also
  compared with the single-hour after-tax spread: tranches are only worth it after tax if they beat the
  median single hour after tax in both readings.
- K = 3 and K = 6 are not ranked against each other on the after-tax result (their pre-tax difference is
  noise).

## Results

### Verdict (short)

- **The tax cost of tranches is negligible** by the rule above: the extra tax drag over K = 1 at 00:00 is
  **0.17 points a year for K = 6** and **0.22 for K = 3** (0.19 / 0.24 with everything sold at the end),
  the same in both USDT readings. That figure moves with the tranches' pre-tax lead over 00:00 (it is
  partly just tax on more return): at 2x costs, where the lead widens, it is 0.35 (K = 3, so in the "small
  but real" band) and 0.28 (K = 6); filled a day late, where 00:00 leads, it is 0.10 and −0.04. The
  like-for-like cost of splitting is smaller: about 0.07 points vs single hours of the same pre-tax return
  (K = 6 vs the mean of the six hours; 0.09 for K = 3 vs 00/08/16), 0.07-0.09 for one shared ledger
  instead of one per copy, and about 0.03 once the gain/loss rates are equal.
- Six times as many taxable sales (12,741 vs 2,136; median coin sale 570 DKK instead of 3,191) cost almost
  nothing by themselves: every sale is taxed at the same rate. What costs a little is the **37 % / 26 %
  asymmetry**: K = 6 realises 10 % more gross gains and 15 % more gross losses (a loss is worth 26 %, a gain
  costs 37 %), about 0.14 of the 0.17 points. Netting "runs" is worth only 0.02 points a year even for
  K = 1 (in K = 6 another copy's purchase breaks almost every run: 142 nettable sales vs 526), and treating
  USDT as crypto costs all three the same ~0.9 points.
- **After tax the tranches still end above 00:00** (K = 6 10.56 % / 11.46 %, K = 3 10.75 % / 11.65 %
  against 10.21 % / 11.11 %), but that is the pre-tax gap carried through: at fixed parameters 00:00 is the
  second-weakest hour before tax and the weakest after tax (single hours 10.21-11.90 % / 11.11-12.72 %).
- **So the tax objection in tranches.md falls away; the verdict there stands on its other grounds.**
  Tranches remove the hour lottery at about the average hour's result, but buy no drawdown reduction (full
  history at fixed parameters 14.2 % vs 12.3 % at 00:00), still need the live side built, and multiply the
  number of sales to report by six. Not adopted; nothing changed in the trader or the config.

### Controls (all passed)

| Control | Result |
|---|---|
| Baseline, harness panel to 2026-12-03, top_k 5 / trail_stop 0.2 | final equity **37,574.29**, **2,136** orders (captured fills = `n_orders`) |
| Harness walk-forward | **18.15 % / Sharpe 1.394** / drawdown 12.4 % (the brief's 18.16 % ended 2026-12-02; the extra day 2026-12-03 rounds it down) |
| Baseline after tax, 37 %, replicating `cmd_tax` | USDT as crypto **10.27 %** kept / 10.11 % sold at end; USDT as money **11.16 %** / 11.16 % (DKK, a year) |
| h = 0 from 4h bars vs daily panel, both to 2026-12-01 | final 37,574.29 both, max equity difference 6e-11, 2,136 orders each, identical fills (date, coin, quantity, price, fee) |
| Pre-tax regression vs tranches.json | orders per copy 2136/2112/2055/2113/2091/2234 (12,741), K = 3 6,282; WF K = 3 19.62 % / 1.461 / 14.3 %, K = 6 18.98 % / 1.440 / 14.5 %: **identical** |
| Capture | every copy: captured fills = `n_orders`, equity identical to `run_tranches`, marked sum identical; ledger holdings at the final 00:00 prices = combined equity (difference < 1e-9); no sale without a purchase |
| Holdout | 4h bars opening at or after 2026-12-04 00:00 removed (newest used opens 2026-12-03 08:00); every shifted day closes by then; method fingerprint 44935109dc9d (as frozen) |

Later commits on main (late-candle fix, universe filters) did not move any tranche number.

### The three portfolios

Pre-tax CAGR in USD, after tax in DKK a year at 37 % ("kept": holdings not sold, tax owed subtracted;
both readings of USDT). Full history 2018-03-05 to 2026-12-01 at top_k 5 / trail_stop 0.2.

| | K = 1 (00) | K = 3 (00/08/16) | K = 6 (all six) |
|---|---|---|---|
| WF CAGR / Sharpe / max DD (before tax) | 18.17 % / 1.39 / 12.4 % | 19.62 % / 1.46 / 14.3 % | 18.98 % / 1.44 / 14.5 % |
| Full CAGR / Sharpe / max DD | 16.35 % / 1.32 / 12.3 % | 17.11 % / 1.36 / 14.3 % | 16.87 % / 1.36 / 14.2 % |
| 2x costs / 1 day late (full CAGR) | 14.42 % / 18.17 % | 15.31 % / 17.87 % | 15.06 % / 17.35 % |
| Orders / fees (USD) | 2,136 / 1,481 | 6,282 / 1,587 | 12,741 / 1,594 |
| Taxable sales, USDT as crypto (coin + USDT; after netting) | 2,136 (1,137 + 999; 2,020) | 6,282 (3,307 + 2,975; 6,275) | 12,741 (6,716 + 6,025; 12,732) |
| Taxable sales, USDT as money (after netting) | 1,137 (1,022) | 3,307 (3,302) | 6,716 (6,711) |
| Median coin sale (DKK) | 3,191 | 1,151 | 570 |
| Pre-tax CAGR in DKK | 18.02 % | 18.78 % | 18.54 % |
| **After tax, USDT as crypto** (kept / sold at end) | **10.21 %** / 10.08 % | **10.75 %** / 10.60 % | **10.56 %** / 10.41 % |
| **After tax, USDT as money** | **11.11 %** | **11.65 %** | **11.46 %** |
| After-tax gap vs K = 1 (both readings, kept) | | +0.54 | +0.35 |
| **Extra tax drag vs K = 1** (both readings, kept / sold) | | **0.22** / 0.24 | **0.17** / 0.19 |
| Extra tax drag at 2x costs (kept; pre-tax DKK lead over K = 1) | | 0.35 (+0.90) | 0.28 (+0.65) |
| Extra tax drag 1 day late (kept, crypto / money; pre-tax DKK lead) | | 0.10 / 0.14 (−0.30) | −0.04 / −0.01 (−0.82) |
| After tax at 2x costs (crypto / money) | 8.92 % / 9.82 % | 9.47 % / 10.37 % | 9.29 % / 10.19 % |
| After tax 1 day late (crypto / money) | 11.74 % / 12.67 % | 11.34 % / 12.23 % | 10.96 % / 11.86 % |
| Gross realised gains / losses, USDT as crypto (DKK) | 417,126 / 227,320 | 457,230 / 253,433 | 460,173 / 260,804 |
| Tax paid over the period (DKK, USDT as crypto) | 72,968 | 78,888 | 78,602 |

The K = 1 baseline on this window (to 2026-12-01) is 10.21 % / 11.11 %, against 10.27 % / 11.16 % to
2026-12-03; every comparison uses the same window. With the daily panel instead of the 4h-built one it is
also 10.21 % / 11.11 % (identical fills).

### Where the tax cost comes from (rule scenarios on the same fills; USDT as crypto, kept)

| Scenario | K = 1 | K = 3 | K = 6 | Reading |
|---|---|---|---|---|
| Configured (37 / 26 %, netting "runs", one ledger) | 10.21 % | 10.75 % | 10.56 % | |
| Netting "none" | 10.19 % | 10.75 % | 10.56 % | runs-netting is worth 0.02 points for K = 1, nothing for K = 3/6 |
| Losses deducted at 37 % too | 12.09 % | 12.71 % | 12.58 % | the asymmetry costs 1.88 / 1.96 / 2.02 points: about 0.14 more for K = 6 |
| Each copy its own ledger (not allowed: one taxpayer) | | 10.82 % | 10.65 % | one FIFO across copies costs 0.07-0.09: a sale is matched against another copy's older lot, so realised gains and losses are both larger |

USDT as money gives the same pattern (netting "none" 11.09 / 11.65 / 11.46 %; equal rates 12.53 / 13.15 /
13.03 %; own ledgers 11.71 / 11.55 %). With equal rates the extra drag of K = 6 over K = 1 shrinks to about
0.03 points. In short, more and smaller sales do not by themselves cost tax under these rules; they cost
only through the larger gross gains and losses they realise, of which the losses are deducted at the lower
rate. Every year's sales, gains, losses and tax are in the JSON (`per_year`).

### The hour lottery after tax (one copy at full capital, fixed parameters, marked at 00:00 UTC)

| Hour | Full CAGR (USD) | Full max DD | Orders | Pre-tax DKK | After tax, USDT crypto (kept / sold) | After tax, USDT money | Tax drag (crypto / money) |
|---|---|---|---|---|---|---|---|
| 00 | 16.35 % | 12.3 % | 2,136 | 18.02 % | 10.21 % / 10.08 % | 11.11 % | 7.81 / 6.91 |
| 04 | 16.78 % | 12.6 % | 2,112 | 18.46 % | 10.52 % / 10.37 % | 11.38 % | 7.94 / 7.08 |
| 08 | 18.56 % | 14.2 % | 2,054 | 20.25 % | 11.90 % / 11.73 % | 12.72 % | 8.35 / 7.53 |
| 12 | 16.54 % | 13.9 % | 2,107 | 18.21 % | 10.42 % / 10.26 % | 11.25 % | 7.79 / 6.96 |
| 16 | 16.20 % | 17.7 % | 2,091 | 17.87 % | 10.22 % / 10.07 % | 11.17 % | 7.65 / 6.70 |
| 20 | 17.14 % | 16.8 % | 2,230 | 18.81 % | 10.88 % / 10.75 % | 11.90 % | 7.93 / 6.91 |
| Min / median / mean / max | 16.20 / 16.66 / 16.93 / 18.56 % | | | 17.87 / 18.34 / 18.60 / 20.25 % | 10.21 / 10.47 / 10.69 / 11.90 % (kept) | 11.11 / 11.32 / 11.59 / 12.72 % | mean 7.91 / 7.02 |
| **K = 6** | 16.87 % | 14.2 % | 12,741 | 18.54 % | 10.56 % / 10.41 % | 11.46 % | 7.98 / 7.08 |
| **K = 3** | 17.11 % | 14.3 % | 6,282 | 18.78 % | 10.75 % / 10.60 % | 11.65 % | 8.03 / 7.13 |

The after-tax spread between hours (1.7 points a year) is about ten times the tax cost of tranches. 00:00
is the weakest hour after tax at fixed parameters; K = 6 lands above the median hour and 0.13 points below
the mean (lifted by 08:00), K = 3 above both. Tax drag rises with return (08:00, the best hour, has the
largest), so measuring tranches against the weak 00:00 overstates their tax cost a little; against hours of
the same return (mean 18.60 % before tax vs K = 6 18.54 %) the extra drag is 0.07 points (0.06 as money).
These single-hour runs use full capital; the per-copy rows in tranches.md were at a sixth of it. That is
not scale-free here: rerun at capital / 6 (a check outside the runner), 20:00 gives 16.69 % with 2,234
orders (as in tranches.md) against 17.14 % with 2,230 at full capital, and 12:00 16.33 % against 16.54 %
(size-dependent slippage changes fills and the path). So the six hours above are not exactly K = 6's own
copies; the one-ledger-vs-own-ledgers scenario is the exact like-for-like comparison, the mean-hour one an
approximation.

## Against the reading declared above

| Question | Answer |
|---|---|
| Extra tax drag vs K = 1 at 00:00, both readings | K = 3 0.22 (0.24 sold), K = 6 0.17 (0.19 sold): **at most 0.3, so negligible** |
| Same in the stress runs (not part of the declared rule) | 2x costs: K = 3 0.35-0.36 (small but real), K = 6 0.28-0.30; 1 day late: −0.04 to 0.14. The figure tracks the pre-tax lead over 00:00 (roughly a third of it), so it is mostly tax on extra return; the like-for-like splitting cost is about 0.03-0.09 |
| Material (at least 1 point)? | No, in neither reading nor in any stress run |
| Tranches above the median single hour after tax, both readings? | Yes: K = 6 10.56 / 11.46 % vs median 10.47 / 11.32 %; K = 3 10.75 / 11.65 % |

**The tax cost of tranches is negligible; the tax objection in tranches.md falls away.** The decision there
rests on what remains: tranches remove the which-hour lottery at roughly the average hour's result, with no
drawdown gain, a live side that is not built (K sub-ledgers, 4h data, per-copy engine state) and six times
the sales to report (a bookkeeping cost, not a tax cost: about 1,500 sales a year at K = 6). It is now a
cleaner judgement call than before, still not an adoption. K = 3 and K = 6 are not ranked against each
other.

Not run (each would be a new variant, so a new trial): tranches whose sub-portfolios net their orders
against each other before sending them, or tranches with a wider rebalance band. Either would cut the
order count; neither is needed for the tax question, because the order count is not where the tax cost is.

## Notes and deviations

- `tests/test_tranches.py` sets the `tranches` config key in its `tranche_hours` test, because `config.py`
  from `experiment/tranches` (which predates later `prior_trials` changes) was not brought in. 11 tests pass.
- Fills are dated at the moment they execute, the open of the copy's shifted day (day label + h hours). At
  h = 0 that is the date `cmd_tax` uses, so the baseline is unchanged; across copies it orders the one FIFO
  ledger in time.
- The fill capture is `tax.backtest_with_fills`'s spy with keyword arguments passed through (for 2x costs
  and 1 day late); for the baseline it gives fills identical to `tax.backtest_with_fills` (asserted).
- After tax is computed at fixed live parameters on the full history (walk-forward equity is stitched from
  different parameters, so there is no single sequence of fills); the walk-forward is before tax.
- The JSON records commit e7d9b12 (the declaration); the runner was committed with the results, unchanged
  since it produced them.
- No new trial: only the already-counted V1 (K = 6) and V2 (K = 3) and the baseline were run;
  `research.prior_trials` unchanged. Nothing written outside `research/experiments/` besides the tranche
  helper and its test.

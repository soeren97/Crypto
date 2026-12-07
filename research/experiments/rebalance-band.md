# A wider rebalance band (fewer orders), judged after Danish tax at 37%

**Date:** 7 December 2026
**Status:** run 7 Dec 2026. **Verdict: none of the 4 variants is adopted.** The question, variants,
metrics, adoption bar and the runner [rebalance_band.py](rebalance_band.py) were committed (8e60728) before
any variant was evaluated; results and verdict are below them. Nothing post-hoc was run. Raw output:
[rebalance-band.json](rebalance-band.json).

## Question

The Engine resizes a held coin whenever its target weight moves by more than `risk.rebalance_band` (25%)
of the target (floor 1 percentage point; `cryptobot/strategy.py`, `Engine.decide`). In the baseline about
half of all orders are such resizes: 467 top-ups and 605 trims out of 2,136 orders. Under the Danish rules
for a private person every sale is taxed on its own (gains at the personal rate, losses deducted at about
26%), and with USDT counted as crypto every buy is also a taxable sale of USDT. Does a wider band, or no
resizing at all, keep the pre-tax result and raise the after-tax result?

## Method (fixed before running)

Config-only: each variant sets `cfg["risk"]["rebalance_band"]` and nothing else. No change to
`cryptobot/*.py`. The one file added to `cryptobot/` is `tranches.py`, copied unchanged from branch
`experiment/tranches` (`shifted_panel`) for the six-hour runs.

- **Harness.** Imported from the main checkout (`research/experiments/harness.py`). Panels end at the
  freeze's `holdout_start` (2026-12-03), dynamic universe, as trading.
- **Tax.** This replicates `cmd_tax` without writing `reports/`: `tax.backtest_with_fills`,
  `tax.load_fx(..., update=False)` on the cached ECB rates in the main checkout's `data/` (never downloaded),
  and `tax.after_tax(eq, fills, fx, rules, quote="USDT", final_prices=last close)`. Rules: private person,
  **gains at 37%**, losses at 26% (unchanged), netting `"runs"` (skat.dk's exception: sales of a coin bought
  in one go from a zero holding, with no purchase between them, net within a year), tax paid in July of the
  next year. Both readings of USDT are reported: **`quote_is_asset` True** (USDT as crypto, every buy is also
  a USDT sale) and **False** (USDT as money).
  - Two end values exist. `end_kept` is the account after the tax paid and due; `end_liquidated`
    ("sold at end") also taxes selling everything on the last day. A wider band defers realisation, so
    `end_kept` flatters it by construction. **Variants are judged on "sold at end"**; "kept" is reported too
    (the README's 10.3% / 11.2% are "kept").
  - Diagnostic: the same with netting `"none"`. The gap between "runs" and "none" measures how much the
    exception applies.
- **Fixed live parameters.** Besides the harness refit, every variant is also run over the full history at
  the live parameters (top_k 5, trail_stop 0.2), because a refit choosing another stop is a known noise
  source. After-tax figures are computed at the fixed parameters, and also at the variant's fitted
  parameters if they differ. 2x costs and fills one day late are run at the fixed parameters too, so the
  stress comparison stays paired.

### Variants (4 counted trials)

| # | `risk.rebalance_band` | Meaning |
|---|---|---|
| baseline (not counted) | 0.25 | current |
| V1 | 0.35 | resize only if off by more than 35% of target |
| V2 | 0.50 | ... 50% |
| V3 | 0.75 | ... 75% |
| V4 "entry/exit only" | 1e9 | never resize a held coin |

V4: in `Engine.decide` a resize is a coin both selected and already held; with band 1e9 every resize is
"small" (`|tw - cur_w| < max(0.01, 1e9 x tw)`, and a selected coin always has `tw > 0`), so its target is
set to its current weight and it is not traded. Entries (selected, not held), exits (held, no longer
selected), trailing-stop sells (stopped coins are not selectable, so they become exits) and breaker / halt
sells (`decide` returns all zeros with every coin traded) never pass through the band. 1e9 rather than
infinity, since `inf x 0` would be NaN. The runner **asserts** that V4 has zero top-ups and zero trims in
every run, and that its entries and exits still happen.

Caveat stated in advance: without trims nothing pulls a winner back to `max_weight` (25%) or the total
back to `max_exposure` (90%) once it is held, and without top-ups a coin bought at low conviction stays
small. A change in CAGR may therefore be a change in exposure rather than in skill (as in the Donchian
write-up). Max single-coin weight, max total exposure and average invested are reported for every variant.

### Measured for the baseline and each variant

1. `h.evaluate(cfg, label)`: walk-forward with refit (the honest number), full history at the fitted
   parameters, 2x costs, fills 1 day late. CAGR, Sharpe, max drawdown, years.
2. Full history at fixed live parameters: final equity, CAGR, Sharpe, max drawdown, years, 2x costs,
   1 day late, exposure figures.
3. Orders by kind, from running units per coin: entries (buy from zero), top-ups, trims (sell that leaves a
   holding), full exits (sell to zero). Taxable sales: ledger rows (coin sales + USDT sales on buys), coin
   sales flagged nettable under "runs", rows merged by "runs", and the after-tax difference "runs" minus
   "none". Gross gains and losses (DKK) split into coin and USDT sales.
4. After tax at 37% (fixed params; also fitted params if different): CAGR "sold at end" and "kept", both
   USDT readings, total tax, per-year disposals / gains / losses / tax, and the after-tax curve's yearly
   returns.
5. **Six trading hours** at fixed parameters: daily candles closing at 00/04/08/12/16/20 UTC built with
   `tranches.shifted_panel` from the main checkout's `data/intraday_4h`. Every bar frame is cut by timestamp
   to bars opening before **2026-12-04 00:00 UTC** before resampling. All six end on day label
   **2026-12-01** (the last day closed at 20:00 UTC for every coin; the 4h files end with the bar opening
   2026-12-03 08:00). Control first: h = 0 rebuilt from 4h bars must equal the exchange's daily candles cut
   to 2026-12-01 (final equity and orders). Per hour and variant: CAGR, Sharpe, max drawdown, orders, and
   after-tax 37% "sold at end" for both USDT readings; reported as variant minus baseline.
   **Sign convention:** a gain is a higher CAGR, higher Sharpe or higher after-tax CAGR, and a *lower* max
   drawdown. An hour "agrees" when its difference has the same sign as the variant's difference on the
   main full-history run at fixed parameters (00:00 daily candles); counts out of six are reported for each
   metric.

## Adoption bar

As in the earlier experiments. A variant is helpful if **either**

- walk-forward Sharpe is at least about **+0.05** above the baseline, **or**
- after-tax growth at 37% ("sold at end") is clearly higher than the baseline's (under both USDT readings,
  or at least not worse under either) **with no worse pre-tax Sharpe** (walk-forward and fixed-parameter
  full history),

**and** all of:

- max drawdown no more than **2 points** worse (walk-forward and full history);
- the gain survives **2x costs** and **fills one day late**;
- it is **not carried by one year** (walk-forward years, and the after-tax curve's years);
- it holds in sign at **most of the six hours** (at least 4 of 6) on the metric the gain is claimed on.

A pure order reduction with equal pre-tax results and better after-tax results counts as helpful, and will
be said so explicitly. "Equal" here means pre-tax Sharpe within about 0.02 and CAGR within about 0.3 points
(walk-forward and fixed-parameter full history).

Trials: 4 counted (V1-V4). The baseline, the fixed-parameter runs, the netting-"none" diagnostic, the
fitted-parameter tax runs and the six-hour runs are measurements, not variants. `research.prior_trials`
is **not** edited on this branch (by instruction); whoever merges should add 4.

## Baseline reproduction (run before the declaration was committed)

| Check | Expected | Got |
|---|---|---|
| Full history, top_k 5 / stop 0.2: final equity, orders | 37,574.29, 2,136 | 37,574.29, 2,136 |
| Harness walk-forward CAGR / Sharpe | 18.16% / 1.394 | **18.15%** / 1.394 (max DD 12.43%) |
| After tax at 37%, USDT as crypto / as money ("kept") | about 10.3% / 11.2% | 10.27% / 11.16% |
| Same, "sold at end" | | 10.11% / 11.16% |

The walk-forward CAGR is 0.01 point lower than quoted because the current harness ends panels at
2026-12-03 (the re-freeze moved `holdout_start` from 2026-12-02 to 2026-12-03), and the method was in cash
on 2026-12-03, so the same final equity is spread over one more day. Cut at 2026-12-02 the same code gives
18.158% / 1.3943, i.e. the quoted 18.16%. Full-history final equity is identical at both ends (flat in
cash). Orders by kind in the baseline: 532 entries, 467 top-ups, 605 trims, 532 full exits.

## Results

Run with `python research/experiments/rebalance_band.py all` (about 2 minutes). Harness from the main
checkout, panels ending 2026-12-03, dynamic universe. The V4 assertion passed in all seven runs (main
history and six hours): zero top-ups and zero trims, with entries and full exits still made.

### Headline

Walk-forward is the honest number. "Fixed" means full history at the live parameters (top_k 5, stop 0.2).
The after-tax rows are private person, gains 37%, losses 26%, netting "runs", fixed parameters, DKK.

| | Baseline 0.25 | V1 0.35 | V2 0.50 | V3 0.75 | V4 entry/exit only |
|---|---|---|---|---|---|
| Fitted top_k / stop (full-history fit) | 5 / 0.2 | 5 / 0.2 | 5 / **0.3** | 5 / 0.2 | 5 / 0.2 |
| **WF CAGR** | 18.15% | 16.37% | 18.63% | 16.81% | 20.73% |
| **WF Sharpe** | 1.394 | 1.285 (−0.11) | **1.457 (+0.06)** | 1.413 (+0.02) | 1.283 (−0.11) |
| **WF max DD** | 12.43% | 12.09% | 11.92% | 11.92% | **15.26% (+2.8)** |
| Fixed CAGR / Sharpe / DD | 16.34% / 1.319 / 12.30% | 15.93% / 1.290 / 12.09% | 16.11% / 1.331 / 12.36% | 16.22% / 1.397 / 11.92% | 20.99% / 1.252 / 15.26% |
| Fixed volatility | 12.0% | 12.0% | 11.7% | 11.2% | 16.3% |
| Fixed, 2x costs: CAGR / Sharpe | 14.41% / 1.188 | 14.75% / 1.212 | 16.26% / 1.334 | 13.87% / 1.236 | 20.30% / 1.213 |
| Fixed, 1 day late: CAGR / Sharpe | 18.16% / 1.391 | 19.45% / 1.470 | 17.07% / 1.366 | 16.73% / 1.407 | 21.35% / 1.316 |
| Harness (fitted) 2x costs / 1 day late: CAGR | 14.41% / 18.16% | same as fixed | 15.38% / 17.22% (Sharpe 1.295 / 1.394) | same as fixed | same as fixed |
| Orders | 2,136 | 1,804 | 1,508 | 1,215 | 1,056 |
| Entries / top-ups / trims / full exits | 532 / 467 / 605 / 532 | 529 / 308 / 438 / 529 | 532 / 152 / 292 / 532 | 527 / 14 / 147 / 527 | 528 / 0 / 0 / 528 |
| Fees (USD) / turnover per year | 1,481 / 7.6x | 1,309 / 6.8x | 1,185 / 6.1x | 905 / 4.8x | 1,109 / 4.6x |
| Avg invested / max one coin / max total | 12.3% / 22.2% / 73.3% | 12.3% / 22.6% / 71.8% | 11.7% / 20.5% / 61.8% | 10.9% / 20.5% / 53.6% | 12.8% / **31.5%** / 55.9% |
| Breaker trips | 1 | 1 | 2 | 0 | 3 |
| Taxable sales, USDT as crypto: ledger → after "runs" | 2,136 → 2,020 | 1,804 → 1,701 | 1,508 → 1,399 | 1,215 → 1,092 | 1,056 → 1,055 |
| Taxable sales, USDT as money | 1,137 → 1,022 | 967 → 865 | 824 → 716 | 674 → 552 | 528 → 528 |
| Before tax, DKK | 18.07% | 17.66% | 17.83% | 17.95% | 22.79% |
| **After tax 37%, sold at end: USDT crypto / money** | **10.11% / 11.16%** | 9.95% / 10.98% | 10.28% / 11.31% | 10.54% / 11.43% | **14.03% / 14.96%** |
| After tax 37%, kept: crypto / money | 10.27% / 11.16% | 10.11% / 10.98% | 10.45% / 11.31% | 10.72% / 11.43% | 14.20% / 14.96% |
| Tax drag (before minus after, sold): crypto / money | 7.96 / 6.91 pts | 7.71 / 6.68 | 7.55 / 6.52 | 7.41 / 6.52 | 8.76 / 7.83 |
| Total tax incl. final sale, DKK (crypto) | 74.7k | 71.7k | 72.2k | 69.6k | 101.3k |

V2's full-history fit chooses stop 0.3. At its fitted parameters it makes 17.53% / 1.437 / 11.92% over
the full history, and after tax 11.39% / 12.40% (sold at end). The baseline was not run at stop 0.3, so that
gain mixes the band with the stop choice. It is the known noise source the fixed-parameter rows exist for.

### Orders and the "runs" netting exception

- Wider bands remove top-ups and trims as intended: resizes fall from 1,072 (baseline) to 746, 444, 161 and 0.
  Entries and exits barely move (527-532). V4 halves orders: 1,056, one entry and one exit per holding
  period.
- **The netting exception never matters.** Under "runs", only sales of a coin after a single purchase
  from zero, with no later purchase, net within a year. The baseline flags 524 coin sales as nettable and
  merges 116 rows; the after-tax gain over netting "none" is +0.02 points a year. It is the same for V1-V3.
  In V4 all 528 coin sales are flagged, but each holding period has exactly one sale, so there is nothing to
  net: 1 row merged, +0.00 points. Removing top-ups makes every position eligible, but removing trims removes
  the sales that could have been netted. The exception only helps a buy-once, sell-in-parts pattern, which
  this method does not produce.
- **Fewer sales lower the tax drag only modestly.** The drag falls from 7.96 points (USDT as crypto) to 7.55
  (V2) and 7.41 (V3), and from 6.91 to 6.52 with USDT as money. That is 0.4-0.55 points a year for 29-43%
  fewer orders. V1-V3 give back most of it in pre-tax return, so after tax they end within −0.2 to +0.4
  points of the baseline at 00:00. The USDT leg nets to about zero in every variant (gross gains 46-63k
  against gross losses 47-59k DKK) but costs tax on its own, since each USDT gain is taxed at 37% and each
  loss is deducted at 26%.

### Six trading hours (fixed parameters, all ending 2026-12-01)

Control passed. h = 0 rebuilt from 4-hour bars equals the exchange's daily candles cut to 2026-12-01
(37,574.29, 2,136 orders). Newest bar used: opening 2026-12-03 08:00 UTC; no bar at or after 2026-12-04 00:00.

Baseline by hour (CAGR / Sharpe / max DD / orders): 00 16.35% / 1.320 / 12.30% / 2,136; 04 16.78% / 1.315 /
12.35% / 2,112; 08 18.56% / 1.418 / 13.95% / 2,054; 12 16.54% / 1.314 / 13.46% / 2,107; 16 16.20% / 1.297 /
17.11% / 2,091; 20 17.14% / 1.355 / 15.74% / 2,230.

Variant minus baseline at each hour. CAGR, DD and after-tax are in points, Sharpe in units. For DD, positive
means worse. After-tax is 37% sold at end, USDT as crypto.

| Variant | Metric | 00 | 04 | 08 | 12 | 16 | 20 | Mean | Hours agreeing with 00:00 |
|---|---|---|---|---|---|---|---|---|---|
| V1 0.35 | CAGR | −0.40 | −0.54 | −0.34 | −0.26 | −0.52 | −0.25 | −0.39 | 6/6 (all worse) |
| | Sharpe | −0.03 | −0.02 | −0.03 | −0.01 | −0.03 | −0.01 | −0.02 | 6/6 (all worse) |
| | Max DD | −0.21 | −0.35 | +0.50 | +0.56 | −0.29 | −0.36 | −0.03 | 4/6 |
| | After tax | −0.17 | −0.22 | −0.12 | −0.08 | −0.31 | −0.08 | −0.16 | 6/6 (all worse) |
| V2 0.50 | CAGR | −0.23 | −1.64 | −0.12 | −0.17 | −0.12 | −0.65 | −0.49 | 6/6 (all worse) |
| | Sharpe | +0.01 | −0.08 | +0.01 | +0.02 | +0.02 | −0.01 | −0.00 | 4/6 |
| | Max DD | +0.06 | −0.05 | +0.71 | −0.17 | −3.10 | −1.31 | −0.64 | 2/6 |
| | After tax | +0.17 | −0.82 | +0.17 | +0.16 | +0.18 | −0.21 | −0.06 | 4/6 |
| V3 0.75 | CAGR | −0.12 | −2.43 | −2.05 | −4.76 | −2.93 | −0.28 | −2.10 | 6/6 (all worse) |
| | Sharpe | +0.08 | −0.07 | −0.05 | −0.23 | −0.09 | +0.12 | −0.04 | 2/6 |
| | Max DD | −0.38 | +0.47 | +1.33 | +0.84 | −3.58 | −3.69 | −0.84 | 3/6 |
| | After tax | +0.43 | −1.08 | −0.96 | −2.68 | −1.52 | +0.24 | −0.93 | 2/6 |
| V4 entry/exit | CAGR | +4.66 | +1.11 | +2.49 | +0.56 | −0.49 | +4.45 | +2.13 | 5/6 |
| | Sharpe | −0.07 | −0.16 | −0.20 | −0.18 | −0.22 | −0.08 | −0.15 | 6/6 (all worse) |
| | Max DD | +2.96 | +0.45 | +3.87 | +0.79 | −0.54 | −0.50 | +1.17 | 4/6 (worse) |
| | After tax | +3.92 | +1.68 | +2.63 | +0.86 | +0.07 | +4.03 | +2.20 | 6/6 (all better) |

With USDT as money the after-tax differences are within 0.2 points of the crypto reading at every hour.
V2: 4/6 better, mean −0.08. V4: 5/6 better (16:00 −0.08), mean +2.12.

### Year by year

Walk-forward CAGR by year:

| Year | Baseline | V1 | V2 | V3 | V4 |
|---|---|---|---|---|---|
| 2020 | +23.0% | +22.9% | +22.3% | +17.6% | +20.1% |
| 2021 | +55.8% | +45.4% | +51.3% | +37.5% | +57.7% |
| 2022 | −2.2% | −2.0% | −2.2% | −1.7% | −1.7% |
| 2023 | +16.2% | +7.8% | **+22.9%** | +24.2% | +22.0% |
| 2024 | +25.7% | +27.9% | +29.3% | +29.0% | +36.1% |
| 2025 | +5.7% | +8.1% | +4.2% | +4.0% | +5.1% |
| 2026 | +6.5% | +6.5% | +5.6% | +7.6% | +9.8% |

After-tax curve (USDT as crypto, fixed parameters; tax leaves the account each July), by year:

| Year | Baseline | V2 | V3 | V4 |
|---|---|---|---|---|
| 2019 | +16.9% | +14.9% | +13.4% | +16.7% |
| 2020 | +12.7% | +15.9% | +7.8% | +10.3% |
| 2021 | +56.3% | +55.0% | +57.4% | **+95.7%** |
| 2022 | −13.5% | −13.2% | −12.0% | −16.8% |
| 2023 | +10.6% | +15.7% | +18.3% | +18.3% |
| 2024 | +25.8% | +18.3% | +27.8% | +36.7% |
| 2025 | −18.9% | −16.4% | −19.8% | −19.9% |
| 2026 | +14.2% | +13.4% | +15.8% | +15.9% |

V4's fixed-parameter pre-tax 2021 is +85.5% against +51.8%. That one year is most of its full-history lead.
Walk-forward it is spread more evenly (2021 +1.9, 2023 +5.8, 2024 +10.4, 2026 +3.3 points; 2020 −2.9).

## Verdict per variant (against the declared bar)

- **V1 0.35: not helpful.** It is worse on every pre-tax and after-tax measure at all six hours. 16% fewer
  orders do not pay for the lost return.
- **V2 0.50: not adopted. A judgement call: it comes closest, but it is not a robust gain.**
  - It clears the first route on paper: walk-forward Sharpe +0.063 with 0.5 points less drawdown and 29%
    fewer orders (1,508). It survives 2x costs easily, because it trades less: 16.3% / 1.33 against
    14.4% / 1.19 at fixed parameters. It meets the declared hours rule: 4 of 6 hours better on Sharpe and on
    after-tax growth (3 of the 5 hours other than 00:00).
  - The walk-forward gain depends on the refit choosing a wider stop. The full-history fit picks stop 0.3.
    In 2024, V2 makes +29.3% walk-forward against +19.2% at the fixed parameters, while the baseline is
    +25.7% in both. At the live parameters V2's Sharpe gain is only +0.012, and CAGR is 0.23 points lower.
  - Late fills do not support it. At its fitted parameters it is level (Sharpe 1.394 against 1.391, CAGR
    0.9 points lower); at fixed parameters it is worse (1.366 against 1.391, CAGR 1.1 points lower). This
    row is noisy, though: V1 gains 1.3 points from late fills while losing almost everywhere else, so it is
    not decisive on its own.
  - The walk-forward gain is mostly 2023 (+6.7 points); the other years range from −4.5 to +3.6.
  - **Is it a pure order reduction?** At 00:00 it qualifies by the declared definition of "equal pre-tax":
    Sharpe +0.01 and CAGR −0.2 points at fixed parameters, with after-tax growth up 0.17 points (USDT as
    crypto) and 0.15 points (USDT as money). But that after-tax gain is not *clearly* higher. Pre-tax CAGR is
    lower at all six hours, and averaged over the six hours after-tax growth is 0.06 points lower (a
    post-hoc summary that was not declared). The gain is smaller than the spread between hours.
- **V3 0.75: not helpful.** The 00:00 result (fixed Sharpe +0.08, after tax +0.43) is the lucky hour.
  Across hours CAGR is down 0.1-4.8 points (mean −2.1), Sharpe is better at only 2 of 6, and after-tax at 2
  of 6 (mean −0.93). The walk-forward Sharpe gain is +0.02 and CAGR −1.3. Without top-ups a position that
  drifts down stays small, so average invested falls from 12.3% to 10.9% and peak exposure from 73% to 54%.
- **V4 entry/exit only: not adopted. It is a risk trade, not an order saving.**
  - It does raise after-tax growth a lot: 14.03% / 14.96% against 10.11% / 11.16% (+3.9 / +3.8 points),
    better at 6 of 6 hours on the crypto reading (5 of 6 as money). Pre-tax it survives 2x costs and late
    fills.
  - But the gain comes from concentration. With no trims, nothing pulls a winner back toward its target.
    Average invested is about the same (12.8% against 12.3%), yet volatility rises to 16.3% from 12.0%. The
    largest single coin reached 31.5%. The baseline's highest was 22.2%, although its band already tolerates
    drift up to about 31.25% (`tests/test_edge_cases.py`).
  - Sharpe is lower: walk-forward −0.11, fixed −0.07, and lower at 6 of 6 hours. Walk-forward drawdown is
    +2.8 points (15.3%), over the 2-point limit. Breaker trips go from 1 to 3. At fixed parameters the gain is
    concentrated in 2021.
  - It fails "no worse pre-tax Sharpe" and the drawdown limit. The after-tax lead is mostly more risk.
  - Untested: whether the baseline run at a higher `target_vol` (same volatility as V4) would match V4 after
    tax. That would be a new variant.

**Bottom line.** A wider band trims orders by up to 43% (V3) but saves only 0.4-0.55 points a year of tax
drag, and the pre-tax return lost through stale position sizes is about as large. No band setting improves
after-tax growth consistently across trading hours. The "runs" netting exception is worth +0.02 points at
any band. Turning resizing off entirely raises after-tax growth only by taking more concentrated risk
(volatility 16.3% against 12.0%, lower Sharpe at every hour). `risk.rebalance_band` stays at 0.25.

## Trials and deviations

- **Deviation from the brief.** The brief said to stop if the baseline did not reproduce. Walk-forward CAGR
  came out 18.15%, not 18.16%. I continued because the gap is fully explained: cutting the panel at
  2026-12-02 gives 18.158% / 1.3943, and the full-history equity and orders match to the cent.
- Variants are judged on "sold at end". The README's 10.3% / 11.2% are "kept"; both are reported.
- **4 trials counted** (V1-V4). Nothing post-hoc was run. `research.prior_trials` was **not** edited on this
  branch: per the brief, whoever merges should raise it by 4 (105 → 109 if nothing else has been added).
- Baseline reproduction: final equity and orders match to the cent, and after tax matches 10.3% / 11.2%
  ("kept"). The walk-forward CAGR is 18.15% rather than 18.16%, because of the harness's current end date
  2026-12-03 (one more day in cash). See above.
- The six-hour runs end on 2026-12-01, not 2026-12-03, because the 4h files end with the bar opening
  2026-12-03 08:00. At 00:00 this changes the baseline's CAGR from 16.34% to 16.35% and nothing else.
- `cryptobot/tranches.py` is committed on this branch only (copied unchanged from `experiment/tranches`). No
  other file in `cryptobot/` was changed.

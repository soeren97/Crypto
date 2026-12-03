# Experiment: perpetual funding rates as a warning signal

**Date:** 3 December 2026
**Status:** run; **verdict: does not help, not adopted** (setting stays off)
**Setting:** `risk.funding_filter` (default `"off"`), code in `cryptobot/strategy.py` (`funding_dial`) and
`cryptobot/data.py` (`load_funding`).

## Idea

Very high positive funding on perpetual futures means traders pay a lot to stay long: the long side is
crowded. If that precedes weak returns, the bot should hold less while funding is hot. It only ever
*trims* conviction (multiplies a coin's 0..1 strength by a factor), never shorts, and needs no futures
account: funding history is public.

## Data

- Binance USDT-M funding-rate history (`GET https://fapi.binance.com/fapi/v1/fundingRate`, public),
  for all 79 coins that were ever in the dynamic universe (76 perpetual symbols; BCC and BCHSV are
  2017–2019 tickers with no perpetual; BCHABC uses BCHUSDT; 1000-prefixed contracts for SHIB, PEPE,
  BONK, FLOKI, LUNC). Stored in `data/funding/<SYMBOL>.csv` (gitignored).
- Starts 10 Sep 2019 (BTC), 27 Nov 2019 (ETH), 2020 for most large coins, later for newer ones.
- **Point in time:** a settlement at time t counts for calendar day floor(t) (UTC). Day d therefore holds
  the settlements at 00:00, 08:00 and 16:00 of d (or every 1h/4h for some coins), all settled before
  day d's candle closes at d+1 00:00. The settlement at exactly d+1 00:00 counts for d+1. Daily value =
  sum of the day's rates (makes 1h/4h/8h coins comparable); smoothed = trailing mean x 365 (annualised).
- Coins without a perpetual, or before its listing, are neutral (factor 1).

## Step 1: premise check (before building rules)

Script: `research/experiments/funding-warning-premise.py`. 14-day trailing mean, annualised; forward
returns from the decision day's close. **This looked at the full sample**, so the variants below are not
independent of it; their thresholds are set from the exchange's default rate, not read off these tables.

**BTC funding vs BTC's own forward return.** Weakly negative, not significant on non-overlapping samples:

| Horizon | Spearman (daily, overlapping) | Spearman (non-overlapping) |
|---|---|---|
| 7 days | −0.031 (n=2621) | −0.012 (n=374) |
| 14 days | −0.078 | −0.034 (n=187) |
| 28 days | −0.126 | −0.071 (n=93) |

| BTC funding (ann.) | days | fwd 14d mean | fwd 28d mean | fwd 28d % up |
|---|---|---|---|---|
| <0% | 226 | +4.08% | +8.84% | 75% |
| 0–10% | 1566 | +1.24% | +2.92% | 55% |
| 10–20% | 450 | +4.06% | +7.65% | 58% |
| 20–40% | 225 | −1.01% | −1.23% | 33% |
| >40% | 161 | +1.29% | +1.46% | 48% |

Not monotonic: the 20–40% bucket is weak, >40% is not; the clearest effect is that *negative* funding was
followed by strong returns (a contrarian buy signal, not a warning).

**Average funding of universe members vs an equal-weight basket of members:** slightly **positive**
(Spearman +0.05 at 7/14/28 days). The >40% bucket was followed by +7.7% (14d) and +14.7% (28d).

**Per coin, pooled (member coins):** zero (Spearman +0.01 at all horizons). Buckets: >40% funding was
followed by the *highest* mean returns (+5.9% at 14d, +13.1% at 28d), but a lower share of up-moves at 28d
(46% vs 56% for 10–20%): a fat right tail.

**Cross-sectional (rank within each day, member coins):** the one consistently negative reading:
mean daily Spearman −0.058 (7d), −0.072 (14d), −0.087 (28d); positive on only 38–43% of days. Coins with
higher funding than their peers did somewhat worse than their peers. Overlapping windows; no
significance claimed.

**Coins the strategy would actually hold (eligible):** zero (Spearman +0.02, +0.01, −0.01). By own trailing
365-day percentile there is no monotonic pattern either (>95th: +2.9% 14d vs <50th: +3.1%).

**When "hot" happens (eligible coins, >20% a year):** 2020, 2021, 2023, 2024 only; never in 2022, 2025 or
2026, the strategy's flat years. Hot eligible coins did worse than the rest in 2020 (+1.8% vs +7.4%, 14d)
and 2024 (−4.3% vs +6.5%), similar in 2021, better in 2023 (+9.4% vs +1.3%).

**Premise verdict: weak.** There is no level effect for the coins the bot holds, the market-wide average
points the wrong way, and BTC's own effect is small and insignificant. Only the relative (cross-sectional)
reading leans the expected way. A fixed-level warning cannot help the flat years because it never fires
in them. The variants are run anyway, as declared, to measure this rather than assume it.

## Step 2: variants (declared before running; exactly these four)

Fixed across all four: `funding_window` 14 days, `funding_scale` 0.5 (hot halves conviction; a coin stays
held but smaller, eligibility is unchanged), percentile lookback 365 days (needs 182 days of history).
The 2 x 2 design is market vs per-coin, fixed level vs relative to own history.

| # | `funding_filter` | Hot when | Rationale |
|---|---|---|---|
| A | `market` (mean of BTC and ETH, applied to every coin) | 14-day mean > 30% a year | Binance's default rate is 0.01%/8h = 10.95% a year; 30% is about 3x default, a commonly cited "overheated" level |
| B | `market` | 14-day mean > 90th percentile of its own trailing 365 days | relative: adapts to regimes where funding is structurally higher or lower |
| C | `coin` (each coin's own funding) | 14-day mean > 30% a year | same level as A, per coin |
| D | `coin` | 14-day mean > 90th percentile of its own trailing 365 days | the closest to the one reading that leaned the right way (relative), per coin |

A rerun after a bug fix counts as the same variant. No further variants will be run on this data.

Evaluation: shared harness (walk-forward with refit, full history at fitted parameters, 2x costs, fills
one day late), same panel plus a `funding` field. For market mode the walk-forward window (from
2020-03-04) is fully covered by BTC/ETH funding, so the walk-forward row is the same-window comparison.
The full-history rows include 2018–2019, where the dial is neutral by construction; compare from 2020
via the year tables.

## Results

All four variants were run once (no reruns, no extra variants): **4 trials.** Script:
`research/experiments/funding-warning-run.py`; raw harness output plus diagnostics:
`research/experiments/funding-warning.json`. With the setting off the harness result is byte-identical to
`baseline.json` (verified on the final code).

**Parameter selection.** The final fit chose the baseline's parameters (top_k 5, trail_stop 0.2) for every
variant, but the walk-forward folds did not always agree. A and C picked top_k 8 / stop 0.2 for some or
all of the 2021 folds, where the baseline picked top_k 5 / stop 0.3. B differs from the baseline in one
fold (2023-08, stop 0.3 vs 0.2) and D in none. So part of A's and C's walk-forward gap (mainly 2021) is
fold selection reacting to the dial, while B's and D's gap is the dial itself. The "from 2020, fixed
parameters" table below holds the parameters fixed and is the clean comparison of the dial alone; it gives
the same verdict. (Fold parameters came from re-fitting the same four configurations; that is a check,
not new variants. Scripts: `funding-warning-table.py`, `funding-warning-folds.py`.)

### Headline (walk-forward 2020-03-04 to 2026-12-02 = the same-window comparison; full = 2018 onwards)

| Variant | WF CAGR | WF vol | WF Sharpe | WF max DD | Full CAGR | Full Sharpe | Full DD | 2x costs CAGR / Sharpe | 1 day late CAGR / Sharpe | Orders (full) | Turnover / yr | Avg invested |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Baseline | 18.2% | 12.5% | **1.39** | 12.4% | 16.3% | 1.32 | 12.3% | 14.4% / 1.19 | 18.2% / 1.39 | 2136 | 7.55x | 12.3% |
| A market >30% | 14.1% | 10.9% | 1.27 | 12.0% | 14.1% | 1.28 | 12.0% | 12.6% / 1.16 | 14.8% / 1.29 | 2142 | 7.30x | 11.4% |
| B market >p90 | 14.2% | 10.9% | 1.28 | 15.4% | 13.3% | 1.22 | 15.0% | 12.2% / 1.13 | 14.6% / 1.27 | 2166 | 7.28x | 11.1% |
| C coin >30% | 14.6% | 10.7% | 1.32 | 12.0% | 14.4% | 1.32 | 12.0% | 13.3% / 1.23 | 14.9% / 1.31 | 2138 | 7.27x | 11.4% |
| D coin >p90 | 15.2% | 10.8% | 1.36 | 15.1% | 14.1% | 1.30 | 13.4% | 12.9% / 1.20 | 15.3% / 1.33 | 2201 | 7.44x | 11.2% |

### Walk-forward, year by year

| Variant | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|
| Baseline | +23.0% | +55.8% | −2.2% | +16.2% | +25.7% | +5.7% | +6.5% |
| A market >30% | +22.0% | +25.7% | −2.1% | +16.7% | +23.8% | +5.7% | +6.5% |
| B market >p90 | +21.1% | +43.0% | −2.2% | +9.7% | +18.7% | +5.7% | +5.4% |
| C coin >30% | +22.3% | +27.7% | −2.1% | +16.9% | +24.6% | +5.7% | +6.5% |
| D coin >p90 | +22.8% | +46.4% | −2.2% | +9.5% | +21.5% | +5.2% | +5.7% |

### Full history from 2020-01-01 only (funding-covered window), at the fitted parameters

CAGR / Sharpe / max drawdown:

| Variant | Normal costs | Orders | 2x costs | 1 day late |
|---|---|---|---|---|
| Baseline | 19.1% / 1.42 / 12.0% | 1966 | 16.5% / 1.27 / 12.9% | 20.7% / 1.47 / 13.2% |
| A market >30% | 16.0% / 1.37 / 12.0% | 1971 | 14.1% / 1.24 / 12.1% | 16.4% / 1.36 / 12.4% |
| B market >p90 | 15.1% / 1.31 / 15.0% | 1996 | 13.7% / 1.20 / 16.3% | 16.1% / 1.33 / 15.5% |
| C coin >30% | 16.4% / 1.42 / 12.0% | 1967 | 14.6% / 1.28 / 12.1% | 16.4% / 1.37 / 13.1% |
| D coin >p90 | 16.2% / 1.40 / 13.4% | 2031 | 14.6% / 1.28 / 15.8% | 16.9% / 1.40 / 14.9% |

### When the dial acted

| Variant | Hot share by year (market: days; coin: eligible coin-days) | Switches hot/not hot | Held coin-days trimmed |
|---|---|---|---|
| A | 2020 25%, 2021 42%, 2024 8%; 0% in 2022, 2023, 2025, 2026 | 18 | 17% |
| B | 2020 3%, 2021 14%, 2023 27%, 2024 12%, 2026 8%; 0% in 2022, 2025 | 30 | 15% |
| C | 2020 37%, 2021 71%, 2023 1%, 2024 18%; 0% in 2022, 2025, 2026 | 240 (on eligible coins) | 19% |
| D | 2020 7%, 2021 24%, 2023 44%, 2024 20%, 2025 2%, 2026 25%; 0% in 2022 | 291 (on eligible coins) | 16% |

Funding was known for 98% of eligible coin-days in 2020 and 100% from 2021 on (coin modes), so missing
data does not explain the result.

## Verdict: does not help

None of the four variants clears the bar. All four are worse than the baseline on walk-forward Sharpe
(1.27–1.36 vs 1.39), on CAGR (3 to 4 points a year lower) and on the 2x-cost and one-day-late rows.

- **The fixed-level variants (A, C) cut the best year.** They fire mostly in 2020–2021, when high funding
  coincided with the strongest trend. 2021 falls from +55.8% to +26–28%; the other years barely move.
  That matches the premise check: in this data, high funding marks strong bull markets with fat right
  tails, not imminent weakness.
- **They do nothing in the flat years.** 2022, 2025 and 2026 never had funding above 30% a year, so
  these variants cannot help where help is wanted.
- **C is at best de-risking.** From 2020 at fixed parameters its Sharpe equals the baseline's (1.42) at
  lower return (16.4% vs 19.1%) and lower volatility, so there it only scales risk and return down
  together. On the other rows it is worse than proportional: walk-forward Sharpe 1.32 vs 1.39,
  one-day-late from 2020 1.37 vs 1.47. Lowering `target_vol` would de-risk without a futures-data
  dependency. Its drawdown improves by only 0.4 points.
- **The relative variants (B, D) are also worse on risk.** They fire in 2023–2026, when funding was high
  compared with the year before, and cut 2023 from +16% to +10%. They also *raise* the walk-forward
  drawdown to 15.1–15.4% (from 12.4%), breaking the 2-point limit; D's fold parameters equal the
  baseline's, so this is the dial. The drawdown runs from the same peak as the baseline's (8 Nov 2021) to
  the same trough (18 Oct 2023). B was hot on only 49 of those days, all in 2023 (January–February and
  July–August). The likely mechanism, not separately measured: trimming during the early-2023 rally gave
  up gains that cushioned the baseline before the mid-2023 decline. At fixed parameters from 2020, D's
  drawdown rise is smaller (13.4% vs 12.0%), while B's stays large (15.0%).
- **Turnover** is not the problem: orders rise 0.1% to 3%, and turnover falls slightly because less
  capital is invested.

Number of variants run: **4** (A, B, C, D, once each). Add 4 to the research trial count.

## What the live trader would need (if it were ever enabled)

With `risk.funding_filter` on, `data.load_panel` adds `panel["funding"]`. It reads
`data/funding/<SYMBOL>.csv` and, with `update=True`, appends new settlements from the public
`fapi/v1/fundingRate` endpoint for every candidate coin still trading. That is about one request per coin
per poll. Coins with no perpetual are re-queried every time and stay neutral. A failed request keeps the
cached history, so the dial silently goes stale or neutral rather than stopping the bot. Only settlements
up to the last closed candle are used, because the panel's dates end at the last closed day. The "market"
mode only needs BTCUSDT and ETHUSDT. The symbol map (`data.FUTURES_SYMBOL`, e.g. SHIB -> 1000SHIBUSDT)
would have to be kept up to date for new 1000-prefixed contracts and renames (RNDR -> RENDER,
MATIC -> POL, FTM -> S). Unmapped coins are neutral. Checked once: `load_panel(update=False)` with the
filter on returns exactly the funding frame evaluated here. The `update=True` network path in
`data.load_funding_raw` has **not** been run: the one-off download used a separate script with the same
pagination logic.

## Open interest and stablecoin flows (not built)

- **Open interest.** Binance's API endpoint `futures/data/openInterestHist` returns only the last 30 days
  (confirmed: a 2021 `startTime` is rejected). Binance's public archive `data.binance.vision` has daily
  files `futures/um/daily/metrics/<SYMBOL>/<SYMBOL>-metrics-<date>.zip`, which per Binance's archive
  layout hold 5-minute open interest and long/short ratios. Only file existence was checked here; no
  file was opened. BTCUSDT files exist from **1 Sep 2020**. ETHUSDT has no file on 1 Jan 2021, so other
  coins start later. That is enough for a market-wide BTC test over about the same window as funding:
  one ~12 KB zip per day, about 2,300 files for BTC. It is testable, but open interest and funding both
  measure leverage and crowding, and funding just failed, so the prior for OI is low.
- **Stablecoin supply.** DefiLlama's free `stablecoins.llama.fi/stablecoincharts/all` gives the daily
  total stablecoin market cap from Nov 2017 (USD 280 bn today; the early years cover few coins). A
  market-wide "liquidity" dial, e.g. the 30-day change in supply, is testable. Caveat: it is a revised
  series, not a point-in-time record, so a backtest on it has some look-ahead. Exchange inflows and
  outflows of stablecoins (CryptoQuant, Glassnode) are paid data and not available free with history.

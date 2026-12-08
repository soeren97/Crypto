# Strategy review: findings and changes

**Date:** 3 December 2026
**Status:** changes made; design frozen 8 December 2026 with three tranches (fingerprint 1567ee9e8e74, holdout after 2026-12-05)
**Covers:** a review of the whole repository, the fixes made to strategy, risk and research practice, the
switch to a point-in-time coin universe, and what is still open.

## Summary

- The honest walk-forward result is now **18.2% a year, Sharpe 1.40, worst drawdown 12.3%**
  (2020-03-04 to 2026-12-02), audit score **76 (grade B)**. The earlier 18.0% (score 79) and the
  intermediate 23.8% (score 80) both used a coin list chosen with hindsight.
- **Survivorship bias was real and large:** trading today's 12 large coins over the past is worth about
  5.5 percentage points a year that a trader at the time could not have had. The bot now trades a universe
  chosen day by day from what was most traded *then*, including coins that later collapsed or were delisted.
- **Position sizing now accounts for correlation.** The old sizing ran the portfolio at about half its
  stated volatility budget.
- **The circuit breaker and trailing stop are backup only.** The full-history backtest trips the breaker
  once (May 2020), and in injected crashes the trend and market filters sell first. A one-day gap is the
  real risk limit. *(Corrected: this said history never tripped the breaker.)*
- **The result is borderline significant once all attempts are counted:** 43 method variants had been
  tried; the Sharpe ratio cleared the luck threshold with 92% probability (95% wanted). *Update:* after the
  seven ideas below (23 more variants, 67 attempts) it is 89%, and 88.9% after the strategy-selector
  check (71 attempts).
- **Seven candidate methods were tested; none was adopted** (see "Trading methods tested" below).
  *Update 7 December 2026: tranches (K = 3) was adopted later, after the after-tax check, and the design
  was frozen again (see the README).* The most
  useful by-product: trading at a different hour of the day moves the walk-forward Sharpe between 1.19 and
  1.52, partly because calibration picks a different stop at each hour.
- **Ranking coins adds nothing.** On the honest universe, momentum rank does not predict next-week returns.
  The edge comes from *when* to be invested, not *which* coins.
- **No unseen data is left.** Every past day has been looked at while designing. Only a frozen design and
  paper trading can give a clean test from here.

## Starting point

The bot holds coins whose trend is up while Bitcoin's trend is up, ranks them by volatility-adjusted
momentum, sizes positions to a volatility budget, and uses a trailing stop, a drawdown circuit breaker and
a hard halt. Spot only, long only. Two other ideas had already been tested and rejected (a dip-buying
sleeve; the spot-plus-short-futures funding trade, see [funding-trade-decision.md](funding-trade-decision.md)).

Audit before this review (fixed list of 12 coins): walk-forward 18.0% a year, Sharpe 1.62, worst drawdown
10.6%, 726 days without a new high, 3.7% in total over the last two years, 11% of capital invested on
average, score 79.

## Changes made

### 1. Sizing that accounts for correlation (adopted)

Each of the `top_k` slots was given `target_vol / top_k` as if the coins always moved in lockstep. Average
daily correlation since 2021 is about 0.55, so the portfolio ran at about 10% volatility against a 20%
budget. The basket is now scaled using the last 90 days of correlations, so that with all slots filled at
full conviction its volatility equals `target_vol` (`risk.sizing`, `risk.corr_window`).

Fixed list, full history:

| Sizing | Growth per year | Volatility | Worst drawdown | Sharpe | Average invested |
|---|---|---|---|---|---|
| Coins treated as perfectly correlated (old) | 16.0% | 10.1% | 10.6% | 1.52 | 11.3% |
| Measured correlations (new) | 20.1% | 12.1% | 12.9% | 1.57 | 13.5% |

This mostly buys more return with more risk; the Sharpe ratio barely moves. `"sizing": "independent"`
restores the old behaviour.

### 2. Staged trailing stop (tested, rejected)

Averaging the stop over several distances, the way the moving averages are averaged (sell a third at each
of three levels), was worse than a single stop every time:

| Stop | Growth per year | Sharpe |
|---|---|---|
| None | 19.1% | 1.51 |
| Single 20% (kept) | 20.1% | 1.57 |
| Single 30% | 20.6% | 1.60 |
| Staged 10/20/30% | 17.0% | 1.56 |
| Staged 15/25/35% | 18.4% | 1.59 |
| Staged 20/30/40% | 17.8% | 1.49 |

Partial exits leave a reduced position that keeps falling. The code was removed again.

### 3. Crash tests (added to the audit)

Because history barely tested the breaker (one trip, May 2020), the audit now injects crashes on the three days the strategy
held the most (on the current universe: 27 Jul 2025, 4 Mar 2024, 27 Oct 2020, with 73%, 57% and 56%
invested) and measures the largest fall in equity over the next 60 days:

| Injected crash | All protections on | Breaker off | Stop off | Everything off |
|---|---|---|---|---|
| Every coin −8% a day for 6 days (−39%) | 9.7% | 9.7% | 9.9% | 9.9% |
| Largest holding only, same slide | 5.3% | 5.3% | 5.3% | 5.3% |
| Every coin −35% in one day | 22.5% | – | – | 22.5% |

The trend and market filters sell before the breaker or stop fire. The protections stay as backup – they
cost nothing in history, and live the loss limits are also checked every poll, which a daily backtest
cannot show. **The gap case is what should limit how much is invested:** at the highest exposure seen in
history a single bad day would cost over a fifth of the account.

### 4. Point-in-time coin universe (adopted, now trading)

`python -m cryptobot universe` lists every USDT pair Binance has ever archived (774, delisted ones
included), downloads their daily candles, and excludes stablecoins (including UST, which later lost its
peg), fiat, wrapped and staked tokens, leveraged tokens and tokenized shares. It keeps every coin that was
ever among the 30 most traded by 90-day median volume: **186 candidates, 38 of them no longer trading**.
A ticker that was delisted and reused for a different token is split in two (LUNA before and after its
2022 collapse; FTT likewise). Each day the bot may trade the 12 most-traded candidates *at that time*.
A coin whose data stops is sold at its last price.

| Coins chosen by | Walk-forward growth | Worst drawdown | Sharpe |
|---|---|---|---|
| Today's fixed list of 12 (hindsight) | 23.8% | 12.9% | 1.72 |
| Point-in-time universe (now trading) | **18.2%** | **12.3%** | **1.40** |

`universe_mode` is now `"dynamic"`. The bot can buy any coin among the 12 most traded at the time,
memecoins included, if it passes the trend, momentum, 200-day history and volume filters. Rerun
`universe` about monthly so newly listed coins can become candidates.

### 5. Research hygiene (added)

- **Trial log** – every `analyze` run appends to [research/trials.jsonl](../research/trials.jsonl) with a
  fingerprint of the method (strategy code ignoring comments, plus every result-affecting setting).
- **Counting attempts** – `research.prior_trials = 41` covers variants tried before the log existed:
  2 designs (single windows vs ensemble), 13 dip-buying variants, 18 funding-trade variants and 8
  sizing/stop variants measured in this review. With the 2 logged fingerprints that is 43.
- **Deflated Sharpe ratio** – the audit now asks whether the walk-forward Sharpe beats what the best of
  43 tries would show by luck (about 0.85). It replaces the plain t-statistic in the score.
- **Design freeze** – `python -m cryptobot freeze` records the method fingerprint and date. Walk-forward
  results after that date are reported as the unseen test and compared with what resampled history says
  to expect over the same number of days. Changing the method afterwards voids the holdout.
- **Fading-edge check** – after 30 days, a paper (or live) result worse than 95% of comparable historical
  periods is flagged.

### Smaller fixes

- Price files are written atomically, so an interrupted download cannot leave half a file.
- The paper and live trader ask for current prices only for coins that still trade (a delisted symbol
  made the whole request fail).
- The data-quality finding summarises instead of listing every coin; the full list is in `analysis.json`.
- 8 new tests (20 in total): correlation sizing, point-in-time membership without look-ahead, splitting a
  reused ticker, selling a coin whose data stops, deflated Sharpe, fingerprint and freeze.

## Where it stands now

Point-in-time universe, walk-forward 2020-03-04 to 2026-12-02:

| Year | Strategy | BTC buy & hold |
|---|---|---|
| 2020 | +23.1% | +230.5% |
| 2021 | +55.9% | +59.8% |
| 2022 | −2.2% | −64.2% |
| 2023 | +16.3% | +155.6% |
| 2024 | +25.8% | +121.3% |
| 2025 | +5.8% | −6.3% |
| 2026 (to 2 Dec) | +6.5% | −32.8% |

| Measure | Value |
|---|---|
| Growth per year / volatility | 18.2% / 12.5% |
| Sharpe / t-statistic | 1.40 / 3.64 |
| Deflated Sharpe (43 attempts; 89% after the 23 variants tested below, 67 attempts) | 92% |
| Worst drawdown / longest time without a new high | 12.3% / 731 days |
| Average invested / days with any position | 12.3% / 54% |
| Resampled year: chance of a loss / 5th percentile | 12.9% / −5.9% |
| Momentum rank vs next-week return | −0.019 (t = −1.64) |

Score by category: growth 73, steadiness 51, risk control 86, robustness 94, independence from luck 93,
predictive power 50. Biggest winners by coin: BNB, SOL, BTC, ETH, DOGE, XRP. Biggest losers: UNI, OP, WLD,
DOT, HBAR, NEAR.

Open findings in the audit: the long flat stretch (serious), coin ranking without predictive power
(serious), significance short of 95% after counting attempts, and no unseen data until the design is
frozen.

*Update (later on 3 December):* the predictive-power check now measures only each day's universe members
(about 12 coins) instead of every coin with price data (about 118). On the coins the bot actually ranks,
rank correlation with the next week's return is +0.036 (t 1.99), so the ranking finding drops from serious
to a warning. Predictive power 50 → 83, independence from luck 93 → 91 (71 attempts counted), overall
score **77.5 (grade B)**. The method itself is unchanged (same fingerprint).

## Trading methods tested (none adopted)

The list from the initial review, each built behind a switch on its own branch and measured with one
shared harness against the baseline (walk-forward 18.2%, Sharpe 1.39, worst drawdown 12.4%). Bar for
adoption: about +0.05 walk-forward Sharpe, no more than 2 points of extra drawdown, holding up with doubled
costs and fills a day late, not carried by one year, and no explosion in orders. Variants were declared
before any result was seen. Full write-ups: [research/experiments/](../research/experiments/README.md).

| # | Idea | Variants | Best walk-forward Sharpe | Verdict |
|---|---|---|---|---|
| 1 | Threshold rebalancing BTC/ETH/cash, braked by the BTC filter | 4 | 1.40 | Rejected. The brake is the trend method's own filter, so the sleeve holds coins on only 3% of the days the trend method is in cash; it adds BTC/ETH on the same signal and does not improve 2022, 2025 or 2026. |
| 2 | Funding rates as a crowding signal (trim only) | 4 | 1.36 | Rejected. High funding barely precedes weak returns in this data, and it was never high in the flat years. Funding data had to be downloaded again (it had not been kept). Open interest (free from Sep 2020, BTC only) and stablecoin supply (free but revised) could be tested; not done, as they measure the same crowding. |
| 3 | Strength relative to Bitcoin | 3 | 1.31 | Rejected. Ranking against BTC predicts next-week returns no better (−0.037); ETH/BTC rotation 1.22; the suggested equal-risk basket of all eligible coins 1.18. |
| 4 | Trading-time tranches | 3 | 1.44 (K=6) | Not adopted; a judgement call. Gives about the average hour's result with the "which hour" lottery removed (drawdown 14.5% against 14.0% for the mean hour; 00:00's 12.4% was among the luckiest). No return edge, six times the orders at 1/6 the size (fees +8%; after tax at 37% the split costs 0.17-0.22 points a year, see research/experiments/tranches-tax.md), live side not built. |
| 5 | Donchian breakouts as a second voice | 2 | 1.41 | Rejected. Correlates 0.83 with the moving-average signal; mostly makes the method more cautious. |
| 6 | 4-hour candles for exits | 4 | 1.38 | Rejected. About 45% of intraday stop-outs are whipsaws; the tail gain reverses with higher costs. |
| 7 | Short futures trend-following (simulation only) | 3 | ≤1.37 combined | Rejected. Fills 2022 and 2026 but gives it back in 2021, 2023 and 2024; no better than cash; gives up "cannot go below zero". |
| 8 | Covered calls, grid bots, arbitrage, market making | – | – | Ruled out without building, for the reasons given in the initial review. |

What came out of it:

- **The hour of day matters.** The unchanged method on daily candles closing at 00, 04, 08, 12, 16 and 20
  UTC gives walk-forward Sharpe 1.19–1.52 and growth 15.3–21.5%. Much of that is calibration choosing a
  different stop at different hours: with fixed parameters, full-history growth is 16.3–18.6% and Sharpe
  1.30–1.42, but worst drawdown still ranges 12.3–17.1%. 00:00 (current) is 4th of 6 on walk-forward growth
  and 2nd best on drawdown. The audit's earlier clue that filling a day late helps was luck: at other hours
  the same delay changes growth by −1.4 to +1.7 points. The spread is not a hard threshold for a
  same-hour comparison, but a candidate's gain is more believable if it holds at most hours.
- **The live breaker check differs from the backtest.** Live checks loss limits on live prices every poll.
  Estimated on 4-hour candles with the trader's rule, that costs about 1.1 points a year over full history, almost all from one
  extra trip on 19 October 2023, and cuts the loss from a 35% fall spread across one day from about 22% to
  13%. Not changed; listed under open items.
- **Fewer orders is worth its own test.** The breakout variants cut orders by 10–22% as a side effect;
  after Danish tax that matters more than fees suggest. A wider rebalance band would test it directly
  (one more counted attempt).
- **A strategy selector does not help.** With perfect hindsight, picking the best of these strategies
  each year would add 8.6 points a year long-only, but only by knowing the market's direction in advance;
  a real selector (hold last period's winner) makes 11–13% a year, below the current method.
  See [selector-oracle.md](../research/experiments/selector-oracle.md).
- **Trial count:** 23 variants (diagnostic and control runs not counted), `research.prior_trials`
  41 → 64, 67 attempts in total, deflated Sharpe 92% → 89%. The selector's 4 settings bring it to 68
  (71 attempts, 88.9%). The audit score was not recomputed; the method
  fingerprint is unchanged. Code is kept on local branches `experiment/<name>`.

## Other improvements still open

**Live execution** (none of it has been run against a real exchange):

- **Risk of placing orders twice** – in `Trader.run_once` orders go out before state is saved; a crash in
  between makes the next cycle repeat the decision. Reconcile cash and holdings against exchange balances
  at the start of each cycle.
- **Fees paid in BNB are ignored** – `LiveBroker.execute` only counts fees in the coin or the quote
  currency, so the ledger drifts with Binance's BNB fee discount.
- **Live loss limits are stricter than the backtest** – the intraday check updates the equity peak every
  30 minutes; the backtest uses daily closes.
- **`resume` lowers the capital floor** – it resets `initial_capital` to current equity, so after one halt
  the 80% floor protects only about 60% of the original money.
- **Recalibration without review** – the trader rewrites `model.json` every 90 days without rerunning the
  audit.
- **No alerts** on a halt, an emergency exit or repeated failed cycles.
- **No price protection** – market orders only, and backtest slippage is a flat 0.05% regardless of coin or
  size. More relevant now that the universe includes smaller coins.

*Update 3 Dec 2026:* all of the above are addressed in code and covered by offline tests against a
simulated exchange (`tests/test_live_safety.py`); see "Going live" and "Trading costs in the backtest" in
the README. The live path is still untested against a real exchange. The backtest now uses square-root
market impact, which changes the method fingerprint.

**Housekeeping:**

- The folder is not a git repository, so nothing records which change moved the score.
- No tests yet for the live broker, partial fills, the intraday emergency exit or the data module.
- Backtests are before tax; with about 530 trades since 2018 and 7.6× turnover a year, after-tax results
  could look quite different. *Measured 3 Dec 2026* (`python -m cryptobot tax`, Danish private-person rules
  from skat.dk): 18.1% a year before tax in DKK becomes 4.6–6.4% with gains taxed at 53%, depending on
  whether USDT counts as crypto, and 10.3–11.2% at 37%. The rate does most of the damage. The gross rule
  (no netting of losses against gains, losses worth 26%) halves what is left at 53%. Turnover now matters
  far more than the fee figure shows. See "After tax" in the README.

## Limits of the measurement

- The candidate list is limited to coins Binance listed against USDT. Coins that were large elsewhere but
  never traded there are missing, and early years (2017–2019) had few USDT pairs.
- Ranking by Binance volume is not ranking by market value; promotions and wash trading can inflate volume.
- A coin whose data stops is assumed sold at its last close. In reality there is usually an announcement
  first (better) or trading halts in a crash (worse).
- Renamed coins (MATIC to POL, EOS to A) are treated as sold at the last price, not swapped.
- The crash scenarios are invented shapes on three dates; they show how the rules react, not how likely
  such crashes are.
- The deflated Sharpe uses the sampling spread of Sharpe ratios under "no skill" because the earlier
  attempts' own figures are not all recorded; the 41 prior attempts are an estimate.
- Still seven years with one large bull market, as before.

## Next steps

1. **Decide when to freeze.** Until then no data is unseen. Freezing now locks the current design; any
   later change – including anything from the lists above – restarts the clock.
2. **Paper-trade the frozen design** and let the fading-edge check judge it after 30 days or more.
3. Fix the live-execution items before any real money, starting with balance reconciliation, BNB fees and
   alerts.
4. Treat new trading methods as experiments with a cost: each one tried is counted. The seven listed in
   the review have now been tried and rejected (see above).
5. Decide whether the backtest should model the live intraday breaker check, or the trader should check
   only on daily closes, so that what is tested is what runs.

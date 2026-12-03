# Strategy review: findings and changes

**Date:** 3 December 2026
**Status:** changes made; design **not yet frozen**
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
- **The circuit breaker and trailing stop are backup only.** History never tripped the breaker, and in
  injected crashes the trend and market filters sell first. A one-day gap is the real risk limit.
- **The result is borderline significant once all attempts are counted:** 43 method variants have been
  tried; the Sharpe ratio clears the luck threshold with 92% probability (95% wanted).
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

Because history never tripped the breaker, the audit now injects crashes on the three days the strategy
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
| Deflated Sharpe (43 attempts) | 92% |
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

## Trading methods not yet considered

From the initial review, roughly in order of fit with spot-only, long-only trading. **Each one tested is
another attempt** and lowers the deflated Sharpe ratio; test only what would be adopted if it worked.

1. **Threshold rebalancing between a few coins and cash** – earns a little in sideways markets, where the
   trend method sits idle. Needs the Bitcoin trend filter as a brake in long declines.
2. **Funding rates as a crowding signal** – very high funding tends to precede weak returns; use it to
   trim exposure. The data was already collected for the funding-trade study; no futures account needed.
3. **Strength relative to Bitcoin** – rank by return against BTC, or rotate BTC/ETH on the ratio's trend.
   Now more relevant: the current ranking has no predictive power on the honest universe.
4. **Several trading-time tranches** – the audit showed results move noticeably with fill timing.
5. **Breakout entries and exits** (Donchian channels) as another voice in the ensemble.
6. **Faster candles for exits only** (4-hour or 1-hour).
7. **Short or futures trend-following for bear markets** – would fill 2022-type years but gives up the
   "cannot go below zero" guarantee.
8. Poor fits, noted only to rule them out: covered calls (cap the upside where this method earns), grid
   bots (close to the rejected dip-buying), arbitrage and market making (not workable at retail speed).

A simpler option the audit itself suggests, given that ranking adds nothing: hold a broader equal-risk
basket of all eligible coins when the market filter is on.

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
4. Treat new trading methods as experiments with a cost: each one tried is counted.

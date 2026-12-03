# cryptobot

A rule-based crypto trader that runs unattended, plus tools that audit its own method.
No AI or machine learning: every decision is plain arithmetic on past prices that you can read in
[cryptobot/strategy.py](cryptobot/strategy.py).

**It starts in paper mode** (simulated money, real prices). Nothing touches a real account until you
deliberately switch it on.

## Quick start

```powershell
python -m cryptobot universe   # one-off: every coin Binance ever listed -> point-in-time candidate list (a few minutes)
python -m cryptobot fetch      # download daily price history (public Binance data, no account needed)
python -m cryptobot fit        # calibrate on history + walk-forward validation -> model.json
python -m cryptobot analyze    # score the method, list its problems -> reports/report.html
python -m cryptobot run        # start the trader (paper mode); Ctrl+C to stop
python -m cryptobot status     # account, holdings, risk state
```

Other commands: `backtest`, `run --once`, `resume`, `live-check`, `universe` (build the point-in-time
coin list), `freeze` (mark the design final). Tests: `python -m unittest discover -s tests`.

Needs Python 3.10+ with `numpy` and `pandas`.

## How it decides what to buy

Once per day, after the daily candle closes:

1. **Market filter** – is Bitcoin above its long moving average? If not, hold cash only.
2. **Coin filter** – a coin is buyable if it is above its own moving average, has positive momentum,
   enough history and enough trading volume.
3. **Ranking** – buyable coins are ranked by momentum divided by their own volatility; the top few are held.
4. **Sizing** – each position is sized so it contributes an equal slice of a fixed volatility budget
   (`risk.target_vol`). Wild coins get less money, calm coins more. The basket is then scaled using how
   the chosen coins have moved together over the last 90 days (`risk.sizing = "correlation"`), so that
   with all slots filled at full conviction its volatility is `target_vol`. Unfilled slots and lower
   conviction stay in cash, so actual volatility is usually well below the target.
5. **Exits** – a coin is sold when it drops out of the filter/ranking or falls a set percentage from its
   peak since purchase (trailing stop).

Steps 1–3 are not run with one moving-average length but with a whole range of them (an *ensemble*),
and the answers are averaged into a conviction between 0 and 1 that scales the position. So the bot eases
in and out of the market instead of flipping on one arbitrary threshold. The audit is why: tuning a single
window length added nothing on unseen data, while averaging across them raised the method score from 64
to about 79.

The number of coins and stop distance are **calibrated on historical data** by `fit`:
every combination in a small grid is backtested, and the one with the best growth per unit of drawdown
is chosen, preferring settings whose neighbours also do well. `fit` validates this *walk-forward* —
parameters are always chosen using only data from before the period they are judged on. To tune single
windows instead, list alternatives in `grid` in `config.json` (e.g. `"trend_window": [50, 100, 150]`).

The December 2026 review – findings, changes, current figures and what is still open – is in
[docs/strategy-review-2026-12.md](docs/strategy-review-2026-12.md).

### Adopted: sizing that accounts for correlation (December 2026)

The old sizing gave each slot `target_vol / top_k` as if the coins always moved in lockstep. They don't
(average daily correlation about 0.55 since 2021), so the portfolio ran at about 10% volatility against a
20% budget. Sizing now uses the last 90 days of correlations. Full history, fixed coin list:

| Sizing | Growth per year | Volatility | Worst drawdown | Sharpe | Average invested |
|---|---|---|---|---|---|
| Coins treated as perfectly correlated (old) | 16.0% | 10.1% | 10.6% | 1.52 | 11.3% |
| Measured correlations (now) | 20.1% | 12.1% | 12.9% | 1.57 | 13.5% |

This takes a little more risk for proportionally more return, not a better strategy; set
`"sizing": "independent"` in `risk` for the old behaviour. Walk-forward after the change: 23.8% a year,
Sharpe 1.72, worst drawdown 12.9%.

### Tried and rejected: a staged trailing stop

Averaging the stop over several distances, the way the moving averages are averaged (sell a third of a
position at each of three levels), was worse than a single stop in all three versions tried
(15/25/35%: 18.4% a year; 10/20/30%: 17.0%; 20/30/40%: 17.8%; single 20% stop: 20.1%; no stop: 19.1%).
Partial exits leave a reduced position that keeps falling. The single stop stays, tuned by `fit`.

### Tried and rejected: a dip-buying sleeve for sideways markets

To earn something while the trend rules sit in cash, a second "buy sharp drops, sell the bounce" sleeve
was tested on the same history (December 2026). Thirteen variants: 2/3/5-day drops, two thresholds,
1–5 day holds, with and without requiring the coin to be in its own uptrend or the market to be weak.
None had a usable edge: Sharpe ratios between −0.15 and 0.40, t-statistics all below 1.2, results that
flip sign between years, and profits that vanish when costs are doubled. Combined with the trend method
they left its Sharpe ratio unchanged or lower. It was therefore **not** added.

### Measured, not built: spot plus short futures (collecting funding)

Holding a coin and shorting the same amount in perpetual futures was simulated on Binance funding-rate
history (2019–2026) as a separate, isolated pool: a share of the pool is traded, the rest is margin
behind the short. Costs, rebalancing and liquidation against the daily mark-price high were modelled
in a simplified daily simulation, not in this bot's backtester.

| Share of pool traded | BTC + ETH: growth per year | Liquidations | 2022 | 2025 | 2026 |
|---|---|---|---|---|---|
| 10% | 1.2% | 0 | 0.03% | 0.4% | 0.1% |
| 33% | 4.0% | 0 | 0.09% | 1.4% | 0.4% |
| 50% | 6.1% | 0 | 0.12% | 2.1% | 0.7% |

Nearly all of it was earned in 2020–2021. In the years the trend method was flat (2022, 2025, 2026) it
earned close to nothing, so it does not fill those gaps. Across all 12 coins the 10% size also had no
liquidations, but 33% had 2 and 50% had 6–8, from altcoins that more than doubled within a day. It needs
derivatives and removes the "cannot go below zero" guarantee for that pool.

It was therefore left out. The full reasoning, method and figures are in
[docs/funding-trade-decision.md](docs/funding-trade-decision.md).

(The funding and cash-interest figures in this section were measured before the sizing change above.)

What does shorten the flat stretches is interest on the idle cash (about 89% of capital on average).
The bot does not arrange this and it carries its own counterparty risk, but as a what-if, 3% a year on
idle cash would have lifted growth from 16.0% to 19.1% a year and cut the longest flat stretch from
726 to 437 days.

### Modelling interest on idle cash (`cash_yield`)

If you really do earn interest on the balance the bot is not using, set `"cash_yield"` in `config.json`
to the yearly rate (`0.03` = 3%). Backtests, calibration, the audit and paper trading then credit it daily
on unused cash. It is an assumption, not something the bot does: live mode never credits it, the audit
flags it as a warning and shows the result with the interest removed, and with the default of `0` the
audit shows a 3% what-if row under stress tests instead. Rerun `fit` after changing it.

## Protection against losses

No trading system can guarantee it never loses money. What this one does guarantee structurally:

- **Spot only, long only, no leverage.** It only spends cash it has and only sells coins it holds, so the
  account cannot go below zero or into debt.
- **Circuit breaker** – if equity falls `breaker_drawdown` (12%) below its recent peak, everything is sold
  and the bot waits `breaker_cooldown_days` in cash.
- **Hard halt** – if equity falls `halt_drawdown` (25%) below its all-time high, or below `capital_floor`
  (80%) of starting capital, everything is sold and trading stops until you run `resume`.
- Loss limits are checked every cycle with live prices, not just once a day.
- At most `max_weight` per coin and `max_exposure` invested in total.

History never once tripped the circuit breaker, so the audit injects crashes on the days the strategy
held the most and measures the loss with each protection switched off in turn (see "Crash tests" in the
report). Result so far: the trend and market filters sell before the breaker or stop fire, so the
protections change the loss by under one percentage point (a 39% market-wide slide over six days cost
about 9.5% with them and 10.0% without). They stay as cheap backup; live, loss limits are also checked
every poll, which the daily backtest cannot show. A single-day gap of 35% would cost about 23% at the
strategy's highest historical exposure – no rule acts within a day.

Limits are in [config.json](config.json). A sudden gap can still carry a loss past a limit before the bot
can sell.

## The audit (`analyze`)

Produces a 0–100 score in six categories and a ranked list of issues, in the console and in
`reports/report.html`. It checks, among other things:

- walk-forward (out-of-sample) performance vs. fitted performance → overfitting
- whether calibration beats picking parameters at random
- neighbouring parameters → fragile tuning
- double/triple costs, orders filled a day late, breaker and stops switched off
- share of profit from the 10 best days, one coin, one year, five trades → luck
- first half vs. second half of the test period, last 1–2 years → fading edge
- resampled history (block bootstrap) → chance of a losing year or of hitting the hard halt
- whether the score actually predicts next-week returns
- crashes injected on the days the strategy held the most → do the breaker and stops actually limit losses
- the same walk-forward on a point-in-time coin universe that includes delisted coins → survivorship bias
- how many method variants have been tried, and whether the result survives that (deflated Sharpe ratio)
- results since the design was frozen (`freeze`) → the only data not seen while designing
- once the bot has run for two weeks: actual results vs. what the backtest says for the same days, and
  whether they fall inside what history predicts

Read the report before trusting the strategy with money, and re-run it periodically.

### Research hygiene: counting attempts, keeping a holdout

Every time a backtest result leads to a design change, the history used for it stops being a fair test.
Two files in `research/` keep track of that (keep them; they are not regenerated):

- `trials.jsonl` – each `analyze` run adds a line with a fingerprint of the method (the strategy code,
  ignoring comments, plus every setting that changes results) and its headline figures. The number of
  distinct fingerprints, plus `research.prior_trials` in the config for variants tried before the log
  existed, is how many attempts the significance test corrects for.
- `freeze.json` – written by `python -m cryptobot freeze` once the design is final. Walk-forward results
  after that date are reported separately as the unseen test, and compared with what resampled history
  says to expect over the same number of days. Changing the method afterwards voids the holdout and the
  audit says so; run `freeze` again only if you accept starting the clock over.

Paper trading is checked the same way: after 30 days, a result worse than 95% of comparable historical
periods is flagged as a sign the edge has faded.

### The coin universe and survivorship bias

The default coin list is 12 coins that are large today, which flatters any backtest: coins that were large
and then collapsed (LUNA, FTT, ...) are missing. `python -m cryptobot universe` downloads every USDT pair
Binance ever listed, delisted ones included (about 770; takes a few minutes), drops stablecoins, fiat,
wrapped and leveraged tokens, and keeps every coin that was ever among the 30 most traded. A ticker that
was delisted and later reused (LUNA) is split into two coins. From then on the audit also runs the
walk-forward on a *point-in-time* universe – each day, the 12 most-traded coins at that time – and shows
the difference. A coin whose data stops is sold at its last price.

**This is the universe the bot trades** (`"universe_mode": "dynamic"` in [config.json](config.json)), so
what is audited is free of hindsight about which coins survived. It can buy any coin that is among the 12
most traded at the time, memecoins included, as long as it passes the trend, momentum, history (200 days)
and volume filters. Rerun `universe` now and then (monthly is plenty) so newly listed coins can become
candidates. Set `universe_mode` back to `"fixed"` to trade only the `universe` list; the audit then shows the
point-in-time result next to it.

First measurement (3 December 2026, 186 candidates, 38 of them no longer trading): walk-forward growth
18.2% a year with the point-in-time universe versus 23.8% with today's fixed list (Sharpe 1.40 vs 1.72).
About 5.5 percentage points a year of the fixed-list result comes from knowing which coins survived.
After switching to the dynamic universe the audit scores 76 (grade B). Two findings sharpen: ranking coins
by momentum no longer predicts next-week returns at all (rank correlation −0.02), and after counting 43
attempts the Sharpe ratio clears the luck bar with 92% probability, short of the 95% wanted.

## Running by itself

`python -m cryptobot run` loops forever: every `poll_minutes` it checks loss limits, and when a new daily
candle has closed it rebalances. It recalibrates every `refit_days`. State is saved after every cycle in
`state/`, so it can be stopped and restarted freely; activity is logged to `state/bot.log` and
`state/trades.csv`.

To have Windows run it without a terminal open, schedule single cycles instead:

```powershell
schtasks /Create /TN cryptobot /SC HOURLY /TR "cmd /c cd /d C:\Code\Misc\Crypto && python -m cryptobot run --once"
```

## Going live (real money)

The live connector uses [ccxt](https://github.com/ccxt/ccxt) and **has not been tested against a real
exchange account**. Paper-trade first, then start with a small `initial_capital`.

1. `pip install ccxt`
2. Create an exchange API key with **spot trading only – withdrawals disabled**.
3. Set environment variables `CRYPTOBOT_API_KEY`, `CRYPTOBOT_API_SECRET` (and `CRYPTOBOT_API_PASSWORD`
   if your exchange uses one). Keys are never read from or written to files.
4. In `config.json` set `live.exchange`, `live.trade_quote` and `initial_capital` (the budget the bot may
   use; it keeps its own ledger and leaves the rest of the account alone).
   In the EEA, USDT pairs may be unavailable – use `USDC` or `EUR`.
5. `python -m cryptobot live-check` – read-only: confirms the keys work and which coins are tradable.
6. Set `live.mode` to `"live"` and environment variable `CRYPTOBOT_CONFIRM_LIVE=yes`, then `run`.

## Files

| Path | Purpose |
|---|---|
| `config.json` | Your settings (anything omitted falls back to defaults in `cryptobot/config.py`) |
| `model.json` | Parameters chosen by `fit`, with the walk-forward evidence |
| `cryptobot/strategy.py` | Signals, position sizing, risk limits – shared by backtest and trader |
| `cryptobot/backtest.py` | Historical simulation with fees and slippage |
| `cryptobot/optimize.py` | Calibration and walk-forward validation |
| `cryptobot/analysis.py`, `report.py` | Audit, scoring, HTML report |
| `cryptobot/universe.py` | Point-in-time coin universe (survivorship check) |
| `cryptobot/research.py` | Trial log, method fingerprint, design freeze |
| `research/` | `trials.jsonl` and `freeze.json` – keep these |
| `cryptobot/trader.py`, `broker.py` | Unattended loop; paper and live execution |
| `data/`, `state/`, `reports/` | Price cache, bot state and logs, audit output |

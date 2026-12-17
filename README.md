# cryptobot

A rule-based crypto trader that runs unattended — and, more to the point, a harness for testing
whether a trading rule is real or just fitted to the past.

The interesting part isn't the returns. It's the audit: every idea is declared in writing before
any number is seen, tested against a frozen holdout with a fixed baseline, and counted as one of
the trials. Ideas that fail are written up as carefully as the one that passed. 118 attempts are
counted; the deflated Sharpe ratio, which corrects for how many things were tried, is the number
that matters.

The method itself is plain arithmetic on past prices — no machine learning — and readable in
[cryptobot/strategy.py](cryptobot/strategy.py). It starts in paper mode (simulated money, real
prices); nothing touches a real account until you switch it on.

The audit also runs on a Claude Code workflow: project skills (`experiment`, `freeze`,
`count-trials`) and rules in [CLAUDE.md](CLAUDE.md) that enforce declare-first, branch-per-experiment
and trial counting on the agent doing the work.

- **Headline:** walk-forward Sharpe 1.72, worst drawdown 12.9%, 118 trials counted
- **Method:** trend filter, momentum ranking, vol-targeted sizing, trailing stop
- **Tests:** `python -m unittest discover -s tests`
- **Data:** public Binance candles; nothing is committed



The rest of this file is the log: the model, the adopt/reject decisions, and what was tried and
rejected.

## Quick start

```powershell
python -m cryptobot universe   # one-off: every coin Binance ever listed -> point-in-time candidate list (a few minutes)
python -m cryptobot fetch      # download daily candles and 4-hour bars (public Binance data, no account needed)
python -m cryptobot fit        # calibrate on history + walk-forward validation -> model.json
python -m cryptobot analyze    # score the method, list its problems -> reports/report.html
python -m cryptobot run        # start the trader (paper mode); Ctrl+C to stop
python -m cryptobot status     # account, holdings, risk state
python -m cryptobot tax        # after-tax estimate, private person or company (Danish rules; not tax advice)
```

Other commands: `backtest`, `run --once`, `resume [--rebase]`, `live-check`, `universe` (build the point-in-time
coin list), `freeze` (mark the design final). Tests: `python -m unittest discover -s tests`.

Needs Python 3.11+ with `numpy` and `pandas` (`pip install -r requirements.txt`; versions are pinned to the ones
the tests and the audit last ran with, so upgrade on purpose).

## How it decides what to buy

Once per day, after the daily candle closes (with tranches, three times a day for a third of the money
each; see "Adopted: three trading-time tranches" below):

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

### Adopted: three trading-time tranches (December 2026)

The method used to decide once a day on the exchange's daily candle, which closes at 00:00 UTC. That hour
is arbitrary, and it matters: run on daily candles closing at six different hours, the same method made
15-21% a year walk-forward, with worst drawdowns from 12.3% to 17.1%
([tranches.md](research/experiments/tranches.md)). Now the money is split into three *tranches* of a third
each (`"tranches": {"count": 3}` in config.json). Each runs the same strategy on daily candles that close at
its own hour (00:00, 08:00 and 16:00 UTC, built from 4-hour bars), with its own loss limits, and the three
are added up. Walk-forward, on the same data:

| | Growth per year | Sharpe | Worst drawdown | Orders (full history) |
|---|---|---|---|---|
| One copy at 00:00 (before) | 18.1% | 1.39 | 12.4% | 2,136 |
| Three tranches (now) | 19.6% | 1.46 | 14.3% | 6,280 |

This is not a better strategy. It takes about the average hour's result instead of one hour's draw.
00:00 had one of the smallest drawdowns of the six hours (the average was 14.0%), so the drawdown is
larger than before. After tax at 37% it ends about half a point a year above 00:00 alone (10.75% against
10.21%; [tranches-tax.md](research/experiments/tranches-tax.md)). The cost is three times as many orders,
each a third of the size: the median order is about 176 USDT at 10,000 starting capital, and none in the
backtest is below the 10 USDT minimum. The trader replays real history book by book and matches the
backtest of each tranche to within 1e-6 (`tests/test_real_replay.py`). `"count": 1` gives the old single
copy.

The audit with tranches (8 December 2026, 118 attempts counted): score 76 (grade B), deflated Sharpe
88.8%. The design was then frozen again (fingerprint `1567ee9e8e74`): only results after 2026-12-05 are
unseen. Breaker rule C (above, "Protection against losses") changed the trader only, not the method.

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

### Tried and rejected: seven more ideas (December 2026)

The candidates listed in the strategy review were each built behind a switch and measured against the
same baseline (walk-forward Sharpe 1.39) with one shared harness. To be adopted, a variant needed about
+0.05 Sharpe without deeper drawdown, holding up with doubled costs and late fills. **Six did not; tranches was
a judgement call, not adopted then, and adopted later after the after-tax check (see above).** The code was not merged (it stays on local branches
`experiment/<name>`); details and figures are in [research/experiments/](research/experiments/README.md).

| Idea | Variants | Best walk-forward Sharpe | Main reason |
|---|---|---|---|
| Rebalancing BTC/ETH/cash | 4 | 1.40 | Braked by the same BTC filter, so it is only invested when the trend method already is |
| Funding rate as a warning | 4 | 1.36 | High funding barely precedes weak returns here, and it was never high in the flat years |
| Strength relative to BTC | 3 | 1.31 | No better at predicting returns; ETH/BTC rotation and an all-coin basket were worse |
| Trading-time tranches | 3 | 1.44–1.46 | About the average hour's result with the hour lottery removed; no return edge, 6x the (smaller) orders. **Adopted later as K = 3** (see above) |
| Donchian breakouts | 2 | 1.41 | Correlates 0.83 with the moving averages; mostly just holds less |
| 4-hour candles for exits | 4 | 1.38 | Whipsaws; the tail gain reverses with higher costs |
| Short futures in bear markets | 3 | ≤1.37 | Fills 2022, gives it back in bull-market rebounds; breaks "cannot go below zero" |

Covered calls, grid bots, arbitrage and market making were ruled out without building. The 23 variants
raise `research.prior_trials` to 64 (67 attempts with the logged ones), and the deflated Sharpe ratio falls
from 92% to 89%.

The tranche measurement is the most useful result: the same method run on daily candles closing at six
different hours gives walk-forward Sharpe ratios from 1.19 to 1.52. Much of that comes from calibration
picking a different stop at different hours (with fixed parameters, growth is 16.3–18.6% at every hour),
but worst drawdown still ranges 12.3–17.1%, and the audit's old clue that late fills help turned out to
be luck. A future idea is more believable if its gain holds at several hours.

**A selector that picks among these strategies does not help either**
([selector-oracle.md](research/experiments/selector-oracle.md)). With perfect hindsight it would, but only
by knowing in advance whether the market will rise (hold more) or fall (short or cash). A real selector
that holds last period's winner makes 11–13% a year long-only (Sharpe about 0.9–1.0), below the current
method's 18.2%. Its 4 settings bring `research.prior_trials` to 68 (71 attempts, deflated Sharpe 88.9%).

### Tried and rejected: short-term trades on strong signals only

Trades held 15 minutes to 3 days, taken only when a signal is unusually strong (a rise or crash on heavy
volume, coins lagging a strong BTC move, negative funding), were tested on 4-hour, 1-hour and 15-minute
candles ([short-term.md](research/experiments/short-term.md)). None passed. Holds of 4 hours or less lose
to the 0.30% round trip at every candle size; the best-looking 1–3 day trade (buying a crash) is the whole
market rebounding, and as a sleeve it lost 62% in 2022 and lowered the combined Sharpe from 1.39 to 1.26.
Finer candles did not help. Its 37 variants bring `research.prior_trials` to 105 (108 attempts, deflated
Sharpe 85.8%).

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
  `resume` restarts the drawdown limits from current equity but leaves the capital floor where it was,
  so repeated halts cannot wear it down. If equity is already at or below the floor, `resume` refuses;
  `resume --rebase` moves the floor down to 80% of current equity, and prints what that is as a share of
  the original capital (the original stays recorded in the state file and in `status`).
- Between daily candles the hard halt and the capital floor are checked every cycle with live prices; the
  circuit breaker acts on daily closes only, exactly as in the backtest (`live.intraday_limits = "halt"`).
  Checking the breaker between candles too (`"all"`) cut a fall spread over one day from about 22% to 13%
  in tests, but cost 0-1 point a year in history and made the bot trade differently from what is tested
  ([breaker-match.md](research/experiments/breaker-match.md)). The between-candles check only *reads* the
  peaks: the high-water marks move only on daily candles, so an intraday spike does not make the limits
  stricter than what was tested.
- At most `max_weight` per coin and `max_exposure` invested in total.
- **With tranches, every limit applies to each tranche on its own**, measured on that tranche's third of
  the money, exactly as in the backtest. A tranche that trips its breaker or halts sits in cash while the
  other two keep trading; `resume` clears only the halted ones, and only if all of them are above their
  floors.

The full-history backtest trips the circuit breaker once (May 2020; three times with doubled costs), so
the audit injects crashes on the days the strategy held the most and measures the loss with each protection switched off in turn (see "Crash tests" in the
report). Result so far: the trend and market filters sell before the breaker or stop fire, so the
protections change the loss by under one percentage point (a 39% market-wide slide over six days cost
about 9.5% with them and 10.0% without). They stay as cheap backup; live, the hard halt and capital floor are also
checked every poll, which the daily backtest cannot show. A single-day gap of 35% would cost about 23% at the
strategy's highest historical exposure – no rule acts within a day.

Until December 2026 the live bot also checked the breaker between candles, which made it differ a little
from what is tested. Estimated on 4-hour candles
with the trader's rule (December 2026; live polls every 30 minutes, so this is an approximation), checking the breaker between daily closes costs about 1.1 points a year over the full
history (15.2% instead of 16.3%), almost all from one extra trip on 19 October 2023. In exchange, a 35% fall
spread across one day costs about 13% instead of 22%; a gap that happens all at once is not helped. See
[research/experiments/intraday-exits.md](research/experiments/intraday-exits.md). Re-measured at six close
hours, that cost was 0 to 1 point and never a gain, so the trader now leaves the breaker to the daily close
and keeps only the halt and floor between candles ([breaker-match.md](research/experiments/breaker-match.md)).

Limits are in [config.json](config.json). A sudden gap can still carry a loss past a limit before the bot
can sell.

## Trading costs in the backtest

Every order pays the exchange fee (`costs.fee`, 0.1%) and slippage made of two parts:

- a fixed part, `costs.slippage` (0.05%), roughly half the bid-ask spread of a liquid coin;
- market impact, `costs.impact` × daily volatility × √(order value ÷ typical daily turnover). This is the
  square-root impact law: an order four times larger, relative to what the coin trades in a day, costs
  twice as much, and a coin twice as volatile costs twice as much. Turnover is the 30-day median of
  Binance volume in `data_quote`, and both inputs are known the day before the order. `impact: 0` gives
  the old flat slippage.

The coefficient of 1.0 is the conservative end of published estimates for large orders worked over a day;
a single order at the open may well move the price more. Turnover is measured on `data_quote` (USDT)
pairs: if you trade USDC or EUR pairs, their volume is usually far lower and the real impact higher.
Paper trading uses the same model; live orders are capped at `live.max_slippage` instead.

With the dynamic universe on 3 Dec 2026 data, average slippage per order is about 0.06% for a 10,000
account, 0.08% for 100,000 and 0.14% for 1,000,000. Growth falls from 16.4% a year with flat slippage to
16.3%, 15.1% and 13.8%. Most of that drop is not the slippage itself (0.06, 0.2 and 0.6 percentage points
a year): slightly higher costs push one or two drawdowns past the 12% circuit breaker, and the weeks in
cash cost more. The same happens with flat slippage of 0.06% instead of 0.05%, so the result sits close to
the breaker threshold.

## The audit (`analyze`)

Produces a 0–100 score in seven categories and a ranked list of issues, in the console and in
`reports/report.html`. It checks, among other things:

- walk-forward (out-of-sample) performance vs. fitted performance → overfitting
- whether calibration beats picking parameters at random
- neighbouring parameters → fragile tuning
- double/triple costs, orders filled a day late, breaker and stops switched off, a 10x and 100x larger
  account (market impact grows with order size)
- share of profit from the 10 best days, one coin, one year, five trades → luck
- first half vs. second half of the test period, last 1–2 years → fading edge
- resampled history (block bootstrap) → chance of a losing year or of hitting the hard halt
- whether the score actually predicts next-week returns
- crashes injected on the days the strategy held the most → do the breaker and stops actually limit losses
- the same walk-forward on a point-in-time coin universe that includes delisted coins → survivorship bias
- how many method variants have been tried, and whether the result survives that (deflated Sharpe ratio)
  → its own score, *overfitting*, kept apart from *independence from luck* so that the luck score does not
  fall just because more ideas were tried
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
  existed, is how many attempts the significance test corrects for. Only the *overfitting* score uses this
  count; *independence from luck* measures how concentrated the profit is and whether the edge is fading.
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

Rerun with square-root market impact (same day, 44 attempts): still 76 (grade B). At the 10,000 budget
walk-forward growth is 18.2% a year (Sharpe 1.39, worst drawdown 12.4%), the fixed list 23.7% (Sharpe
1.71), and the luck test still 92%. The new stress rows show the account-size cost: 15.1% a year at 10x
the budget and 13.8% at 100x, against 16.3% for the full-history baseline.

Audit change (3 December 2026, same method and data): the predictive-power check measured the score
against every coin with price data, about 118 a day, most of them never in the universe. It now measures
only that day's universe members (about 12), the coins the bot actually ranks. Rank correlation with the
next week's return goes from −0.019 (t −1.64) to +0.036 (t 1.99); predictive power 50 → 83, overall
score 75.8 → 77.5 (grade B). The finding stays as a warning: t is still below 2, and over the walk-forward
period alone (2020 on) it is weaker (+0.029, t 1.48 on the audit's weekly samples; an earlier quick check
with differently aligned weeks gave t about 0.9). The yardstick was changed after seeing both results, so
treat the higher score with that in mind. The 71 attempts already counted lower the luck test to 88.9%.

**Where the ranking predicts** ([ranking-diagnostic.md](research/experiments/ranking-diagnostic.md)): in
weeks when the BTC filter is fully on, and the bot is invested, the walk-forward rank correlation is
+0.094 (t 2.99; +0.071, t 2.09 without 2025); in the other weeks it is −0.017. The audit's weak figure is
mostly those cash weeks. The signal is uneven by year (about zero in 2023 and 2024), so the warning stays
and the method is unchanged. A measurement, not a variant; it looked at eight signals, which later
experiments should disclose.

## After tax (`tax`)

Everything above is before tax. `python -m cryptobot tax` reruns the backtest and books every order into a
FIFO ledger in DKK (ECB reference rates, cached in `data/`), under the rules in `tax` in the config. It is an
estimate, not tax advice. The defaults follow skat.dk's guidance for a private person in Denmark, read on
3 December 2026:

- each sale is taxed on its own: a gain as personal income (skat.dk: "op til 53 %"), a loss as a deduction
  worth about 26%, which assumes you have other income to use it against. Gains and losses are reported
  gross, so a loss on one sale does not offset a gain on another. The one exception skat.dk gives is a coin
  bought in one go from a zero holding and sold in parts with no new purchase between, within one year
  (`netting = "runs"`). The bot usually tops positions up, so that exception changes almost nothing here;
- a swap of one crypto asset for another is a sale. skat.dk does not name USDT. Treating it as ordinary
  crypto (`quote_is_asset`, the default) is an inference, and it makes **every buy also a sale of USDT**,
  whose DKK value moves with the dollar. Both readings are shown below;
- the tax for a year leaves the account in July of the next year, and later growth is scaled down by the
  same share.

Result on the full history (2018-03 to 2026-12, 8.7 years): 2,136 orders give 2,136 taxable sales (1,137 coin
sales and 999 USDT sales on buys). The "532 trades" count elsewhere is holding periods, not sales.

| Growth per year | USDT as crypto | USDT as money |
|---|---|---|
| Before tax (16.3% in USD) | 18.1% in DKK | 18.1% in DKK |
| After tax, gains at 53% (the ceiling) | 4.6% | 6.4% |
| After tax, gains at 45% | 7.5% | |
| After tax, gains at 37% | 10.3% | 11.2% |
| At 53%, if gains and losses could be netted per year | 9.5% | |
| Mark-to-market, 42% assumed, losses carried forward (not law) | 11.0% | |

The rate is the largest factor. At 53%, simply netting each year would take 18.1% to 9.5%. The gross
rule takes it from 9.5% to 4.6%. The coin sales have 356k DKK of gains against 170k of losses, and each loss
is worth 26% while each gain costs up to 53%. The USDT sales net to just +3.8k but contain 63k of gross
gains and 59k of gross losses, about 18k of tax on their own. Many small trims and stop-outs make this
worse, so turnover costs far more after tax than the fees suggest. Mark-to-market taxation of crypto, which
the Tax Law Council recommended in October 2024, has not been dealt with by Parliament according to
skat.dk's (undated) crypto page. ft.dk was not checked. Under it, turnover would hardly matter.

Not settled by skat.dk's pages: whether any threshold applies to the rubrik 58 deduction, and whether an
unused crypto loss can be carried forward. Not modelled: your actual marginal rate (set `gain_rate`, or
`--gain-rate 0.45`), the top-tax ceiling, and the fact that paying the tax out of the account means selling
holdings, which is itself a sale. `reports/tax_disposals_backtest.csv` lists every simulated sale.

The orders are captured from outside `backtest.py` (see `tax.backtest_with_fills`), so the method
fingerprint and the trial count are unchanged.

### As a company (`--entity company`)

`tax.entity = "company"` (or `--entity company`) runs the same backtest as if an ApS you own held the
account. Settings are under `tax.company`:

- **Tax:** 22% corporate tax (skat.dk). Gains and losses on all sales are netted within the year, and a net
  loss is carried forward. skat.dk's crypto pages cover private persons only, so the netting is an inference
  from the general rule that a company is taxed on its income as a whole. Carry-forward is limited to 60%
  only above 21.8m DKK a year, which doesn't matter at this size. The tax is paid in November of the next
  year (the restskat date).
- **Running costs** (`running_cost`, default 10,000 DKK a year: an assumption, set your own) leave the
  account day by day and are deducted.
- **Payout:** at the end, the profit is paid out as dividends: 27% up to 79,400 DKK a year per person
  (2026; 158,800 for a married couple) and 42% above. Spreading the payout over several years
  (`payout_years`) keeps more of it in the 27% band.

Growth per year that ends up in your hands, everything sold at the end and paid out in one year. Larger
accounts are the same strategy scaled up, with market impact ignored:

| Starting account (DKK) | Private, 53% | Private, 37% | Company, no costs | Company, 10k/yr | Company, 20k/yr |
|---|---|---|---|---|---|
| 60,000 | 4.4% | 10.1% | 11.2% | 0.3% | loses it all |
| 150,000 | 4.4% | 10.1% | 10.6% | 7.7% | 3.8% |
| 300,000 | 4.4% | 10.1% | 10.4% | 9.0% | 7.4% |
| 600,000 | 4.4% | 10.1% | 10.3% | 9.6% | 8.9% |
| 1,200,000 | 4.4% | 10.1% | 10.3% | 9.9% | 9.6% |

Inside the company the money grows at 14.7% a year with no costs. The second tax on payout and the fixed
running costs decide the rest. With 10,000 DKK of costs a year, a company beats private trading at 53% from
an account of roughly 100,000 DKK, but it never quite beats private trading at 37%. The private figures do
not depend on account size here, although in reality larger gains push more of them into the top rate.

Not modelled: acontoskat (prepaid in March and November of the income year, which is earlier than modelled),
the restskat surcharge, the minimum share capital, money kept in the company rather than paid out, and
paying yourself a salary instead of dividends. Confirm the treatment with an accountant before relying on it.

### The trade record

`state/trades.csv` is what you would build a tax return from, so it now records the fill time from the
exchange (not the time it was logged), the quote currency and amount, every fee in the coin it was paid in
(`fee_detail`, e.g. `BNB:0.0001`: a fee paid in BNB is a sale of BNB), and the exchange's order id and the
bot's client order id for matching against Binance statements. A log in the older layout is renamed to
`trades-old-<time>.csv`, never overwritten. `python -m cryptobot tax --trades` computes realised gains and
losses per year from it (FIFO, DKK). It assumes the opening USDT balance (`--opening-cash`, default
`initial_capital`) was bought on the day of the first trade.

`state/` is not backed up and is excluded by `.gitignore`. Treat Binance's own transaction export as the
authoritative record. From 2026, providers also collect transaction data for reporting to tax authorities
(DAC8). Download it every year, and keep a copy of `trades.csv` with it.

## Running by itself

`python -m cryptobot run` loops forever: every `poll_minutes` it checks loss limits, and when a new daily
candle has closed it rebalances. With tranches that happens three times a day, at 00:00, 08:00 and 16:00
UTC, each time for the tranche whose day just closed. Their candles are built from 4-hour bars that `run`
downloads along with the daily ones. The state file keeps one *book* per tranche (cash, holdings, risk
state), and the account is their sum; `status` shows each book.

**Changing the number of tranches.** A state file written for another number of tranches is refused,
because its holdings belong to a different set of books. Close the old positions (paper: nothing to do),
rename the file (e.g. `state/paper.json` to `state/paper-old.json`) and start again. A day counts as closed only once Bitcoin's candle for it is in: if
Bitcoin's update fails or arrives late, the bot waits (loss limits are still checked) instead of reading
the market filter as "off" and selling. All coins are fetched against one cutoff time, so a cycle that
runs across 00:00 UTC cannot give some coins a day that others lack. A held coin whose own update fails
is still sold that day (a late candle cannot yet be told from a delisting). State is saved in `state/` after every order and every cycle, so it can
be stopped and restarted freely; activity is logged to `state/bot.log` and `state/trades.csv` (see "The trade record").

Every `refit_days` it recalibrates, but the new parameters replace `model.json` only if their
walk-forward check clears `live.refit_gate` (minimum Sharpe, maximum drawdown, minimum growth).
Otherwise the old parameters stay, the candidate is saved to `state/model_rejected.json` and an alert is
raised. The gate uses the walk-forward figures that `fit` already produces; it does not run the full
`analyze` audit (which writes reports and counts as a research trial).

**Memory.** Each cycle loads only the last `live.history_days` (500) days of candles, counted back from the
oldest day a book still has to process, instead of the whole history since 2017. The newest decision only
depends on the last 200 days (the longest moving average, and the history a coin needs before it can be
bought). Checked on real candles on 8 December 2026: at 65 dates from December 2018 to November 2026 (all
before the holdout), for each of the three tranches and each of the last five days, 975 decisions in all,
the target weights from 500 days and from the whole history differed by at most 2.7e-14 (rounding in the
rolling averages, not bit-identical), and no coin's eligibility changed. `tests/test_recent_history.py`
repeats this at 6 dates. Not checked: a whole `run` cycle with downloads on real data, and equal decisions
in the single-tranche and fixed-universe modes (only the configured setup, three tranches and the dynamic
universe, was compared).

A cycle that recalibrates (every `refit_days`, or while there is no fitted model) loads the whole history,
and so does one where a held coin has no candle in the window (a warning is logged each time). Measured on
8 December 2026 on this PC (186 candidate coins, three tranches, no download): an ordinary cycle peaks at
163 MB (400 MB before this change; 149 MB on a stand-in after the trims below), and loading takes 3.4 s
from pickles (7.1 s from CSV). A recalibrating cycle peaked at 400 MB and took about 22 s; after the trims
below, calibration peaks at 341 MB offline, with no new bars to download. So a server still needs room for
about 350 MB once every 90 days, unless `refit_days` is 0 there and `fit` is run elsewhere, with
`model.json` copied across. A `history_days` below what the signals need is not refused: the cycle loads
everything and logs a warning, so the loss limits keep being checked. Set it to 0 to always load everything.

**Memory trims, 8 December 2026.** Three changes, none in the method files (fingerprint unchanged,
1567ee9e8e74). Panels, backtest equity and weights, and the calibration grid's returns are bit-identical
before and after, compared by hash on the full history and on a 500-day load. Measured on this PC (12
threads, Python 3.13.5, numpy 2.3.1, pandas 2.3.0, 186 candidate coins, three tranches, offline). Each
figure is one fresh process. "After" is three runs each, within 2 MB of each other. "Before" peaks are one
run before any change plus three runs with only the BLAS change, which leaves peaks alone; "before"
committed figures are the one run. "Peak" is the peak working set (physical RAM); "committed" is private
bytes (what Task Manager calls commit size).

| Workload | Peak before | Peak after | Committed at end, before → after |
|---|---|---|---|
| imports only, `status` | 84-86 MB | 84-85 MB | 411 → 58 MB |
| 500-day load (stand-in for an ordinary cycle) | 165-166 MB | 149 MB | 432 → 78 MB |
| whole-history load | 399-401 MB | 341-342 MB | 510 → 155 MB |
| `backtest --offline` | 400-402 MB | 342 MB | 454 → 98 MB |
| calibration (`fit`, as in a recalibrating cycle; not saved) | 399-401 MB | 341 MB | 541 → 186 MB |

- **One BLAS thread** (`cryptobot/__init__.py` sets `OPENBLAS_NUM_THREADS=1` unless already set).
  NumPy's OpenBLAS commits a work buffer per thread when it loads, about 350 MB on 12 threads. The method
  only uses it for the correlation of a few coins. Peak RAM does not change; committed memory, which counts
  against RAM plus page file, drops by about 350 MB in every command. Bit-identical results were checked
  for the panels, the backtest and the calibration grid, not for `analyze` or `tax`. It has no effect where
  numpy is imported before `cryptobot`: the tests and most research scripts.
- **No lookup table kept on the 4-hour bars** (`data._deduped`). Dropping repeated times and sorting used
  pandas' `duplicated`, which builds a hash table on the index that then stays alive with it: about 58 MB
  over the 184 coins' bars, which are 106 MB themselves. The check is now done with numpy, and the copy is
  only made when the times are not already strictly increasing. Whole-history peak 400 → 341 MB. The same
  applies after new bars are downloaded (checked offline by appending each coin's last bar to the rest:
  165 MB held before, 107 MB after), and to the daily candles.
- **Per-coin daily frames freed before the universe ranking** (`_load_dynamic`). 500-day load 165 → 149 MB.
  It does not move the whole-history peak, which comes later, while the tranche panels are built.

Where the rest goes, whole-history load: about 83 MB is Python, numpy and pandas; the 4-hour bars are
106 MB; each tranche panel adds about 30 MB to keep and about 65 MB while `shifted_panel` builds it. Making
that smaller means changing `tranches.py`, a method file, so a new fingerprint and a re-freeze; not done.
Tried and dropped: building the daily panel directly on the shared dates (2 MB). Not measured: a real
`run --once` cycle (the 500-day load stands in for it, without downloads or `history_start`), a real
download, and the research scripts that read the 15-minute and 1-hour bars (1.2 GB on disk), which
are probably the largest memory users in the repo.

To measure again: `python tools/memory/measure.py` (the table above, three fresh processes per workload),
`tools/memory/stages.py` (step by step through a load), `tools/memory/dedupe_check.py` (the bars after an
update) and `tools/memory/result_hashes.py --save` / `--compare` (results unchanged). All Windows, cached
candles only, nothing written in the repo. The hashes on 8 December 2026, before and after the trims:
panel_full f3141dc2d8718f65, panel_since 724e4ff147b460ff, equity d468902ce7e62152, weights
5c67ebe7072d864f, grid_returns e61089ff4bf0b8ac. They change whenever new candles arrive, so compare
before and after a change on the same cache, not against these.

**The price cache** is one pickle file per coin in `data/` (`<COIN>USDT_1d.pkl`, and
`data/intraday_4h/<COIN>USDT_4h.pkl` for the tranches), which loads faster than CSV. Older checkouts cached
CSV files: `fetch` writes a pickle next to each one (identical values, checked for all 903 files in December
2026). While a CSV is there it is kept up to date with its pickle, so the cache takes more room, not less
(155 MB of pickles next to 192 MB of CSV, December 2026), until the CSVs are deleted.

The research scripts read the pickles too. Those that read candle files themselves (`fetch_bars`,
`random_universes`, `short_term_sim`, `unseen_coins`, `unseen_ranking`) use `harness.candle_files` and
`harness.read_candles`, which take either format. Experiment branches and worktrees whose `cryptobot`
predates the pickles look for the CSVs; the main checkout's `harness.setup` lets their data and tranches
modules read the pickle when a CSV is missing (`breaker_match`, `rebalance_band`, `target_vol` and
`tranches_tax` go through it). Checked in December 2026 against a folder holding only the pickles: the old
loaders of `experiment/tranches`, `experiment/intraday-exits` and `method/tranches-breaker-c`, main's own
loader, and the scripts' readers returned the same candles as from the CSVs. Not checked: running the
experiment scripts end to end. So the candle CSVs (`data/*_1d.csv`, `data/intraday_4h/*.csv`) can be
deleted; keep the 1-hour and 15-minute research bars, the funding and futures files and `fx_USDDKK.csv`,
which have no pickles. An experiment that updates the cache with CSV-era code would write a CSV and leave
the pickle stale; experiments load with `update=False`.

A server only needs the pickles: copy those, not the CSVs, and none will be created. A pickle written by one
pandas version may not load in another, so install the versions pinned in `requirements.txt`. A pickle
that cannot be read falls back to its CSV. Without one (as on a server) the run stops with an error instead
of quietly dropping the coin. Copy the pickles again from a machine that can read them, or delete them to
download the history again (coins that no longer trade are not downloaded again).

**Alerts.** Halts, breaker trips, emergency exits, order problems, ledger corrections, rejected
recalibrations and `alert_after_failures` failed cycles in a row are appended to `state/alerts.log`.
To also get them pushed somewhere, set environment variable `CRYPTOBOT_ALERT_URL` to a webhook URL;
each alert is POSTed there as JSON with a `text` field. Nothing is sent unless that variable is set.
The failed-cycle count is kept in the state file, so it also works with `run --once` below.

To have Windows run it without a terminal open, schedule single cycles instead:

```powershell
schtasks /Create /TN cryptobot /SC HOURLY /TR "cmd /c cd /d C:\Code\Misc\Crypto && python -m cryptobot run --once"
```

**One process at a time.** `run` holds an operating-system lock on `state/run.lock` for as long as it runs,
so a scheduled `run --once` that starts while a slow cycle (or a `run` loop) is still going logs a warning
and exits with code 3 instead of trading alongside it; two processes would each miss the other's orders in
flight. The lock disappears when the process ends, even in a crash, so there is nothing to clean up.
`resume` takes the same lock and refuses while the bot runs, because the running bot's next save would put
the halt back: stop the loop or pause the scheduled task, resume, then start it again.

**Knowing it has stopped.** Alerts only fire while the bot runs, so a stopped bot (PC asleep or rebooted,
scheduled task broken, process hung) is silent. Set environment variable `CRYPTOBOT_HEARTBEAT_URL` to the
ping URL of a dead man's switch service (healthchecks.io, an Uptime Kuma push monitor, Better Stack
heartbeats, Cronitor, ...). Every successful cycle sends a GET there, except when the newest daily candle is
more than two days old, so a dead data feed also stops the pings. Set the service to warn after a few missed
pings (with hourly scheduled cycles, a period of 1 hour and a grace time of 2-3 hours). `status` also prints
`NOT RUNNING?` when the last successful cycle is more than three hours old.

A desktop PC that sleeps is fine for paper trading. For real money, keep the bot on a machine that stays on
(in Windows power settings, or a small always-on server), since the loss limits are only checked while it runs.

## Going live (real money)

The live connector uses [ccxt](https://github.com/ccxt/ccxt) and **has not been tested against a real
exchange account**. Paper-trade first, then start with a small `initial_capital`.

1. `pip install ccxt`, then pin the exact version that `live-check` prints in `requirements.txt`
2. Create an exchange API key with **spot trading only – withdrawals disabled**.
3. Set environment variables `CRYPTOBOT_API_KEY`, `CRYPTOBOT_API_SECRET` (and `CRYPTOBOT_API_PASSWORD`
   if your exchange uses one). Keys are never read from or written to files.
4. In `config.json` set `live.exchange`, `live.trade_quote` and `initial_capital` (the budget the bot may
   use; it keeps its own ledger and leaves the rest of the account alone).
   In the EEA, USDT pairs may be unavailable – use `USDC` or `EUR`.
5. `python -m cryptobot live-check` – read-only: confirms the keys work and which coins are tradable.
6. Set `live.mode` to `"live"` and environment variable `CRYPTOBOT_CONFIRM_LIVE=yes`, then `run`.

How live orders are protected (tested only against a simulated exchange in `tests/test_live_safety.py`):

- **No double orders after a crash.** Each order gets its own client order id and is written to the state
  file before it is sent; the ledger is saved after every fill. If the bot dies mid-order, or an order
  times out, the next cycle looks the order up on the exchange and books what actually filled before it
  decides anything. While an order cannot be checked, the bot does not trade.
- **Ledger check.** At the start of every cycle the bot's cash and holdings are capped at the real account
  balances, with an alert if they had to be lowered. A larger real balance is left alone, because the
  bot only manages its own budget within the account.
- **Fees in any currency.** A fee charged in BNB (Binance's discount) comes out of the bot's own BNB if it
  holds some, and otherwise is charged to its cash at BNB's current price.
- **Price cap.** Orders are limit orders that fill immediately or are cancelled (IOC), at most
  `live.max_slippage` (1%) beyond the last price; emergency exits accept `emergency_max_slippage` (5%).
  Whatever does not fill inside the cap stays unfilled; an incomplete emergency exit is retried every poll.
- The client-order-id lookup and fee handling were checked against ccxt's Binance code. Other exchanges
  may name these fields differently.

## Files

| Path | Purpose |
|---|---|
| `config.json` | Your settings (anything omitted falls back to defaults in `cryptobot/config.py`) |
| `model.json` | Parameters chosen by `fit`, with the walk-forward evidence |
| `cryptobot/strategy.py` | Signals, position sizing, risk limits – shared by backtest and trader |
| `cryptobot/backtest.py` | Historical simulation with fees and slippage |
| `cryptobot/tranches.py` | Daily candles at other hours; running the tranches together (`run_method`) |
| `cryptobot/optimize.py` | Calibration and walk-forward validation |
| `cryptobot/analysis.py`, `report.py` | Audit, scoring, HTML report |
| `cryptobot/universe.py` | Point-in-time coin universe (survivorship check) |
| `cryptobot/research.py` | Trial log, method fingerprint, design freeze |
| `cryptobot/tax.py` | After-tax estimate: FIFO ledger in DKK, tax rules, trade-log reader |
| `research/` | `trials.jsonl` and `freeze.json` – keep these |
| `research/experiments/` | Write-ups of tested and rejected ideas, and the harness that scored them |
| `cryptobot/trader.py`, `broker.py`, `alerts.py` | Unattended loop; paper and live execution; alerts |
| `data/`, `state/`, `reports/` | Price cache (daily candles, `data/intraday_4h/` bars, as pickles), bot state and logs, audit output |

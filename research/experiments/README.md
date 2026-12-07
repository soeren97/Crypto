# Experiments, December 2026

Seven trading ideas from the [strategy review](../../docs/strategy-review-2026-12.md), each built and
measured on its own branch against the same baseline with the same harness ([harness.py](harness.py)).
**None was adopted.** Six failed the bar; the seventh (tranches) is a judgement call, described below.
*Update (7 December 2026): tranches (K = 3) was adopted after the after-tax re-measurement below, together
with breaker rule C. Both are now in `cryptobot/`; the method fingerprint and the freeze changed with them.*
The code stays on local branches `experiment/<name>`, not in `cryptobot/`, so the method fingerprint is
unchanged. Each write-up lists its variants, which were declared and committed before any result was seen.
Most runner scripts were not kept (only `short_trend_sim.py`, which reruns from here and reproduces its
JSON exactly); the JSON files hold the raw harness output.

| Branch | Code |
|---|---|
| `experiment/rebalancing-sleeve` | `risk.sleeve` in `Engine.decide`, trader state for the sleeve share |
| `experiment/funding-warning` | `risk.funding_*`, `funding_dial` in `compute_signals`, funding loader in `data.py` |
| `experiment/relative-strength-btc` | `risk.rank_by` (`relative_btc`, `eth_btc`) |
| `experiment/tranches` | `cryptobot/tranches.py` (`shifted_panel`: daily candles closing at any 4-hour mark) |
| `experiment/donchian-breakout` | `risk.breakout`, `breakout_state` / `breakout_share` |
| `experiment/intraday-exits` | `risk.intraday_*`, `Engine.intraday_check`, 4-hour loop in `backtest.py`, `data.load_intraday` |
| `experiment/short-trend` | standalone simulation only (also copied here) |

Baseline (dynamic universe, walk-forward 2020-03-04 to 2026-12-02): 18.2% a year, Sharpe 1.39, worst
drawdown 12.4%. To count as helpful, a variant needed a walk-forward Sharpe at least about 0.05 higher, no
more than 2 points of extra drawdown, a gain that survives doubled costs and fills a day late and is not
carried by one year, and no explosion in orders (after Danish tax every sale is taxed separately).

| Idea | Write-up | Variants | Best walk-forward Sharpe | Why it was not adopted |
|---|---|---|---|---|
| Threshold rebalancing BTC/ETH/cash | [rebalancing-sleeve.md](rebalancing-sleeve.md) | 4 | 1.40 | The brake it needs is the trend method's own BTC filter, so the sleeve holds coins on only 3% of the days the trend method is in cash. It adds BTC/ETH on the same signal (daily P&L correlation 0.78): more return for proportionally more risk, 2022/2025/2026 not improved, breaker trips 1 → 5. |
| Funding rate as a warning signal | [funding-warning.md](funding-warning.md) | 4 | 1.36 | Weak premise: high funding barely precedes weak returns in this data. Funding was never high in 2022, 2025 or 2026, so it cannot help the flat years; it mostly cut 2021. Open interest (free archive from Sep 2020, BTC only) and stablecoin supply (free, but revised rather than point-in-time) could be tested but were not: they measure the same crowding. |
| Strength relative to Bitcoin | [relative-strength-btc.md](relative-strength-btc.md) | 3 | 1.31 | Ranking against BTC barely reorders coins and has no more predictive power (rank correlation −0.037). The ETH/BTC rotation (1.22) and the equal-risk basket of all eligible coins (1.18) were clearly worse. |
| Trading-time tranches | [tranches.md](tranches.md) | 3 | 1.46 (K=3), 1.44 (K=6) | Not adopted, a judgement call. It does what it promises: roughly the average hour's result with the "which hour" lottery removed (K=6 drawdown 14.5% against a mean single hour of 14.0%; 00:00 happened to have one of the smallest, 12.4%). It adds no return edge, needs 6x the orders (each 1/6 the size; fees +8%; after tax at 37% the split itself costs only 0.17-0.22 points a year, [tranches-tax.md](tranches-tax.md)) and the live side is not built. |
| Donchian breakout as a second voice | [donchian-breakout.md](donchian-breakout.md) | 2 | 1.41 | The breakout share correlates 0.83 with the moving-average share, so it is not a second opinion; it mostly made the method more cautious (2.4–2.7 points less growth). Side effect worth testing on its own: 10–22% fewer orders. |
| 4-hour candles for exits | [intraday-exits.md](intraday-exits.md) | 4 | 1.38 | No variant improves Sharpe. The best tail gain reverses with doubled costs or late fills, and about 45% of intraday stop-outs were whipsaws (re-bought higher within 30 days). |
| Short futures in bear markets (simulation only) | [short_trend.md](short_trend.md), [short_trend_sim.py](short_trend_sim.py) | 3 | ≤1.37 combined | The short pool earned about zero with a 44–55% drawdown: it fills 2022 and 2026 but gives it back in the rebounds of 2021, 2023 and 2024. No better than holding the same money as cash, loses at 2x costs, and would give up "cannot go below zero". |

Ruled out without building: covered calls (cap the upside, which is where this method earns), grid bots
(close cousins of the rejected dip-buying sleeve), arbitrage and market making (not workable at retail
speed).

**23 variants** were run in total; `research.prior_trials` was raised from 41 to 64. Diagnostic runs are
not counted: the baseline at the six hours (a measurement of the unchanged method), fixed-parameter
breakdowns, flag-off checks and controls. With the 3 logged fingerprints that is 67 attempts, and the
deflated Sharpe ratio falls from 92% to **89%** (the luck bar rises from a Sharpe of 0.86 to 0.92). The
audit score (76) was not recomputed; the method fingerprint is unchanged.

## Follow-up: a selector that picks the strategy

[selector-oracle.md](selector-oracle.md): could one function that decides which of these strategies to run
do better? With perfect hindsight, yes on paper, but only by knowing the market's direction in advance
(pick the higher-exposure variant in rising years, the short pool or cash in falling ones). Hindsight over
five near-identical versions already adds 0.6–2.5 points a year, so much of any such ceiling is noise. A
real selector, holding last period's winner, makes 11–13% a year (Sharpe 0.87–1.00) long-only and 3–11%
with the short pools included, well below the current method. Its 4 settings are counted:
`research.prior_trials` 64 → 68, deflated Sharpe 88.9%.

## Follow-up: does the coin ranking predict?

[ranking-diagnostic.md](ranking-diagnostic.md): a measurement, not a variant (no trial counted). The
ranking chooses holdings on 45% of walk-forward days; on the rest the bot is in cash or holds every
eligible coin. In weeks when the BTC filter is fully on, the walk-forward rank correlation with next
week's return is +0.094 (t 2.99; +0.071, t 2.09 without 2025), against −0.017 in the other weeks, so the
audit's weak figure is mostly dilution by cash weeks. Uneven by year; no change made. Eight signals were
looked at (five momentum windows, past 1- and 7-day return, volatility); later experiments built on them
should say so.

## Follow-up: short-term trades on strong signals only

[short-term.md](short-term.md) (branch `experiment/short-term`, research only): can trades held 15 minutes
to 3 days, taken only when a signal is unusually strong, beat their costs? Three signals (a rise on heavy
volume, a crash on heavy volume, coins lagging a strong BTC bar) were tested on 4-hour, 1-hour and
15-minute candles, plus negative funding on 4-hour candles. Each part was declared before it was run; the
scripts reproduce the JSON files from the downloaded candles. **Nothing was adopted.**

- Holds of 4 hours or less lose after the 0.30% round trip at every candle size. The strongest 15-minute
  signals do predict direction slightly (+0.11% gross over 15 minutes), but far below costs.
- The best-looking result, buying a coin that just crashed on heavy volume and holding 1–3 days, is the
  whole market rebounding, not a coin pick. Built as a sleeve it lost 62% in 2022 (LUNA among others) and
  lowered the combined walk-forward Sharpe from 1.39 to 1.26 at a 20% pool.
- Finer candles did not help: 1 hour beat 4 hours in 4 of 9 shared cells, 15 minutes beat 1 hour in 4 of 9.
- One near-miss, BTC-led catch-up held 3 days on 1-hour bars (t 1.91 at 2x costs, losing median trade), is
  worth judging only on data after the freeze, unchanged.

37 trials (12 at 4 hours, 1 sleeve, 12 at 1 hour, 12 at 15 minutes) raise `research.prior_trials` from 68
to 105 (108 attempts with the 3 logged fingerprints); the deflated Sharpe ratio falls from 88.9% to 85.8%
(the luck bar rises from a Sharpe of 0.93 to 0.98). Data (gitignored, main checkout `data/`): `intraday_1h/` and `intraday_15m/`,
downloaded with [fetch_bars.py](fetch_bars.py).

## Follow-up: the frozen method on coins it never saw

[unseen-coins.md](unseen-coins.md): a diagnostic of the unchanged method (no trial counted). The 502 coins
that were never among the 30 most traded (so never shaped a design decision), BTC kept only as the market
filter. On the 12 most-traded of them each day, with the volume floor removed, the walk-forward period
gives 1.9% a year, Sharpe 0.23, worst drawdown 27.6% (baseline 19.6%, 1.47, 12.0% on the same slice); it
lost money in 2024-2026. By the rule declared in advance it **does not generalise**. The protection does:
an equal-weight basket of the same coins lost 47% a year with a 99.8% drawdown. The pool is chosen with
hindsight against coins that had big runs, so the test is pessimistic for a trend method. Script
[unseen_coins.py](unseen_coins.py), raw output [unseen-coins.json](unseen-coins.json).

## Follow-up: does the ranking predict on coins it was never designed on?

[unseen-ranking.md](unseen-ranking.md): a measurement, not a variant (no trial counted). On 407 coins never
among the 30 most traded, the score's rank correlation with next week's return is **negative**: −0.082
(t −6.83) in walk-forward weeks with the BTC filter fully on, and −0.078 (t −2.56) among the 12 most traded
of them, against +0.094 (t 2.99) on universe members. Negative in every year from 2020 to 2025; trimming
outliers changes nothing. Checks chosen afterwards: not hindsight (every coin outside the universe at the
time: −0.072, t −6.8), only partly volatility (−0.055 with volatility held fixed), and coins ranked 13–24
by volume show no positive signal. The ranking's power is confined to roughly the 12 most-traded coins: no
support for widening the universe. It reuses the score and splits from ranking-diagnostic.md and adds
three post-hoc looks, which later experiments built on them should disclose.

## Follow-up: is the real universe lucky or typical?

[random-universes.md](random-universes.md): a diagnostic of the unchanged method at fixed parameters (no
trial counted). 1,000 random point-in-time 12-coin universes from the 186 candidates, 500 with the volume
floor off, and 1,000 from all 688 usable coins. Over the walk-forward period the real universe (19.5% a
year, Sharpe 1.47, drawdown 12.0%) beats 97% of the candidate draws on Sharpe (median 10.1%, Sharpe 0.99)
and has a shorter longest underwater stretch than every draw. The trend rules still beat equal-weight
buy-and-hold of each draw's own coins on Sharpe in 96–100% of draws and on drawdown in all; no draw lost
money, but 14% of the all-coin draws hit the hard halt. The real universe's coins were *worse* to buy and
hold (2.6% a year) than a typical draw's, so the volume ranking does not win by picking coins that rose;
its much faster turnover into newly active coins is one untested explanation. A 30-draw full walk-forward
refit confirms the fixed-parameter picture.

## Follow-up: the paper trader replayed on real history

[real-replay.md](real-replay.md): the unattended trader and paper broker fed real candles one day at a
time (dynamic universe, `config.json` + `model.json`), compared day by day with `run_backtest`. Identical on
every day over 2020-03-04 to 2026-12-01 (1,900 orders, 102 stop exits) and in all 12 declared runs,
including forced breaker trips. The hard halt never fired on real data (the breaker always acted first);
it is covered on synthetic data. `tests/test_real_replay.py` repeats a short real-data replay and is skipped
without market data. Edge cases on synthetic prices are in `tests/test_edge_cases.py`; they found the
trader selling everything when BTC's newest candle was late, fixed in `trader.without_unconfirmed_days`
and `data.load_panel` (one fetch cutoff). Still open there: a held coin whose own update fails is sold
(`LateHeldCoinCandle`), and `impact_factors` falls back to zero impact when no coin's factor is known.

**Hygiene notes from these runs.** `data/` already held the 2026-12-03 candle, inside the holdout, and
`harness.panel` passed it through; the four studies above cut at 2026-12-02 themselves. Fixed 6 December:
the harness now ends every panel at the freeze's `holdout_start` (`holdout=True` to opt in, `h.cut()` for
panels built another way). `model.json`'s stored walk-forward figures (18.23%, Sharpe 1.399) predate the
impact cost model; the current code gives 18.16%, 1.394 (still open: they refresh at the next `fit`).

**Universe filters fixed (6 December).** `universe.py` let 93 Binance tokenized shares and ETFs and the bare
BULL/BEAR tokens through, and `split_at_gaps` missed token swaps inside gaps under 7 days (COCOS, DREP, BNX,
QUICK, SUN). Now a ticker ending in B whose median weekend move is under 0.6 of its midweek move is a share
(the 93 score 0.09-0.55; ARB, the lowest crypto coin ending in B, 0.65), BULL/BEAR are leveraged tokens, and
a jump of 20x or more across missing days splits the history. Rebuilt offline from the cached candles, the
candidate list is the same 186 coins and the full backtest is identical to the cent (37,574.29, 2,136
orders); only the 95 excluded names change. Since `universe.py` is a method file the fingerprint changed
(9bef1ce88dc0 to 44935109dc9d) and the method was frozen again: the holdout now starts after 2026-12-03.
No variant was tried, so `research.prior_trials` is unchanged; the next `analyze` logs the new fingerprint
as one more attempt.

## Follow-up: four levers measured after tax at 37% (7 December)

Four agents, one worktree each, each with its variants declared and committed before running. All
four reproduced the baseline to the cent: 37,574.29 final equity, 2,136 orders. The walk-forward figure
is 18.15%, not 18.16%, because the harness panel now ends on 2026-12-03, adding one day in cash.

The tax rules for these runs:
- a private person
- gains taxed at 37%, losses deducted at 26%
- netting "runs"
- both USDT readings, as crypto and as money

**Nothing was adopted, and the method fingerprint is unchanged (44935109dc9d).** *Later (7 December 2026)
two were adopted: breaker rule C in the trader (no change to the method) and tranches K = 3 in the method
(new fingerprint, new freeze). See the main [README](../../README.md).*

The baseline after tax: 10.3% with USDT as crypto and 11.2% with USDT as money (holdings kept at
the end). Sold at the end, the figures are 10.1% and 11.2%.

| Lever | Write-up | Counted | Result |
|---|---|---|---|
| Wider rebalance band | [rebalance-band.md](rebalance-band.md) | 4 | A wider band (0.35, 0.50, 0.75) cuts orders by 16-43% but the after-tax result changes by only -0.2 to +0.4 points and does not hold across hours. 0.50 has walk-forward Sharpe +0.06, but only because the refit picked a 0.3 stop; at the live parameters it gives +0.01. Entry/exit only (no resizing) lifts after tax by +3.9 points at 6 of 6 hours, but by concentrating: volatility 16.3% vs 12.0%, Sharpe lower at 6 of 6 hours, drawdown +2.8 points, and one coin reached 31% against the 25% cap. |
| Tranches after tax | [tranches-tax.md](tranches-tax.md) | 0 (re-measurement) | The split costs 0.17-0.22 points a year after tax, mostly the 37/26 gain-loss asymmetry; six times as many sales cost nothing by themselves. K=3 and K=6 give 10.75% and 10.56% after tax, above 00:00 alone (10.21%). The six single hours range 10.21-11.90% and 00:00 is the lowest, so the hour lottery is about ten times the tranche cost. The other reasons not to adopt still stand (live side not built, 6x the sales to report). |
| Live breaker vs backtest | [breaker-match.md](breaker-match.md) | 1 (C) | Four findings. (1) The live rule (B) costs 1.05 points a year at 00:00, almost all from one trip (19 Oct 2023). Across the six hours B minus A is -1.05, 0, -0.51, +0.04, 0 and +0.06 points: a cost of 0 to 1 point and never a real gain, coming from one or two events. (2) In exchange, a 35% fall spread over a day costs 13.2% instead of 22.5%. (3) C (halt and floor checked intraday, breaker on daily closes) equals A everywhere, because the halt was never touched in history: the worst intraday drawdown was 18.4%. (4) To make tested equal traded without voiding the holdout, change `trader.py` to A or C. Moving B into the backtest changes the fingerprint (walk-forward 16.7%, Sharpe 1.31). `breaker_match.py` only runs on branch `worktree-agent-accea5b024b01ed1a`. |
| Higher `target_vol` | [target-vol.md](target-vol.md) | 4 | More return for proportionally more risk; at fixed parameters Sharpe is 1.29-1.39 against 1.32. After tax (USDT as crypto, holdings kept), the budgets give: 0.25: 12.9%; 0.30: 14.9%; 0.40: 17.9%, which comes from a run where the hard halt fired and trading stopped. Every variant fails the declared gap test: the worst loss over the three crash dates from a 35% one-day fall is 29.9%, 34.1% and 36.6%, past the 25% halt. The baseline itself loses 24.4% at worst in that test (22.5% on average, 73% invested). In history the halt fires at 0.30 only at the 16:00 close hour, and at 0.40 in most runs. Raising the breaker to 18% at 0.30 avoids extra trips but not the gap. |

**Trial count:** 9 counted variants, so `research.prior_trials` goes from 105 to 114 (118 attempts with the
4 logged fingerprints). The deflated Sharpe ratio falls from 85.7% to 85.1% (luck bar 0.99 to 1.00).

**Noticed afterwards (post hoc, a hypothesis only):**
- *Entry/exit only* and `target_vol` 0.25 end up at similar risk and pre-tax return: 21.0% vs 20.6% growth, 15.3% vs 14.5% drawdown.
- After tax, entry/exit keeps about 1.3 points more: 14.0% vs 12.7%, both sold at the end.
- So fewer resizing sales may be worth about a point after tax at matched risk.
- It would need its own declared test, with the `max_weight` cap still enforced on winners.

**Runners:** `rebalance_band.py`, `tranches_tax.py` and `target_vol.py` need `cryptobot/tranches.py` from
`experiment/tranches` for their six-hour rows. The four worktree branches keep the code:
- `worktree-agent-ad83bccd62b6aa304` (rebalance band)
- `worktree-agent-a6dd4ae330cf13b16` (tranches after tax)
- `worktree-agent-accea5b024b01ed1a` (breaker)
- `worktree-agent-ab5fe78d25ad95eb4` (target volatility)

## Findings that matter beyond the seven ideas

- **The hour of day matters, partly through the fit.** The unchanged method run on daily candles closing
  at 00, 04, 08, 12, 16 and 20 UTC gives walk-forward Sharpe 1.19 to 1.52 (growth 15.3% to 21.5%). Much
  of that spread comes from calibration choosing a different stop at different hours: with the same
  parameters at every hour, full-history growth is 16.3–18.6% (five of six hours within 16.3–16.8%) and
  Sharpe 1.30–1.42, while worst drawdown still ranges 12.3–17.1%. The current 00:00 is 4th of 6 on
  walk-forward growth and 2nd best on drawdown. This spread is not the same thing as the noise of a
  variant-versus-baseline difference at one hour, so it is no hard threshold; but a candidate's gain is
  more believable if it holds at most hours (`tranches.shifted_panel` on `experiment/tranches`).
- **The audit's "a day late is better" clue was luck.** Filling a day late adds 1.8 points at 00:00 but
  changes growth by −1.4 to +1.7 points at the other hours.
- **The backtest does trip the circuit breaker**, once in the full history (May 2020) at current costs and
  three times at doubled costs. Earlier text said it never had.
- **The live trader and the backtest apply the breaker differently.** Live checks it on live prices every
  poll (30 minutes); the backtest only on daily closes. Estimated on 4-hour closes with the same rule as
  `trader.py` (live equity, peaks not raised intraday, sell everything on a trip) at the live parameters, the live rule
  costs about 1.1 points a year over the full history (15.2% / Sharpe 1.25 against 16.3% / 1.32). Almost
  all of it is one extra trip on 19 October 2023. The same check cuts the loss from a 35% fall spread across one day
  from about 22% to 13% (a gap within the first 4 hours is not helped). Nothing was changed; whether tested and traded rules should match is a decision still open.

Data downloaded for these experiments (gitignored, in the main checkout's `data/`): `intraday_4h/` (4-hour
candles for the 79 coins ever in the universe), `funding/` (funding-rate history) and `futures_short/`
(BTC/ETH futures and mark-price candles).

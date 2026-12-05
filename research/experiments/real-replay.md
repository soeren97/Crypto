# Replaying the paper trader on real history

**Date:** 5 December 2026
**Question:** does the unattended trader (`cryptobot/trader.py`, paper broker) do what the backtest says,
when it is fed real candles one day at a time with the dynamic universe? Paper trading would answer this
in weeks; a replay answers it now.

This is a diagnostic of the unchanged method, not a variant: nothing in `cryptobot/` changes, the method
fingerprint stays 9bef1ce88dc0, and `research.prior_trials` is not raised. The tightened breaker/halt
settings below exist only to make the loop's risk machinery fire; they are loop checks, not strategy
variants, and their returns are not reported as results.

## Declared before running

Written and committed before any replay was run. Seen beforehand: one probe of the data (no replay). The
open of day t+1 equals the close of day t exactly in 36% of coin-days; the median gap is 0.02%, the 99th
percentile 0.48%, the largest 6.4% (DOGE, 12 March 2020). The backtest from 2020-03-04 at the current
parameters made 1,900 orders and tripped the breaker 0 times.

### Set-up

- Configuration the bot trades: `config.json` (dynamic universe, fee 0.1%, slippage 0.05%, market impact
  1.0 by default, `cash_yield` 0, `live.min_order_value` 10) and the parameters in `model.json` (top 5,
  20% trailing stop, ensemble windows).
- The trader is driven exactly like `tests/test_core.py::test_trader_replay_equals_backtest`: state in a
  temporary directory, `load_panel` returns the real panel cut off at "today", `active_params` returns
  the `model.json` parameters, `_maybe_refit` is disabled, and the paper broker's "current price" is the
  next day's open. One `run_once` per day. Two changes the real data needs: the replay broker leaves out
  coins whose next open is missing (a delisted coin has no ticker, so the trader falls back to its last
  close, like the backtest), and replay equity is valued at forward-filled closes. Alerts are captured,
  never sent.
- Reference: `run_backtest(..., enforce_halt=True, start_date=<first replay day>)` on the same panel (the
  trader always enforces the hard halt; the backtest does not by default).
- Day-by-day comparison: trader state after its cycle on day t against the backtest after it trades at
  the open of day t+1. Compared: equity at the close of t+1, cash, value of each holding, number of
  orders, fees, the equity each side handed to the Engine, its target weights and trade mask, breaker
  cooldown and trips, hard halt, per-coin stop cool-downs.
- Periods: 2021-06-01 to 2023-06-01 (the 2021 top, the 2022 crash with LUNA and FTT, the 2023 recovery)
  for every run; the whole walk-forward period 2020-03-04 to 2026-12-01 for the two main runs. The replay
  stops before 2026-12-02 so no holdout candle is used.

### Runs

| Run | Next-day price | Min order | Other | Purpose |
|---|---|---|---|---|
| `as_configured` | real open | 10 | | the headline: what the bot actually does |
| `real_open_min0` | real open | 0 | | isolates the price the trader sizes at |
| `gapless_min10` | open set to the previous close | 10 | | isolates the minimum order |
| `matched` | open set to the previous close | 0 | | same inputs as the synthetic test: must match exactly |
| `matched_no_impact` | as `matched` | 0 | impact 0 | |
| `matched_cash_yield` | as `matched` | 0 | cash_yield 0.04 | |
| `breaker_as_configured`, `breaker_matched` | as named | | breaker 5% | makes the circuit breaker fire |
| `halt_as_configured`, `halt_matched` | as named | | halt at 15% drawdown | makes the hard halt fire |

"Open set to the previous close": in a copy of the panel, each coin's open on day t+1 is replaced by its
close on day t wherever both exist, for both the trader and the backtest. This removes the one input that
differs between the two loops (see below), so any remaining gap is a bug in the loop.

### Why an exact match is not expected as configured

Two differences are built into the code. (1) The trader values the portfolio and checks the loss limits
at the price when it runs (here the next open); the backtest uses the close. With real opens the equity
the Engine sees differs by a few basis points, which can flip a rebalance-band decision or a breaker
threshold. (2) The paper broker skips orders below `min_order_value` (10); the backtest has no minimum.

### How the result will be read

- Tolerance for "the same": relative 1e-6 of equity (1 cent on 10,000) for equity, cash and the value of
  each holding; fees within 1e-6 relative; identical order counts per day and identical breaker, halt and
  stop events.
- **`matched` (and its impact/cash-yield siblings, and `breaker_matched`/`halt_matched`) must be the
  same on every day.** Any day outside that is a loop bug: the first such day is located and explained,
  and captured as an `expectedFailure` test (not fixed).
- **`as_configured` passes** if, over each period: final equity within 0.5% of the backtest; the daily
  returns' tracking error below 0.5% a year; no day where the equities differ by more than 1%; the same
  number of breaker trips and halts, on the same day or one day apart; order count within 5% and fees
  within 2%. For every run that is not identical, the first day the equity differs by more than 1e-6, and
  the first day a decision differs (a different trade mask, a different set of coins targeted, a
  different number of orders, or a different breaker/halt/stop state), are reported with the cause.
- Verdict on "can the live loop be trusted to do what the backtest says": yes if `matched` is exact and
  `as_configured` passes; yes with stated limits if `matched` is exact but `as_configured` misses a bar
  only because of the two built-in differences above; no if `matched` is not exact.

### Not covered

The replay fills exactly at the open; the real bot acts up to `poll_minutes` after the candle closes, at
live prices. The live broker (real orders, partial fills, fees in BNB), the intraday loss-limit branch
between candles, catching up several missed days in one cycle, and recalibration are not exercised. The
panel's column names carry hindsight (a coin's old history is named e.g. `LUNA~2022` from the start),
which matters to neither side.

## Results (6 December 2026)

The agent that declared and ran this study stalled after 10 of the 12 runs; the last two (`halt_*`) were
run afterwards with `python research/experiments/real_replay.py --only halt_as_configured,halt_matched`
and this section was written from `real-replay.json`. Nothing was changed in the runner or the declaration.

**Every run is identical to the backtest on every day**, within the declared 1e-6 tolerance: the same final
equity, the same orders, fees, trailing-stop exits, breaker trips and halts, and zero days where any
decision (trade mask, coins targeted, breaker/halt/stop state) differed.

| Run | Period | Final equity, trader = backtest | Orders | Stop exits | Breaker trips |
|---|---|---|---|---|---|
| `full_as_configured` | 2020-03-04 to 2026-12-01 | 33,808.33 | 1,900 | 102 | 0 |
| `full_matched` | 2020-03-04 to 2026-12-01 | 33,810.22 | 1,900 | 102 | 0 |
| `as_configured` | 2021-06-01 to 2023-06-01 | 10,692.43 | 388 | 20 | 0 |
| `real_open_min0` | same | 10,692.43 | 388 | 20 | 0 |
| `gapless_min10` | same | 10,692.93 | 388 | 20 | 0 |
| `matched` | same | 10,692.93 | 388 | 20 | 0 |
| `matched_no_impact` | same | 10,698.11 | 388 | 20 | 0 |
| `matched_cash_yield` | same | 11,484.76 | 390 | 20 | 0 |
| `breaker_as_configured` (breaker 5%) | same | 10,336.30 | 350 | 16 | 4 |
| `breaker_matched` (breaker 5%) | same | 10,337.20 | 350 | 16 | 4 |
| `halt_as_configured` (halt 15%) | same | 10,692.43 | 388 | 20 | 0 |
| `halt_matched` (halt 15%) | same | 10,692.93 | 388 | 20 | 0 |

- The two built-in differences did not change a single decision. With real opens, the equity the trader
  hands the Engine differs from the backtest's by at most 0.018% (full period), never enough to flip a
  rebalance-band, stop or breaker decision; the 10-unit minimum order never skipped an order.
- No coin that stopped trading during a replay period was held by either side, so selling a delisted coin
  was not exercised on real data (it is covered on synthetic data in `tests/test_edge_cases.py`).
- **The hard halt did not fire** even at the tightened 15%: the 12% circuit breaker kept every drawdown
  below it. The `halt_*` runs therefore only repeat `as_configured`/`matched`; the halt path in the trader
  is covered by the synthetic tests in `tests/test_core.py` and `tests/test_edge_cases.py`, not here.

**Verdict, by the rule declared above: yes.** `matched` is exact and `as_configured` passes every bar (in
fact it is exact too). Fed real candles one day at a time, the unattended trader and paper broker do what
the backtest says. What the replay cannot show is listed under "Not covered": fills up to `poll_minutes`
after the close at live prices, the live broker, the intraday loss-limit check, catching up missed days,
recalibration, and data that arrives late or incomplete (see the BTC-candle finding in
`tests/test_edge_cases.py`; fixed for BTC on branch `fix/late-candle`, tests `LateBtcCandle`, `LateHeldCoinCandle`).

`tests/test_real_replay.py` repeats a short real-data replay (2021-08-15 to 2021-11-20, 2 tests, about
16 s) and is skipped when no market data is found. Run it with
`python -m unittest discover -s tests -p test_real_replay.py`.

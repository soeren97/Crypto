# Could a strategy selector help? The perfect-hindsight ceiling

**Date:** 3 December 2026
**Question:** an ensemble where one function decides which strategy to run. Before building one, how much
could even a perfect selector add with the strategies we have?
**Answer: no selector worth building.** The ceiling only exists with hindsight, and it amounts to knowing
the market's direction in advance. A selector without hindsight (hold last period's winner) is far worse
than just running the current method.

## Method

- **Strategies:** the current method plus all 20 variants from the December experiments that run daily,
  plus cash (22 in all). The tranche portfolios are left out: they are the same method at different
  hours, not different strategies. Each series is the honest walk-forward daily return, 2020-03-04 to
  2026-12-02, rebuilt from the `experiment/*` branches. Every total matches the figure in its write-up.
- **Perfect-hindsight selector ("oracle"):** in each year, quarter or month, hold whichever strategy did
  best in that period. No switching costs. It cannot be traded; it is a ceiling.
- **Placebo:** the same oracle over the current method and its four 4-hour-exit tweaks, which are almost
  the same strategy. What hindsight extracts from them is mostly noise, so it shows how much of any
  ceiling is noise.
- **A real selector:** hold whichever strategy won the *previous* quarter or month.
- Daily returns: [selector-oracle-returns.csv](selector-oracle-returns.csv). Analysis:
  [selector_oracle.py](selector_oracle.py) (reruns from this folder). Raw output:
  [selector-oracle.json](selector-oracle.json).

## Results

Current method: 18.2% a year, Sharpe 1.39, worst drawdown 12.4%.

| Selector | Choice made every | Growth / year | Sharpe | Worst drawdown |
|---|---|---|---|---|
| Placebo: hindsight over 5 near-identical versions | year / quarter / month | 18.8% / 19.9% / 20.7% | 1.44 / 1.51 / 1.55 | 11.6–11.8% |
| Hindsight: current method or cash | year / quarter / month | 18.5% / 23.8% / 27.6% | 1.42 / 1.93 / 2.27 | 12.3% / 6.9% / 5.7% |
| Hindsight: 18 long-only strategies or cash | year / quarter / month | 26.8% / 35.8% / 44.2% | 1.67 / 2.16 / 2.74 | 13.3% / 8.4% / 7.6% |
| Hindsight: everything, short pools included | year / quarter / month | 38.2% / 65.9% / 94.0% | 1.50 / 2.20 / 2.80 | 22.2% / 12.4% / 12.3% |
| **Real: last period's winner, long-only** | quarter / month | **12.9% / 11.4%** | **1.00 / 0.87** | **18.5% / 18.3%** |
| **Real: last period's winner, short pools included** | quarter / month | **3.1% / 10.5%** | **0.25 / 0.55** | **43.7% / 39.1%** |

Best strategy each year, with hindsight:

| Year | Best | Its return | Current method | Margin |
|---|---|---|---|---|
| 2020 | rebalancing V4 | +41.0% | +23.0% | +18.0 pp |
| 2021 | rebalancing V2 | +60.3% | +55.8% | +4.5 pp |
| 2022 | short pool A | +44.2% | −2.2% | +46.4 pp |
| 2023 | rebalancing V1 | +33.3% | +16.2% | +17.1 pp |
| 2024 | rebalancing V1 | +37.5% | +25.7% | +11.8 pp |
| 2025 | ETH/BTC rotation | +11.0% | +5.7% | +5.3 pp |
| 2026 | short pool A | +34.0% | +6.5% | +27.5 pp |

## What it means

1. **The ceiling is knowing the direction, not knowing the strategy.** The yearly winners are the
   rebalancing variants in rising years (they simply hold more: 16% volatility against 12.5%) and the short
   pool in falling years. The long-only yearly oracle picks rebalancing in 4 of 7 years and cash in 2022.
   Choosing between them in advance means knowing whether the next year goes up or down. The short
   experiment already tested the bot's best signal for that, the Bitcoin trend filter. It cannot tell a
   bear market from a correction inside a bull market (short pool A lost 16–22% a year in 2021, 2023 and
   2024).
2. **Hindsight inflates every ceiling.** Even near-identical versions give +0.6 to +2.5 points a year with
   hindsight. Finer periods and more strategies push the ceiling up mechanically: monthly with every
   strategy reaches 94% a year. That does not mean there is 94% a year to be had.
3. **Performance does not persist.** Holding the last quarter's or month's winner gives 11–13% a year with
   Sharpe 0.87–1.00 long-only, and 3–11% with Sharpe 0.25–0.55 once the short pools are included. Both are
   well below the current method's 18.2% and 1.39. Last period's best strategy is, if anything, next
   period's worse choice.
4. **A smarter selector would need a new signal**, one that tells in advance which kind of market is
   coming. None of the December experiments found one: funding, relative strength, breakouts and the
   Bitcoin filter itself all failed at that.

## Counting

The hindsight rows are bounds and cannot be traded, so they are not counted as attempts. The four "last
period's winner" settings are a real selector and are counted: `research.prior_trials` 64 → 68, 71
attempts in total, deflated Sharpe 89.3% → 88.9%.

## Limits

- The strategy set is what was tested in December, not every possible strategy. A selector over
  strategies with genuinely different edges could have a different ceiling, but none exists here yet.
- No switching costs or taxes in the oracle; they would only lower it.
- One run of history, 2020–2026, with two clear bear stretches (2022, 2026).

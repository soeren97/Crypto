# Decision: the funding trade is not part of the bot

**Date:** 3 December 2026
**Status:** decided – left out
**Applies to:** holding a coin on spot while shorting the same amount in perpetual futures, to collect
funding payments ("cash and carry", "basis trade").

## Summary

The trade was proposed as a second income stream for the periods when the trend method sits in cash.
It was measured on real funding-rate history before anything was built. It is left out for three reasons:

1. **It pays in the wrong years.** Almost all of the income came in 2020–2021, when the trend method was
   already doing well. In the trend method's flat years (2022, 2025, 2026) it paid close to nothing.
2. **At a size that is safe, the return is small.** Trading 10% of a dedicated pool earned about 1.2% a year.
3. **It costs the bot its main structural guarantee** and needs code that cannot be tested without a
   futures account.

## The idea that was evaluated

- A separate pool of money, isolated from the trend strategy's account.
- A fixed share of the pool is used to buy a coin on spot and short the same amount in perpetual futures.
  Price moves on the two sides cancel out.
- The rest of the pool sits as margin behind the short, so a price rise cannot easily force the short closed.
- Shorts receive a funding payment (normally three times a day) whenever the funding rate is positive,
  and pay when it is negative.

Sizing sets how far the price must rise before the short is forcibly closed if nothing is done:

| Share of pool traded | Price rise that exhausts the margin |
|---|---|
| 10% | about +900% |
| 33% | about +200% |
| 50% | about +100% |

## How it was measured

- **Data:** Binance USDT-margined futures, public endpoints, no account: funding-rate history
  (`/fapi/v1/fundingRate`), daily futures candles (`/fapi/v1/klines`) and daily mark-price candles
  (`/fapi/v1/markPriceKlines`), for the 12 coins in the bot's universe. Spot prices from the bot's own cache.
- **Period:** from each coin's futures listing (BTC September 2019, most others during 2020) to 2 December 2026.
- **Simulation, per coin, daily:**
  - both legs are marked to market, so differences between spot and futures prices are included;
  - funding is credited or debited on the short;
  - liquidation is checked against that day's **mark-price high**, with a 2.5% maintenance margin;
  - the position is rebalanced when the traded share drifts more than 25% from target;
  - costs: 0.15% per side on spot and 0.10% per side on futures (fee plus slippage).
- **Two rules:** always in the trade, and "filtered" – enter when the last 14 days of funding annualise to
  more than 6%, leave when they turn negative.
- **Three coin sets:** BTC only; BTC and ETH; all 12 coins (each coin its own isolated sub-pool).

## Results

### Income on the pool (BTC and ETH, after costs)

| Share traded | Always in | Filtered | Worst drawdown | Liquidations | Smallest margin left at the worst moment |
|---|---|---|---|---|---|
| 10% | 1.26% a year | 1.19% a year | 0.2% | 0 | about 600% of the short |
| 33% | 4.19% | 3.96% | 0.5% | 0 | about 97% |
| 50% | 6.46% | 6.06% | 0.8% | 0 | about 30% |

Doubling the assumed costs lowers the filtered 10% figure from 1.19% to 1.09%.

### Year by year, next to the trend method

Funding sleeve: BTC and ETH, filtered rule. Trend method: current parameters over the full history.

| Year | Trend method | Funding, 10% traded | Funding, 33% | Funding, 50% |
|---|---|---|---|---|
| 2020 | +36.8% | 2.28% | 7.72% | 11.89% |
| 2021 | +50.0% | 3.61% | 12.35% | 19.21% |
| **2022** | **−1.4%** | **0.03%** | **0.09%** | **0.12%** |
| 2023 | +20.2% | 0.75% | 2.50% | 3.90% |
| 2024 | +20.0% | 1.16% | 3.85% | 5.98% |
| **2025** | **+5.3%** | **0.41%** | **1.36%** | **2.06%** |
| **2026** | **+2.8%** | **0.14%** | **0.44%** | **0.67%** |

Funding is paid when traders are bullish and willing to pay to stay long. That is the same condition
under which the trend method earns, so the two rise and fall together instead of filling each other's gaps.

### Raw funding paid to shorts, per year, before costs (% of the amount traded)

| Coin | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 | Days negative |
|---|---|---|---|---|---|---|---|---|
| BTC | 17.3% | 30.6% | 4.2% | 7.9% | 11.9% | 5.1% | 3.1% | 12% |
| ETH | 27.5% | 37.5% | 0.8% | 8.3% | 13.0% | 4.9% | 2.0% | 12% |
| BNB | 2.3% | 21.7% | −12.6% | −8.5% | −3.2% | −2.1% | 2.6% | 33% |
| SOL | −3.9% | 28.8% | −38.1% | 1.4% | 13.6% | 0.4% | −0.2% | 27% |
| DOT | 8.9% | 42.2% | −14.3% | 1.6% | 11.5% | 1.1% | −3.5% | 36% |
| TRX | 16.4% | 28.0% | −15.8% | −3.6% | 3.4% | −0.5% | −9.5% | 38% |

2026 is a partial year. Several altcoins would have cost money for whole years.

### All 12 coins

| Share traded | Always in | Filtered | Liquidations (always / filtered) |
|---|---|---|---|
| 10% | 0.79% a year | 0.97% a year | 0 / 0 |
| 33% | 2.84% | 3.38% | 2 / 2 |
| 50% | 4.62% | 5.76% | 8 / 6 |

The liquidations came from altcoins that more than doubled within a single day; Dogecoin rose about 400%
in one day in January 2021. A bot that rebalances once a day cannot react to that.

## Why it was left out

1. **It does not solve the problem it was meant to solve.** The goal was income during flat stretches.
   In 2022 it would have paid 0.03% on the pool at the 10% size and 0.12% even at 50%.
2. **Safe sizing makes it small.** The 10% size survived everything in the history, including across all
   12 coins, but earned about 1.2% a year. The 90% held as margin earns nothing while it sits there.
3. **Larger sizing brings the risk back.** At 33–50% the margin buffer fell to 30–97% of the short for
   BTC and ETH, and altcoins were liquidated.
4. **It removes the "cannot go below zero" guarantee for that pool.** The trend bot only spends cash it
   has and only sells coins it holds. A short has no such floor; the loss is limited to the pool only if
   the pool is kept as a strictly isolated sub-account.
5. **The whole pool is exposed to the derivatives exchange,** not only the traded share, because the
   margin must sit there.
6. **It cannot be verified here.** It needs a futures connector, a margin and liquidation model in the
   backtester, and funding data in the audit. None of that can be tested without a futures account, and
   whether retail futures are available to the account holder in Denmark has not been checked.
7. **A simpler what-if is larger.** Modelling 3% a year on idle cash (the `cash_yield` setting) lifts the
   trend method from 16.0% to 19.1% a year and shortens its longest flat stretch from 726 to 437 days.
   That exceeds the 10% funding sleeve in every year except 2020 and 2021. This compares two modelled
   figures; it is not a recommendation about where to hold cash.

## Limits of the measurement

- It is a simplified daily simulation written for this question, not part of the bot's backtester, and the
  scripts are not kept in this repository.
- Costs and the 2.5% liquidation threshold are assumptions, not exchange quotes; real maintenance margins
  vary by coin and position size.
- Liquidation was checked once per day against the mark-price high. For the first weeks of history, where
  mark-price candles are missing, the spot high plus 1% was used instead.
- Raw futures candles contain spikes that never appeared on spot (ETH printed 323 on futures on
  13 March 2020 while spot peaked at 140). Checking against those instead of the mark price would have
  shown false liquidations; exchange rules on this could differ or change.
- Exchange failure, withdrawal freezes and forced position reductions by the exchange are not modelled.
- One exchange only. Funding rates differ between exchanges.
- Seven years with one large bull market is a small sample.

## What would justify revisiting this

- Funding rates that stay clearly positive through a flat or falling market, which the history does not show.
- A wish for extra income specifically in bull markets, with the derivatives exposure accepted.
- A futures test account, so a connector and margin model could be exercised before real money is used.
- A design that adds margin automatically as prices rise, which would allow a larger share than 10% with
  liquidation still remote. This would need intraday monitoring, not a once-a-day check.

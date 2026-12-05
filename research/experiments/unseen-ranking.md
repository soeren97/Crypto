# Does the coin ranking predict on coins it was never designed on?

**Date:** 5 December 2026
**Status:** measured. **The ranking does not generalise:** on coins outside the universe the score predicts the *wrong* way. Nothing changes in the frozen method.

This file is written in two steps, like the other write-ups here. The declaration was committed before any
result on the unseen coins was computed; results and verdict are appended after.

This is a **measurement of the unchanged method, not a new variant**: the score, the coin filter and the
parameters are exactly those in [model.json](../../model.json) and `cryptobot/strategy.py`. Nothing in
`cryptobot/` changes and `research.prior_trials` is not raised. It reuses the signal and the splits
already looked at in [ranking-diagnostic.md](ranking-diagnostic.md) (the score; BTC filter fully on versus
not; by year; ranked among the eligible), so it is not a clean pre-declaration in that sense: those splits
were chosen after seeing the universe data. What is new is the set of coins.

## Declaration (written before running)

### Question

The score was designed and its windows were calibrated on the coins of the dynamic universe (data/universe.json:
186 coins that were ever among the 30 most traded). On those coins its rank correlation with next week's
return is +0.036 (t 1.99) over all weeks and +0.094 (t 2.99, walk-forward) in weeks when the BTC filter is
fully on. Does the same score, unchanged, rank coins it never saw? No orders are simulated, so how thinly a
coin trades does not distort the test.

### The unseen coins

- Every coin with a USDT daily file in the main checkout's `data/` (719 files), passed through
  `universe.exclusion_reason` (bases known = the files plus `universe.json`'s excluded list) and
  `universe.split_at_gaps`, exactly as `build_candidates` does. A part whose name is not in
  `universe.json` candidates is unseen. Result: **502 unseen coins, 366 of them with 400+ days** (the brief
  said about 497/362; the data directory has a few more files now). The exclusions match `universe.json`
  exactly (26 stablecoin/fiat, 11 tracking another asset, 1 too little history).
  *Correction (5 December, after running): the guess about more files was wrong. The difference is the
  five parts that `split_at_gaps` creates (CVC~2022, KEY~2023, STRAX~2024, VEN~2018, VIDT~2022), four of
  them with 400+ days: 497 tickers, 362 with 400+ days, before splitting.*
- **Excluded from the primary set (decided before running):** 93 Binance tokenized shares and ETFs
  (ticker ending in "B", first candle on or after 2026-06-01: NVDAB, TSLAB, SQQQB, UVXYB, ...) and BEAR
  and BULL (Binance's 3x leveraged BTC tokens). They are not coins, and `exclusion_reason` lets them
  through: `PEGGED` lists only a handful of the tokenized shares, and the leveraged-token rule needs a
  non-empty prefix before "BULL"/"BEAR". The rule also catches BBB (listed 2026-10-14), which may be a
  crypto token; it is kept out with the rest. The tokenized shares have at most 176 days of history, so few
  ever get a score. Results including them are shown as a sensitivity. The lists are in
  [unseen-ranking-coins.json](unseen-ranking-coins.json) (same shape as `data/universe.json`, plus
  `excluded_from_primary`). **Primary set: 407 coins.**
- BTC is loaded only to compute the BTC filter; it is never in an unseen statistic.

### Caveats stated up front

- **Selection bias against the ranking.** "Never among the 30 most traded" is known only in hindsight. A
  coin whose momentum kept going tended to become heavily traded and thus a candidate, so the unseen set
  is tilted towards coins whose rallies faded. A negative result is therefore weaker evidence than a
  positive one.
- **New in coins, not in time.** The weeks are the same weeks; market-wide moves are shared with the
  universe. This tests whether the score is specific to the coins it was fitted on, not whether it holds in
  the future (that is the holdout's job).
- With hundreds of coins a week, each weekly correlation is less noisy, so a small correlation can clear
  t ≥ 2. The like-for-like comparison of *size* with +0.094 is the "12 most traded unseen coins" cell.

### What is measured

Rank correlation (Spearman) between the score (`strategy.compute_signals` at model.json parameters, same
risk settings as the bot) and each coin's next-7-day return, on non-overlapping weekly samples. The sample
dates are those of `ranking_diagnostic.py` / `analysis.signal_power`: rows `warmup_days, +7, +7, ...` of the
universe panel's dates (the unseen panel is reindexed to the same dates, asserted equal); a week needs at
least 4 coins. t = mean / std × √weeks. Walk-forward period from 2020-03-04; full history from 2018.

Sets, each split into all weeks / BTC filter fully on / partly or off, full history and walk-forward, and
by year:

1. **All unseen** coins with a valid score that day (primary set; and including tokenized shares).
2. **Eligible unseen**: passing the bot's coin filter (trend, momentum, BTC filter, 200 days of history,
   USD 5 million median daily volume; `compute_signals` without a membership column).
3. **12 most-traded unseen** each day (`universe.membership` over the unseen coins' volume, 12 coins, 90
   days; closest to how the bot ranks), and eligible among those.
4. **Universe members** (the real thing), computed by the same function: it must reproduce +0.036 / t 1.99
   (all weeks, full), +0.029 / 1.48 (walk-forward), +0.094 / 2.99 (filter fully on, walk-forward) and
   −0.017 / −0.69 (other weeks, walk-forward), or the difference is explained.

Spreads (returns are means, so outliers matter here):

- **Top minus bottom fifth by score**: each week, mean (and median) next-week return of the top 20% of
  coins by score minus the bottom 20% (n // 5 coins each, at least 5 coins that week); averaged over
  weeks, t across weeks.
- **Eligible minus not eligible**: within each week with at least 3 coins on each side, mean and median
  next-week return of eligible minus not eligible, t across weeks. Also among coins that pass the history
  and volume gates only, to separate the trend filter from the volume gate. The pooled figures that
  `analysis.signal_power` reports (all eligible coin-weeks against all others) are shown for comparison
  only: they mostly measure market timing, because nothing is eligible when the BTC filter is off.

Outliers: number of coin-weeks with a next-week return above +300% (also above +100%, and below −90%) in
each set. The spreads and the correlations are recomputed with coin-weeks above +300% dropped.

### How the result will be read (fixed now)

Primary cell: **all unseen coins (primary set), walk-forward, BTC filter fully on.**

- **The ranking generalises** if the primary correlation is positive with t ≥ 2 *and* the 12-most-traded
  unseen cell (walk-forward, filter fully on) is positive (any t).
- **Inconclusive** if the primary correlation is positive with t < 2, or positive with t ≥ 2 but the
  12-most-traded cell is zero or negative.
- **Does not generalise** if the primary correlation is zero or negative.
- Dropping coin-weeks above +300% must not change this reading; if it does, that is reported and the
  trimmed reading is the cautious one.
- Secondary cells (eligible, by year, full history, including tokenized shares) describe the result; one
  t ≥ 2 among them is not a confirmation.
- Size: the unseen figure is compared with +0.094; "about as strong" means the 12-most-traded cell is at
  least half of it (+0.047).

Whatever the outcome, nothing in the method changes: the method is frozen and this is a measurement.

## Addendum: follow-up cells chosen after seeing the result (post hoc)

Written after the declared run, before running these. The declared run reproduced the universe figures
exactly and gave a clearly **negative** correlation on unseen coins (all of them and the 12 most traded),
so the declared reading is "does not generalise". These cells only try to explain why; they do not change
that reading. Chosen after seeing the result, so they are explanations to weigh, not tests.

- **A. Hindsight-free set.** The unseen set is defined by never reaching the top 30, which is hindsight.
  Point-in-time alternative: every coin (universe candidates plus the primary unseen set) with a score,
  *excluding that day's universe members*. Also candidates that are not members that day, alone. Anchor:
  all candidate coins including members (the audit's measure before 3 December) must reproduce −0.019
  (t −1.64); and the 12 most traded over the combined set must equal the panel's membership.
  Reading: if A is still clearly negative (t ≤ −2 in walk-forward, filter fully on or all weeks), the
  hindsight selection does not explain the result; if near zero or positive, it largely does.
- **B. Volatility.** The score correlates more with volatility among unseen coins than among members, and
  [ranking-diagnostic.md](ranking-diagnostic.md) found volatility itself predicts strongly negatively in
  rank (−0.131). Measured: volatility's own rank correlation on the unseen set, and the score's partial rank
  correlation with volatility held fixed (within each week), on unseen coins, members and set A.
  Reading: if the volatility-neutral figure on unseen coins is near zero (|t| < 2), the negative result is
  the known volatility effect showing through the score; if still clearly negative, it is not only that.
- **C. Next tier.** Coins ranked 13–24 by point-in-time 90-day median volume over all coins (candidates
  plus primary unseen): the bot's own selection rule, one band down. Descriptive.
- **D. Data artefacts.** Five unseen coins have a token swap inside a gap shorter than 7 days, which
  `split_at_gaps` does not split: COCOS (×1295 on 2021-01-23), DREP (×108, 2021-04-02), BNX (÷110,
  2023-02-22), QUICK (÷1000, 2023-07-21), SUN (÷1000, 2021-06-18). The primary cell is recomputed without
  them. Should not change anything (rank correlation over about 190 coins a week).

### Files

- [unseen_ranking.py](unseen_ranking.py) — run from the worktree or repository root:
  `python research/experiments/unseen_ranking.py --coins-only` writes the coin list;
  `python research/experiments/unseen_ranking.py` computes everything and writes
  [unseen-ranking.json](unseen-ranking.json). Reads market data from the main checkout via `harness.py`.

## Results (data to 2026-12-02; 456 weekly samples from 2018-03-05)

The machinery checks out: on universe members the script reproduces the known figures to the digit
(+0.036 / t 1.99 all weeks; +0.029 / 1.48 walk-forward; +0.094 / 2.99 filter fully on; −0.017 / −0.69
otherwise; +0.071 / 2.21 ranked among the eligible). The unseen panel has the same dates as the universe
panel, and the BTC filter is identical in both. Unseen coins only get scores from late 2019 on, so their
full-history and walk-forward figures are nearly the same numbers.

### Rank correlation of score with next week's return (walk-forward, 2020-03-04 on)

| Coins | Coins a week | All weeks | BTC filter fully on | Partly or off |
|---|---|---|---|---|
| Universe members (the real thing) | 12 | +0.029 (t 1.48) | **+0.094 (t 2.99)** | −0.017 (t −0.69) |
| Universe members, eligible only | | +0.074 (t 2.39) | +0.083 (t 2.49) | +0.046 (t 0.62) |
| **Unseen, all (primary)** | 194 | −0.086 (t −10.6) | **−0.082 (t −6.83)** | −0.089 (t −8.10) |
| Unseen, including tokenized shares | | −0.086 (t −10.6) | −0.082 (t −6.83) | −0.089 (t −8.04) |
| Unseen, eligible only | 9 | −0.057 (t −1.91) | −0.090 (t −2.63) | +0.028 (t 0.48) |
| **Unseen, 12 most traded** | 11 | −0.070 (t −3.57) | **−0.078 (t −2.56)** | −0.064 (t −2.51) |
| Unseen, 12 most traded, eligible only | 4 | −0.089 (t −1.80) | −0.093 (t −1.73) | −0.069 (t −0.53) |

Full history (2018 on), filter fully on: members +0.081 (t 2.75), unseen −0.088 (t −6.93), unseen 12 most
traded −0.086 (t −2.85).

**By year**, all weeks, unseen (primary): 2020 −0.097, 2021 −0.145, 2022 −0.085, 2023 −0.086, 2024 −0.095,
2025 −0.073 (each t between −3.1 and −6.9), 2026 −0.019 (t −0.9). With the filter fully on: 2020 −0.099,
2021 −0.143, 2023 −0.096, 2024 −0.074, 2025 −0.055, 2026 +0.001. Members over the same years (all weeks,
2020–2026): +0.035, +0.005, −0.028, −0.005, +0.014, +0.114, +0.047. The negative sign on unseen coins is
structural: it holds with the filter on and off, and in every full year from 2020 to 2025.

### Returns: top against bottom fifth, eligible against not (walk-forward, filter fully on, per week)

| | Members | Unseen (primary) | Unseen, 12 most traded |
|---|---|---|---|
| Top minus bottom fifth by score, mean | +3.8% (t 2.13) | −0.5% (t −0.49) | −0.1% (t −0.11) |
| same, median | (= mean, see note) | **−2.5% (t −4.90)** | (= mean) |
| same, mean without coin-weeks > +300% | +2.5% (t 2.23) | −1.1% (t −1.69) | −0.1% |
| same, mean, without the five token-swap coins (D) | | −0.6% (t −0.67) | −0.7% (t −0.56) |
| Eligible minus not eligible, mean | +0.2% (t 0.14) | −0.4% (t −0.19) | +1.2% (t 1.19) |
| same, median | | **−2.2% (t −4.62)** | −0.2% (t −0.15) |
| same, mean without > +300% | | −2.2% (t −3.83) | |
| same, mean, without the five token-swap coins (D) | | **−2.3% (t −3.87)** | +1.1% (t 1.10) |
| Eligible minus not, among coins passing history and volume gates, mean / median | | −1.0% (t −1.19) / −2.0% (t −3.12) | |
| same, without the token-swap coins (D), mean / median | | −1.4% (t −1.69) / −2.2% (t −3.13) | |

Note: with about 12 coins a week a fifth is 2 coins, so the median of the fifth equals its mean. The rows
marked D were added after seeing the results (see the addendum): the untrimmed means on unseen coins turned
out to be driven by two fake returns, DREP ×92 on the eligible side and COCOS ×1088 on the other.

- **Score fifths:** on unseen coins the high-score coins have clearly lower *median* returns (−2.5% a
  week, t −4.9), but their *mean* is not clearly lower (−0.6%, t −0.7 with the token swaps removed). Profit
  follows the mean, so: on unseen coins the score does not pick winners, and in typical weeks it picks
  losers.
- **Does the trend filter separate winners from losers?** On members, no detectable separation within the
  same week (+0.2%, t 0.14, 57 weeks). On unseen coins it picks losers, in mean as well as median once the
  token swaps are removed (−2.3% a week, t −3.9). Among unseen coins passing the history and volume gates
  the mean is −1.4% (t −1.7), median −2.2% (t −3.1). The pooled figure the audit shows (eligible coin-weeks
  +2.05% against −0.16% for the rest, members, all weeks) is market timing: nothing is eligible when the
  BTC filter is off. The filter's demonstrated value is *when* to hold, not *which* coin.

### Outliers

| Set | Coin-weeks | > +300% | > +100% | < −90% |
|---|---|---|---|---|
| Members | 5,174 | 1 (DOGE, April 2021, +478%) | 7 | 0 |
| Unseen (primary) | 61,015 | 14 | 166 | 4 |
| Unseen, 12 most traded | 3,884 | 0 | 6 | 0 |

Two of the 14 are not returns but token swaps (see D below): COCOS ×1088 (week of 2021-01-18) and DREP ×92
(2021-03-29). The other twelve (BANK, TFUEL, ALPACA, SYN, TUT, CVC, MOVR, ATM, XVG, GXS, NU, VTHO; +312%
to +532%) look like real pumps but were not checked one by one. Dropping all coin-weeks above +300% changes
the rank correlations by at most 0.001 (primary, filter on: −0.083, t −6.94) and changes no reading. The
spreads move more (they are means), as the table shows. The cleaner correction is removing the five
token-swap coins (D), which keeps the real pumps; the D rows are the ones to read for means.

### Reading, as declared

Primary cell (unseen, walk-forward, filter fully on): **−0.082, t −6.83. The ranking does not generalise.**
The 12-most-traded cell, the like-for-like comparison with +0.094, is −0.078 (t −2.56): not half as strong,
but the opposite sign. Trimming does not change this. None of the secondary cells is positive with t ≥ 2.

## Post-hoc follow-up (addendum cells A–D, chosen after seeing the above)

| Cell (walk-forward) | All weeks | Filter fully on |
|---|---|---|
| Anchor: all candidate coins incl. members (old audit measure; full history −0.019, t −1.64: reproduced) | −0.037 (t −4.10) | −0.027 (t −1.91) |
| **A. Every coin outside that day's universe** (candidates + unseen, point in time, about 290 a week) | **−0.071 (t −9.94)** | **−0.072 (t −6.81)** |
| A. Candidate coins outside that day's universe only (about 100 a week) | −0.051 (t −5.83) | −0.053 (t −3.76) |
| **C. Volume rank 13–24 that day** (the bot's own rule, one band down; 12 a week) | −0.023 (t −1.22) | −0.052 (t −1.74) |
| B. Volatility's own correlation, unseen / members | −0.102 (t −11.0) / −0.131 (t −5.56) | −0.112 / −0.141 |
| **B. Score with volatility held fixed, unseen (primary)** | **−0.055 (t −6.14)** | −0.056 (t −4.49) |
| B. same, unseen 12 most traded | −0.024 (t −1.18) | −0.048 (t −1.48) |
| B. same, every coin outside the universe | −0.040 (t −4.88) | −0.044 (t −4.05) |
| B. same, universe members | +0.060 (t 2.99) | +0.114 (t 3.68) |
| D. Unseen (primary) without the five token-swap coins | −0.087 (t −10.66) | −0.083 (t −6.99) |

The 12 most traded coins over the combined set equal the panel's universe membership on every day (checked).

- **A: not hindsight.** Coins outside the universe *at the time*, chosen with no knowledge of the future,
  show the same negative correlation (−0.072, t −6.8, filter on). Even candidate coins in the weeks they
  were outside the top 12 are negative. So "coins that never made the top 30" being a hindsight set does not
  explain the result.
- **B: partly volatility, not only.** The score lines up with volatility more on unseen coins (rank
  correlation 0.385) than on members (0.217), and high-volatility coins have lower median returns.
  Holding volatility fixed shrinks the unseen figure from −0.086 to −0.055 but it stays clearly negative
  (t −6.1). Among the 12 most traded unseen coins it goes to about zero. On members, holding volatility
  fixed makes the ranking *stronger* (+0.114, t 3.68, filter on). This is a post-hoc look at a combination
  of two signals already examined; it is not a tested variant, and building on it would count as one.
- **C: the edge does not reach one band down.** Coins ranked 13–24 by trading volume, which the bot would
  rank if `universe_size` were 24, show −0.023 (t −1.2), and −0.052 (t −1.7) with the filter on. Nothing
  positive.
- **D:** the token-swap coins change nothing in rank correlations (as expected). They do drive the
  untrimmed *mean* spreads; the spreads without them (added after seeing that, so also post hoc) are in the
  returns table above.

## What it means

- **The ranking's predictive power is confined to the roughly 12 most-traded coins.** On every other set
  examined (all unseen coins, the most-traded unseen coins, everything outside the universe point in time,
  the next band of 12 by volume) the correlation is negative, clearly so except in the next band (no
  positive signal there): outside the top tier, high scores tend to fade the next week rather than continue. So the positive figure in the universe is not a general
  property of risk-adjusted momentum that carries over to new coins; it belongs to the most liquid coins,
  or to these coins over this history. It is not proof that the windows were overfitted (they were fitted
  on the universe, and the score is generic), but it is a reason to trust the universe figure less, not
  more.
- **It is consistent with how the bot is built**, since the bot only ranks the 12 most traded coins each
  day. It gives no support for widening the universe (`universe_size`): the next 12 coins by volume show no
  positive signal and coins further down point the wrong way. No backtest with a wider universe was run.
- **The trend filter's demonstrated value is timing, not selection**: within a week there is no detectable
  separation among members, and on unseen coins its picks do worse in mean and median.
- **No change to the method** (frozen). The audit's warning about the ranking stands, with one more reason.

## Other findings (not fixed; reported)

- **`universe.PEGGED` misses most tokenized shares.** 93 Binance tokenized shares and ETFs (NVDAB, TSLAB,
  SQQQB, UVXYB, ...: ticker + "B", listed from June 2026) pass `exclusion_reason`, as do BEAR and BULL
  (3x BTC tokens; the leveraged rule requires a prefix). None is a candidate today, but one that becomes
  heavily traded would enter the universe at the next `universe` rebuild. Here they hardly matter: BULL
  and BEAR have 75 days of data and never get a score; the tokenized shares get one only in the last few
  weeks (including them moves no rank correlation by more than 0.004).
- **`split_at_gaps` misses token swaps inside short gaps.** COCOS (×1295 across a 4-day gap, 2021-01-23),
  DREP (×108, 4 days, 2021-04-02), BNX (÷110, 6 days, 2023-02-22), QUICK (÷1000, 4 days, 2023-07-21) and
  SUN (÷1000, 4 days, 2021-06-18) each stay one continuous coin with a 100–1000× price jump. All five are
  outside the universe, so the bot and the audit are unaffected today; if one were a candidate, its
  returns, momentum and stops around the swap would be wrong. A scan of all candidates for day-to-day
  moves above 10× or below 1/10 found only LUNA's 2022 collapse, which is real and whose relisting is split
  correctly (18-day gap).

## Reproduce

From the worktree (or repository) root, with market data in the main checkout's `data/`:

    python research/experiments/unseen_ranking.py

It reuses [unseen-ranking-coins.json](unseen-ranking-coins.json) (rebuild with `--coins-only`) and writes
[unseen-ranking.json](unseen-ranking.json) (under a minute, one process).

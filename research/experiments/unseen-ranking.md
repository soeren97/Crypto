# Does the coin ranking predict on coins it was never designed on?

**Date:** 5 December 2026
**Status:** declared, not yet run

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

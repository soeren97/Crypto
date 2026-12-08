---
name: freeze
description: Re-freeze the method after an adopted change - optional refit, one counted audit, freeze, update the README and commit. Restarts the unseen holdout.
disable-model-invocation: true
---

# Re-freeze the method

Freezing starts the holdout over: results since the old `holdout_start` stop counting as unseen. The owner
typing `/freeze` is the go-ahead for that, but stop and ask if anything below does not hold.

## 1. Preconditions (stop if any fails)

- `git status --short` is clean and the method change is committed. The fingerprint is read from the
  files on disk, so uncommitted edits would be frozen.
- `python -m unittest discover -s tests` passes.
- The fingerprint differs from the freeze (one-liner in CLAUDE.md). If it is the same there is nothing
  to freeze: say so and stop.
- If a refit is planned: ask the owner whether the paper trader is running, since `fit` replaces the
  `model.json` it trades on.

## 2. Decide whether to refit and audit

- **The change can alter results** (strategy, backtest, optimize, tranches code, or any `METHOD_KEYS`
  setting): refit and run one audit (step 3). Example: 40f3a6f (tranches adopted).
- **Results are provably identical** (e.g. a universe filter that leaves the candidate list and the full
  backtest the same to the cent, 999cfaa): no fit, no audit; show the before/after
  `backtest --offline` figures and go to step 4. The next `analyze` will log the fingerprint.
- Unsure: ask the owner.

## 3. Fit and one audit, on one data snapshot

`freeze` reads only cached data, so fetch once and keep everything else offline:

```powershell
python -m cryptobot fetch
python -m cryptobot fit --offline
python -m cryptobot analyze --offline
```

Run `analyze` exactly once (each new fingerprint is a counted attempt). Each takes minutes: run in the
background. Note the walk-forward period, growth, Sharpe and worst drawdown from `fit`, and the score,
grade, attempts counted and deflated Sharpe from `analyze` (also in the new last line of
`research/trials.jsonl`).

## 4. Freeze and check

```powershell
python -m cryptobot freeze
```

Check that `research/freeze.json` has the current fingerprint and, if step 3 ran, that its
`holdout_start` equals `data_through` in the new trials line. With tranches it is the last day closed for
every tranche, which can be a day or two before the newest candle.

## 5. Write it down

- README.md: in the section of the change that was adopted, one paragraph: the audit (date, attempts
  counted, score and grade, deflated Sharpe), then "The design was then frozen again (fingerprint
  `<fp>`): only results after `<holdout_start>` are unseen." Update any walk-forward figures the refit
  changed.
- docs/strategy-review-2026-12.md: the `**Status:**` line (date, what was adopted, fingerprint, holdout).
- research/experiments/README.md: only if an experiment there was adopted.

## 6. Commit

Commit `model.json` (if refitted), `research/freeze.json`, `research/trials.jsonl` and the docs together.
Summary like "Re-freeze with <change>: fit, one counted audit, freeze"; the body gives the walk-forward
figures and period, the logged fingerprint with attempts, score and deflated Sharpe, and the freeze date
with the holdout start.

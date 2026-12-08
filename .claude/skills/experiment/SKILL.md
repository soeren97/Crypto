---
name: experiment
description: Test a trading idea or measure the frozen method the way this repo does - declare first, run on a branch with the shared harness, write up, index and count. Use for any new strategy variant, lever, diagnostic or re-measurement.
---

# Run an experiment

The order matters: the declaration is committed before any result exists. Arguments: the idea and a
short kebab-case name.

## 1. Classify it

- **Variant** (changes what the method does): every variant run is a counted trial.
- **Diagnostic** (measures the unchanged method, e.g. at other close hours, on other coins) or a
  **re-measurement** of already-counted variants: not counted. Say which in the declaration.

## 2. Set up off main

- Code goes on branch `experiment/<name>` in a worktree (`.claude/worktrees/` is gitignored). New
  behaviour sits behind a config switch whose default leaves the method unchanged.
- Main's method fingerprint must not change; assert it in the runner if `cryptobot/` code is touched.
- The declaration and results are committed on that branch first (their commit times are the proof
  that the declaration came first). They reach main by copying, not merging:
  `git checkout experiment/<name> -- research/experiments/<name>.md <name>.json <runner>.py`.
  A branch that changes `cryptobot/` is never merged into main unless the variant is adopted; a
  research-only branch may be merged.

## 3. Declare, then commit

`research/experiments/<name>.md`, before any number is seen:

- Date and `**Status:** declared, not run`.
- What is tested and why; the variants, each with its settings and whether it counts.
- Baseline and controls that must pass before anything is read: the baseline reproduces the last known
  figures (e.g. final equity and order count to the cent), fingerprint unchanged, no data after the
  freeze's `holdout_start`.
- The pass bar, by default the one in research/experiments/README.md: walk-forward Sharpe about +0.05 over
  baseline, at most 2 points more drawdown, the gain survives 2x costs and fills a day late, not carried by
  one year, no explosion in orders. Add after tax at 37% when turnover changes, and "holds at most close
  hours" when the hour could matter.
- How each outcome will be read.

Commit the declaration (with the runner if written): "<Name>: declaration (not yet run)".

## 4. Run with the harness

Runner `research/experiments/<name_snake>.py` uses `harness.setup(<worktree root>)` and `h.evaluate(...)`,
which cut at the holdout and never touch `model.json` or `trials.jsonl`. Never run `analyze` or `fit` on
main for an experiment. Save raw output to `<name>.json`. Long runs go in the background. If a control
fails, stop and report; do not read the variants.

## 5. Write up and index

- Under the declaration in `<name>.md`: status "run", results table against the baseline, the verdict by
  the declared rule. Anything noticed afterwards is labelled post hoc, a hypothesis only.
- research/experiments/README.md: a row or follow-up section (write-up link, variants, best walk-forward
  Sharpe, why or why not).
- README.md: a short "Tried and rejected" (or "Measured, not built") section if it answers a question an
  owner would ask.

## 6. Count and commit

Commit the results on the branch ("<Name>: results - <one-line verdict>"), copy the write-up files to
main, then add the index rows and, for counted variants, run `/count-trials` on main.
Adopting is the owner's decision. If adopted, the switch moves into `cryptobot/` on main, tests are added,
and the owner runs `/freeze`.

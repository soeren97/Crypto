---
name: count-trials
description: Add counted experiment variants to research.prior_trials and report the new attempt count and deflated Sharpe ratio. Use after an experiment's variants have been run.
---

# Count trials

Every declared variant that was run counts, failures included. Diagnostics of the unchanged method,
controls and re-measurements of counted variants do not. Arguments: the experiment and its number of
counted variants.

## 1. Raise the count

In `cryptobot/config.py`, `DEFAULTS["research"]["prior_trials"]`: add the variants, and extend the comment
above it with the date, what they were and the write-up file. `research` is not in `METHOD_KEYS`, so the
fingerprint must not change: confirm with the one-liner in CLAUDE.md.

## 2. Attempts

```powershell
python -c "from cryptobot.config import load_config as L; from cryptobot.research import trial_count, method_fingerprint as F; c=L(); print(trial_count(c, F(c)))"
```

`total` is `prior_trials` plus the distinct logged fingerprints (plus the current one if not yet logged).

## 3. Deflated Sharpe ratio, without logging a trial

Do not run `analyze`. Reproduce what it does (`cryptobot/analysis.py`, `deflated_sharpe(oos_r[1:], total)`
on the walk-forward equity of `optimize.fit`), through the harness so the panel ends at the holdout:

```python
import sys; sys.path.insert(0, r"C:\Code\Misc\Crypto\research\experiments")
import harness
from cryptobot.metrics import deflated_sharpe
h = harness.setup(r"C:\Code\Misc\Crypto"); cfg = h.cfg()
eq = h.optimize.fit(h.panel(cfg), cfg, verbose=False, save=False, use_cache=False)["wf"]["oos_equity"]
r = eq.pct_change().fillna(0.0).to_numpy()[1:]
for n in (OLD_TOTAL, NEW_TOTAL): print(n, deflated_sharpe(r, n))
```

First check that `OLD_TOTAL` reproduces the last `deflated_sharpe` in `research/trials.jsonl` (3
decimals). If it does not, report only the attempt count and say the deflated Sharpe was not recomputed.
`dsr` is the probability, `sharpe_bar` the luck bar.

## 4. Write it down and commit

Same sentence in the experiment's README.md section and in research/experiments/README.md: "N variants
raise `research.prior_trials` from X to Y (Z attempts with the K logged fingerprints); the deflated
Sharpe ratio falls from A% to B% (the luck bar rises from a Sharpe of s to t)."

Commit config.py and the docs: "Count <experiment>: prior_trials X -> Y", body with attempts and deflated
Sharpe, and "The method fingerprint (<fp>) and the freeze are unchanged."

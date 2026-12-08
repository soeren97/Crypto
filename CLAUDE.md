# cryptobot

Rule-based crypto trend trader (spot, long only, paper mode) plus an audit of its own method. The owner
cares more about an honest measurement than a better number. README.md is the source of truth for
figures and decisions; research/experiments/README.md indexes every experiment. Python 3.13, numpy and
pandas pinned in requirements.txt. Windows, PowerShell.

## Commands and what they write

| Command | Writes | Run it unasked? |
|---|---|---|
| `python -m unittest discover -s tests` | nothing | yes (real-data tests skip without `data/`) |
| `python -m cryptobot backtest --offline`, `status`, `-h` | nothing | yes |
| `python -m cryptobot fetch` | `data/` | yes, if the task needs fresh candles |
| `python -m cryptobot tax` | `reports/`, `data/` (ECB rates) | yes |
| `python -m cryptobot fit` | `model.json` (the parameters the trader uses) | no |
| `python -m cryptobot analyze` | `research/trials.jsonl`, `reports/` | no: see below |
| `python -m cryptobot freeze` | `research/freeze.json` | no: `/freeze` only |
| `python -m cryptobot universe` | `data/universe.json` | no (minutes of downloads) |
| `run`, `resume`, `live-check` | `state/`, exchange | never |

`fit`, `backtest`, `analyze` and `tax` download new candles unless given `--offline`.

## Research hygiene (the rules that matter most)

- **The method fingerprint** (`cryptobot/research.py`) hashes the code of `METHOD_FILES` (strategy.py,
  backtest.py, optimize.py, universe.py, tranches.py; comments ignored) and the `METHOD_KEYS` settings of
  the merged config, *including defaults in `config.py`*. Any change there, even a refactor, makes a new
  fingerprint and voids the holdout. Ask before touching those files or keys on main.
- **`analyze` logs a trial.** A new fingerprint is a permanent counted attempt and lowers the deflated
  Sharpe ratio. Never run it to check something; use `backtest --offline` or the experiment harness.
- **Never hand-edit** `research/trials.jsonl` or `research/freeze.json`.
- **The holdout:** data after `holdout_start` in freeze.json is the only unseen test. Experiments must not
  look at it (`research/experiments/harness.py` cuts panels there).
- **Declare before running:** an experiment's variants, pass bar and how it will be read are committed
  before any result is seen. Counted variants raise `research.prior_trials` (`/count-trials`).
- **Experiments live off main:** code on an `experiment/<name>` branch or a worktree, write-up and JSON in
  `research/experiments/`. Only an adopted variant enters `cryptobot/`, followed by `/freeze`.

Check the fingerprint against the freeze (read-only):

```powershell
python -c "from cryptobot.config import load_config; from cryptobot.research import method_fingerprint, load_freeze; print(method_fingerprint(load_config()), load_freeze()['fingerprint'])"
```

## Safety

Paper mode only. Never set `live.mode` to `"live"`, set `CRYPTOBOT_CONFIRM_LIVE`, or read, write or ask
for API keys. Leave `state/` alone (the running bot's books and trade log); `data/`, `state/` and
`reports/` are gitignored.

## Writing

Plain English, short sentences, every figure with its date and what it was measured on (walk-forward or
full history, before or after tax). Say what was not checked. Rejected ideas are written up as carefully as
adopted ones. Commit messages: a one-line summary, then a body with the figures, ending with the
Co-Authored-By line.

"""Research bookkeeping: what has been tried, and which data is still unseen.

Every look at backtest results that leads to a design change uses up some of the
history as a fair test. Two records keep that honest:

* research/trials.jsonl - one line per `analyze` run, tagged with a fingerprint of
  the method (strategy code and every setting that changes its results). The
  number of distinct fingerprints, plus `research.prior_trials` for variants tried
  before this log existed, is the number of trials the significance test is
  corrected for (deflated Sharpe ratio).
* research/freeze.json - written by `python -m cryptobot freeze`. It records the
  method fingerprint and the date. Walk-forward results after that date are a
  genuinely unseen test, as long as the method is not changed. Changing the
  method afterwards voids the holdout, and the audit says so.

Both files live outside data/ and reports/ so they are kept (and can be committed).
"""
from __future__ import annotations

import ast
import hashlib
import json
from datetime import datetime, timezone

from .config import ROOT, write_json_atomic

RESEARCH_DIR = ROOT / "research"
TRIALS_PATH = RESEARCH_DIR / "trials.jsonl"
FREEZE_PATH = RESEARCH_DIR / "freeze.json"
# Source files whose logic decides what the backtest earns.
METHOD_FILES = ("strategy.py", "backtest.py", "optimize.py", "universe.py", "tranches.py")
# Settings that change results (not paths, display or live-execution details).
METHOD_KEYS = ("grid", "risk", "costs", "universe", "universe_mode", "universe_size", "universe_volume_days",
               "candidate_rank", "regime_coin", "warmup_days", "walk_forward", "cash_yield", "data_quote", "start_date",
               "tranches",
               # with size-dependent slippage the account size changes results
               "initial_capital")


def method_fingerprint(cfg: dict) -> str:
    """Changes when the method changes; ignores comments and formatting in the code."""
    h = hashlib.sha1()
    pkg = ROOT / "cryptobot"
    for name in METHOD_FILES:
        h.update(ast.dump(ast.parse((pkg / name).read_text(encoding="utf-8"))).encode())
    h.update(json.dumps({k: cfg.get(k) for k in METHOD_KEYS}, sort_keys=True, default=str).encode())
    return h.hexdigest()[:12]


def load_trials() -> list[dict]:
    if not TRIALS_PATH.exists():
        return []
    rows = []
    for line in TRIALS_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def record_trial(fingerprint: str, cfg: dict, summary: dict) -> None:
    RESEARCH_DIR.mkdir(parents=True, exist_ok=True)
    row = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "fingerprint": fingerprint,
           "universe_mode": cfg.get("universe_mode", "fixed"), **summary}
    with TRIALS_PATH.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, default=str) + "\n")


def trial_count(cfg: dict, current: str) -> dict:
    seen = {t["fingerprint"] for t in load_trials()} | {current}
    prior = int(cfg.get("research", {}).get("prior_trials", 0))
    return {"logged": len(seen), "prior": prior, "total": len(seen) + prior}


def load_freeze() -> dict | None:
    if FREEZE_PATH.exists():
        return json.loads(FREEZE_PATH.read_text(encoding="utf-8"))
    return None


def freeze(cfg: dict, data_through: str) -> dict:
    """Marks the method as final: everything after `data_through` is the unseen test."""
    rec = {"frozen_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "holdout_start": data_through,
           "fingerprint": method_fingerprint(cfg), "universe_mode": cfg.get("universe_mode", "fixed")}
    write_json_atomic(FREEZE_PATH, rec)
    return rec

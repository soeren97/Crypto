"""Hashes of what a memory change must not alter: the panels, the backtest and the calibration grid.

    python tools/memory/result_hashes.py --save before.json     # before the change
    python tools/memory/result_hashes.py --compare before.json  # after it; exit code 1 if anything differs

Cached candles only, writes nothing in the repo (the grid runs without its cache); about a minute. Keep
the saved file outside the repo. Also prints the method fingerprint: a change outside METHOD_FILES and
METHOD_KEYS must leave it as it was.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import cryptobot  # noqa: E402,F401  first, as `python -m cryptobot` does
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from cryptobot.config import active_params, load_config  # noqa: E402
from cryptobot.data import load_method_panels  # noqa: E402
from cryptobot.optimize import run_grid  # noqa: E402
from cryptobot.research import method_fingerprint  # noqa: E402
from cryptobot.tranches import as_books, run_method  # noqa: E402

SINCE = "2025-06-01"  # a fixed start, so a 500-day-style load hashes the same on any day


def _frame(h, df: pd.DataFrame) -> None:
    h.update(pd.util.hash_pandas_object(df, index=True).to_numpy().tobytes())


def panel_hash(panel: dict) -> str:
    h = hashlib.sha1()
    for hour, p in sorted(as_books(panel).items()):
        for field, df in sorted(p.items()):
            h.update(f"{hour}{field}{df.shape}{list(df.columns)}".encode())  # as when the README figures were taken
            _frame(h, df)
    return h.hexdigest()[:16]


def hashes() -> dict:
    cfg = load_config()
    out = {"fingerprint": method_fingerprint(cfg)}
    full = load_method_panels(cfg, update=False)
    out["panel_full"] = panel_hash(full)
    out["panel_since"] = panel_hash(load_method_panels(cfg, update=False, common_end=False, since=pd.Timestamp(SINCE)))
    res = run_method(full, active_params(cfg)[0], cfg)
    out["equity"] = hashlib.sha1(res.equity.to_numpy().tobytes()).hexdigest()[:16]
    out["weights"] = hashlib.sha1(pd.util.hash_pandas_object(res.weights).to_numpy().tobytes()).hexdigest()[:16]
    out["final_equity"] = repr(float(res.equity.iloc[-1]))
    grid = run_grid(full, cfg, verbose=False, use_cache=False)
    out["grid_returns"] = hashlib.sha1(np.ascontiguousarray(grid["returns"]).tobytes()).hexdigest()[:16]
    return out


def main(argv: list[str]) -> int:
    got = hashes()
    print(json.dumps(got, indent=1))
    if argv[:1] == ["--save"]:
        Path(argv[1]).write_text(json.dumps(got, indent=1), encoding="utf-8")
    elif argv[:1] == ["--compare"]:
        want = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        diff = [k for k in sorted(set(want) | set(got)) if want.get(k) != got.get(k)]
        print("identical" if not diff else f"DIFFERENT: {', '.join(diff)}")
        return 1 if diff else 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

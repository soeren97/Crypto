"""Peak RAM of the repo's main workloads, each in a fresh process (Windows).

    python tools/memory/measure.py                      # every workload, three runs each
    python tools/memory/measure.py load_full fit --runs 1

Uses cached candles only (no download) and writes nothing in the repo: `fit` runs with save=False and
without the grid cache. Workloads:

    imports     import the trader, calibration and tranche code (the floor of every command)
    status      `python -m cryptobot status`
    load_since  the last 500 days, as the trader's ordinary cycle loads them (a stand-in: it counts back
                from today, not from the books' oldest open day as live.history_days does)
    load_full   the whole history, as backtest, fit and a recalibrating cycle load it
    backtest    `python -m cryptobot backtest --offline`
    fit         whole-history load plus calibration, as in a recalibrating cycle

Figures and what they were measured on: README.md, "Memory trims".
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKLOADS = ["imports", "status", "load_since", "load_full", "backtest", "fit"]


def one(w: str) -> None:
    sys.path.insert(0, str(ROOT))
    import cryptobot  # noqa: F401  first, as `python -m cryptobot` does (it sets OPENBLAS_NUM_THREADS)
    import contextlib
    import io

    from winmem import memory

    t0 = time.perf_counter()
    if w == "imports":
        import cryptobot.optimize, cryptobot.trader, cryptobot.tranches  # noqa: F401
    elif w in ("status", "backtest"):
        from cryptobot.__main__ import main
        with contextlib.redirect_stdout(io.StringIO()):
            main(["status"] if w == "status" else ["backtest", "--offline"])
    elif w in ("load_since", "load_full", "fit"):
        import pandas as pd

        from cryptobot.config import load_config
        from cryptobot.data import load_method_panels
        cfg = load_config()
        if w == "load_since":
            since = pd.Timestamp.now("UTC").tz_localize(None).normalize() - pd.Timedelta(days=500)
            panel = load_method_panels(cfg, update=False, common_end=False, since=since)
        else:
            panel = load_method_panels(cfg, update=False)
        if w == "fit":
            from cryptobot.optimize import fit
            fit(panel, cfg, verbose=False, save=False, use_cache=False)
    else:
        raise SystemExit(f"unknown workload {w!r}; choose from {', '.join(WORKLOADS)}")
    m = memory()
    print(f"{w:<11} peak {m['peak']:4.0f} MB   at end {m['now']:4.0f} MB   committed {m['committed']:4.0f} MB   "
          f"{time.perf_counter() - t0:5.1f} s", flush=True)


def main(argv: list[str]) -> None:
    if argv[:1] == ["--one"]:
        return one(argv[1])
    runs = 3
    if "--runs" in argv:
        i = argv.index("--runs")
        runs = int(argv[i + 1])
        argv = argv[:i] + argv[i + 2:]
    for w in argv or WORKLOADS:
        if w not in WORKLOADS:
            raise SystemExit(f"unknown workload {w!r}; choose from {', '.join(WORKLOADS)}")
        for _ in range(runs):
            subprocess.run([sys.executable, __file__, "--one", w], check=True, cwd=ROOT)


if __name__ == "__main__":
    main(sys.argv[1:])

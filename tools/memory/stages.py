"""Where a load's memory goes, step by step (Windows).

    python tools/memory/stages.py               # whole history, as backtest and fit load it
    python tools/memory/stages.py 2025-07-26    # from that day on, as the trader's ordinary cycle does

Prints the working set and the peak so far, and the memory Python's tracemalloc sees (numpy and pandas
report to it) with its peak since the previous line. Tracing costs a few MB, so peaks here run a little
above measure.py's. Cached candles only; writes nothing.

Lines: after the daily panel (_load_dynamic), around each universe ranking (membership), after the
first coin's 4-hour bars, and around each tranche panel (shifted_panel). The calls are wrapped for this
process only; no repo code is changed.
"""
from __future__ import annotations

import sys
import tracemalloc
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import cryptobot  # noqa: E402,F401  first, as `python -m cryptobot` does

from winmem import memory  # noqa: E402

import cryptobot.data as D  # noqa: E402
import cryptobot.tranches as T  # noqa: E402
import cryptobot.universe as U  # noqa: E402
from cryptobot.config import load_config  # noqa: E402


def mark(tag: str) -> None:
    m = memory()
    cur, peak = tracemalloc.get_traced_memory()
    print(f"{tag:<30} working set {m['now']:5.0f}  peak {m['peak']:5.0f} | traced {cur / 2**20:5.0f}  "
          f"traced peak {peak / 2**20:5.0f}  (MB)", flush=True)
    tracemalloc.reset_peak()


def wrap(module, name: str, before: str | None, after) -> None:
    fn = getattr(module, name)

    def wrapped(*a, **k):
        if before:
            mark(before.format(*a))
        out = fn(*a, **k)
        mark(after.format(*a) if isinstance(after, str) else after())
        return out
    setattr(module, name, wrapped)


def main(argv: list[str]) -> None:
    since = argv[0] if argv else None
    cfg = load_config()
    tracemalloc.start()
    mark("imports")
    wrap(D, "_load_dynamic", None, "daily panel (_load_dynamic)")
    for mod in (U, T):  # tranches imported membership by name
        wrap(mod, "membership", "  before membership", "  after membership")
    count = [0]
    load_bars = D.load_bars

    def bars(*a, **k):
        out = load_bars(*a, **k)
        count[0] += 1
        if count[0] == 1:
            mark("first coin's bars")
        return out
    D.load_bars = bars
    wrap(T, "shifted_panel", "before shifted_panel h={2}", "after shifted_panel h={2}")
    D.load_method_panels(cfg, update=False, common_end=since is None, since=since)
    mark("done")


if __name__ == "__main__":
    main(sys.argv[1:])

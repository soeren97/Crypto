"""Memory kept by the bars after an update, with pandas' dedupe and with data._deduped.

    python tools/memory/dedupe_check.py

Stands in for a download without one: each coin's cached 4-hour bars are split into "cached" (all but
the last bar) and "fresh" (the last bar), joined as load_bars joins them, and deduplicated. All coins
are kept, as load_method_panels keeps them. pandas' `duplicated` leaves a hash table on every index;
_deduped (a numpy check) does not. Each way runs in its own process. Reads data/; writes nothing.
"""
from __future__ import annotations

import subprocess
import sys
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def one(way: str) -> None:
    sys.path.insert(0, str(ROOT))
    import cryptobot  # noqa: F401
    import pandas as pd

    import cryptobot.data as D
    files = sorted((D.DATA_DIR / "intraday_4h").glob("*_4h.pkl"))
    tracemalloc.start()
    keep = []
    for f in files:
        cached = pd.read_pickle(f)
        fresh, cached = cached.iloc[-1:].copy(), cached.iloc[:-1].copy()
        df = pd.concat([cached, fresh])
        keep.append(df[~df.index.duplicated(keep="last")].sort_index() if way == "pandas" else D._deduped(df))
        del cached, fresh, df
    held = tracemalloc.get_traced_memory()[0] / 2**20
    data = sum(k.to_numpy().nbytes + k.index.asi8.nbytes for k in keep) / 2**20  # values and times only
    print(f"{way:<8} {len(files)} coins: {held:.0f} MB held for {data:.0f} MB of bars")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--one"]:
        one(sys.argv[2])
    else:
        for way in ("pandas", "_deduped"):
            subprocess.run([sys.executable, __file__, "--one", way], check=True, cwd=ROOT)

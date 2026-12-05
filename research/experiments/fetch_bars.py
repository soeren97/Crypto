"""Download intraday Binance spot candles for the coins in data/intraday_4h (research only).

    python research/experiments/fetch_bars.py 1h        # -> <main checkout>/data/intraday_1h/<BASE>USDT_1h.csv

Same public endpoint and HTTP helper as the bot (cryptobot.data._get). Starts at each coin's first 4-hour
bar, stops before the holdout (2026-12-02). Files are written atomically; finished files are skipped,
so an interrupted run can simply be restarted.
"""
from __future__ import annotations

import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

import short_term_sim as st
sys.path.insert(0, str(st.ROOT))
from cryptobot.data import _get  # noqa: E402

CUTOFF_MS = int(st.CUTOFF.timestamp() * 1000)
WORKERS = 16   # ~1 s per request (latency-bound); 16 at a time is ~1/3 of the request-weight limit
COLS = ["time", "open", "high", "low", "close", "volume", "quote_volume"]


def fetch(base: str, interval: str, start: pd.Timestamp) -> pd.DataFrame:
    rows, start_ms = [], int(start.timestamp() * 1000)
    while start_ms < CUTOFF_MS:
        batch = _get("/api/v3/klines", {"symbol": f"{base}USDT", "interval": interval,
                                        "startTime": start_ms, "endTime": CUTOFF_MS - 1, "limit": 1000})
        if not batch:
            break
        rows.extend(batch)
        start_ms = int(batch[-1][0]) + 1
        time.sleep(0.05)
    df = pd.DataFrame([[r[0], r[1], r[2], r[3], r[4], r[5], r[7]] for r in rows], columns=COLS)
    df["time"] = pd.to_datetime(df["time"], unit="ms")
    for c in COLS[1:]:
        df[c] = df[c].astype(float)
    return df.drop_duplicates("time")


def main(interval: str) -> None:
    out_dir = st.MAIN_DATA / f"intraday_{interval}"
    out_dir.mkdir(exist_ok=True)
    src = sorted((st.MAIN_DATA / "intraday_4h").glob("*USDT_4h.csv"))

    def one(i: int, p: Path) -> None:
        base = p.name[: -len("USDT_4h.csv")]
        dest = out_dir / f"{base}USDT_{interval}.csv"
        if dest.exists():
            return
        first = pd.read_csv(p, usecols=["time"], nrows=1, parse_dates=["time"])["time"].iloc[0]
        df = fetch(base, interval, first)
        tmp = dest.with_suffix(".tmp")
        df.to_csv(tmp, index=False)
        tmp.replace(dest)
        print(f"[{i}/{len(src)}] {base}: {len(df)} bars"
              + (f" {df['time'].iloc[0]} -> {df['time'].iloc[-1]}" if len(df) else " (none)"), flush=True)

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for f in [pool.submit(one, i, p) for i, p in enumerate(src, 1)]:
            f.result()


if __name__ == "__main__":
    if len(sys.argv) > 2:
        WORKERS = int(sys.argv[2])
    main(sys.argv[1] if len(sys.argv) > 1 else "1h")

"""Historical daily candles from Binance's public market-data API (no account or key needed).

Candles are cached in data/ as pickle files (fast to load) and updated incrementally. A CSV
of the same name is read when there is no pickle yet (the old format), and is kept in step while
it exists, because some research scripts read the CSVs directly. Only fully closed candles are
ever stored, so nothing downstream can see a half-formed day.

`since` (the live trader) returns only the days from that date on. What is saved is always the
whole history: trimming happens after the cache is written, never before.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

from .config import DATA_DIR

BASE_URLS = ["https://data-api.binance.vision", "https://api.binance.com"]
FIELDS = ["open", "high", "low", "close", "volume", "quote_volume"]
DAY_MS = 86_400_000


class DataError(RuntimeError):
    pass


def _get(path: str, params: dict, retries: int = 3):
    query = urllib.parse.urlencode(params)
    last: Exception | None = None
    for attempt in range(retries):
        for base in BASE_URLS:
            try:
                req = urllib.request.Request(f"{base}{path}?{query}", headers={"User-Agent": "cryptobot/1.0"})
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return json.loads(resp.read())
            except urllib.error.HTTPError as e:
                if e.code == 400:  # unknown symbol / bad request: retrying will not help
                    raise DataError(f"{path} {params}: HTTP 400 {e.read()[:200]!r}") from e
                last = e
            except Exception as e:  # network trouble: try next host, then back off
                last = e
        time.sleep(2 * (attempt + 1))
    raise DataError(f"could not reach market data API: {last!r}")


def _fetch_klines(symbol: str, start_ms: int) -> pd.DataFrame:
    rows: list = []
    now_ms = int(time.time() * 1000)
    while True:
        batch = _get("/api/v3/klines", {"symbol": symbol, "interval": "1d", "startTime": start_ms, "limit": 1000})
        if not batch:
            break
        rows.extend(batch)
        start_ms = batch[-1][0] + DAY_MS
        if len(batch) < 1000:
            break
    rows = [r for r in rows if r[6] < now_ms]  # r[6] = close time; drop the still-forming candle
    df = pd.DataFrame(
        {
            "date": pd.to_datetime([r[0] for r in rows], unit="ms"),
            "open": [float(r[1]) for r in rows],
            "high": [float(r[2]) for r in rows],
            "low": [float(r[3]) for r in rows],
            "close": [float(r[4]) for r in rows],
            "volume": [float(r[5]) for r in rows],
            "quote_volume": [float(r[7]) for r in rows],
        }
    )
    return df.set_index("date")


def _cache_path(symbol: str) -> Path:
    return DATA_DIR / f"{symbol}_1d.pkl"


def _read_cache(path: Path, index: str) -> pd.DataFrame | None:
    """The cached frame at `path` (.pkl), else the CSV of the same name, else None.

    A pickle that cannot be read (written by a different pandas version, damaged) falls back to
    its CSV if there is one, and otherwise stops the run: coins that no longer trade are never
    downloaded again, so treating it as "no cache" would quietly drop them from history."""
    csv = path.with_suffix(".csv")
    if path.exists():
        try:
            return pd.read_pickle(path)
        except Exception as e:
            if not csv.exists():
                raise DataError(f"{path}: cannot read the cached candles ({type(e).__name__}: {e}). Restore it "
                                f"from a copy; deleting it downloads the history again, except for coins that "
                                f"no longer trade.") from e
            print(f"  warning: {path.name}: unreadable ({type(e).__name__}); using {csv.name}")
    if csv.exists():
        return pd.read_csv(csv, parse_dates=[index]).set_index(index)
    return None


def _write_cache(df: pd.DataFrame, path: Path) -> None:
    """Writes then renames, so an interrupted run never leaves half a file. A CSV of the same
    name is rewritten too while it exists, so it never goes stale."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".pkl.tmp")
    df.to_pickle(tmp)
    tmp.replace(path)
    csv = path.with_suffix(".csv")
    if csv.exists():
        tmp = csv.with_suffix(".csv.tmp")
        df.to_csv(tmp)
        tmp.replace(csv)


def _deduped(df: pd.DataFrame) -> pd.DataFrame:
    """`df` without repeated times (the last one kept), sorted by time.

    Returned as it is when the index is already strictly increasing, which is the usual case. The
    check is done with numpy because pandas' own (`duplicated`, `is_unique`) builds a lookup table
    that stays alive with the index: about 58 MB over the 184 coins' 4-hour bars (8 Dec 2026)."""
    if (np.diff(df.index.asi8) > 0).all():
        return df
    return df[~df.index.duplicated(keep="last")].sort_index()


def convert_cache(cfg: dict, verbose: bool = False) -> int:
    """Writes a pickle for every cached CSV (daily candles, and the bars the tranches use) that
    has none yet. The CSVs stay. Returns how many were converted."""
    bar_hours = int(cfg.get("tranches", {}).get("bar_hours", 4))
    index = {p: "date" for p in sorted(DATA_DIR.glob("*_1d.csv"))}
    index.update({p: "time" for p in sorted((DATA_DIR / f"intraday_{bar_hours}h").glob(f"*_{bar_hours}h.csv"))})
    n = 0
    for csv, col in index.items():
        pkl = csv.with_suffix(".pkl")
        if pkl.exists():
            continue
        df = pd.read_csv(csv, parse_dates=[col]).set_index(col)
        tmp = pkl.with_suffix(".pkl.tmp")
        df.to_pickle(tmp)
        tmp.replace(pkl)
        n += 1
    if verbose and n:
        print(f"  converted {n} cached CSV file(s) to pickle (the CSVs are kept and updated alongside)")
    return n


def _trim(panel: dict[str, pd.DataFrame], since) -> dict[str, pd.DataFrame]:
    """Rows from `since` on; every column is kept, so coins line up with the full panel."""
    if since is None:
        return panel
    since = pd.Timestamp(since)
    return {k: v.loc[v.index >= since] for k, v in panel.items()}


def load_symbol(symbol: str, start_date: str, update: bool = True, now_ms: int | None = None) -> pd.DataFrame | None:
    """Cached daily candles, updated with every candle that has closed by `now_ms` (default: now).

    load_panel passes one `now_ms` for all symbols, so a cycle that runs across 00:00 UTC cannot
    give one coin a candle that another coin, fetched a moment earlier, does not have yet.
    """
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    path = _cache_path(symbol)
    cached = _read_cache(path, "date")
    if not update:
        return cached
    if cached is not None and len(cached):
        start_ms = int(cached.index[-1].timestamp() * 1000) + DAY_MS
    else:
        start_ms = int(pd.Timestamp(start_date).timestamp() * 1000)
    if start_ms + DAY_MS > now_ms:
        return cached  # the next candle has not closed yet
    try:
        fresh = _fetch_klines(symbol, start_ms)
    except DataError as e:
        if cached is not None:
            print(f"  warning: {symbol}: update failed ({e}); using cached data")
            return cached
        print(f"  warning: {symbol}: no data ({e}); skipping")
        return None
    fresh = fresh[fresh.index + pd.Timedelta(days=1) <= pd.Timestamp(now_ms, unit="ms")]  # closed by the cutoff
    df = _deduped(fresh if cached is None else pd.concat([cached, fresh]))
    _write_cache(df, path)
    return df


def load_panel(cfg: dict, update: bool = True, verbose: bool = False, since=None) -> dict[str, pd.DataFrame]:
    """Returns {field: DataFrame(dates x coins)} for every coin with data.

    In the dynamic universe the panel also has "member": True where a coin is in
    the universe on that day (decided from data up to that day only). With `since`,
    only the rows from that date on (columns as without it).
    """
    now_ms = int(time.time() * 1000)  # one cutoff for every symbol (see load_symbol)
    if cfg.get("universe_mode", "fixed") == "dynamic":
        return _trim(_load_dynamic(cfg, update, verbose, now_ms), since)
    frames: dict[str, pd.DataFrame] = {}
    for coin in cfg["universe"]:
        df = load_symbol(f"{coin}{cfg['data_quote']}", cfg["start_date"], update=update, now_ms=now_ms)
        if df is None or df.empty:
            continue
        frames[coin] = df
        if verbose:
            print(f"  {coin:<6} {len(df):>5} days  {df.index[0].date()} -> {df.index[-1].date()}")
    if cfg["regime_coin"] not in frames:
        raise DataError(f"no data for regime coin {cfg['regime_coin']}; run `fetch` with a network connection")
    index = pd.DatetimeIndex(sorted(set().union(*[f.index for f in frames.values()])))
    return _trim({f: pd.DataFrame({c: d[f] for c, d in frames.items()}).reindex(index) for f in FIELDS}, since)


def _load_dynamic(cfg: dict, update: bool, verbose: bool, now_ms: int | None = None) -> dict[str, pd.DataFrame]:
    from .universe import load_candidates, membership, split_at_gaps

    cand = load_candidates()
    if not cand:
        raise DataError("universe_mode is 'dynamic' but data/universe.json is missing; run `python -m cryptobot universe` first")
    wanted = set(cand["candidates"]) | {cfg["regime_coin"]}
    ended = set(cand.get("ended", {}))
    quote = cfg["data_quote"]
    frames: dict[str, pd.DataFrame] = {}
    for base in sorted({c.split("~")[0] for c in wanted}):
        # coins that stopped trading are never updated again (saves a request per cycle)
        df = load_symbol(f"{base}{quote}", cfg["start_date"], update=update and base not in ended, now_ms=now_ms)
        if df is None or df.empty:
            continue
        frames.update({name: part for name, part in split_at_gaps(df, base).items() if name in wanted})
    if verbose:
        print(f"  {len(frames)} candidate coins, {len(ended)} of them no longer trading")
    if cfg["regime_coin"] not in frames:
        raise DataError(f"no data for regime coin {cfg['regime_coin']}")
    index = pd.DatetimeIndex(sorted(set().union(*[f.index for f in frames.values()])))
    panel = {f: pd.DataFrame({c: d[f] for c, d in frames.items()}).reindex(index) for f in FIELDS}
    del frames  # the per-coin copies are in the panel now; free them before the ranking's own peak
    panel["member"] = membership(panel["quote_volume"], int(cfg["universe_size"]), int(cfg["universe_volume_days"]))
    return panel


# --- intraday bars (for tranches: daily candles that close at other hours) ----------

BAR_COLS = ["time", "open", "high", "low", "close", "volume", "quote_volume"]


def bar_path(base: str, quote: str, bar_hours: int = 4) -> Path:
    return DATA_DIR / f"intraday_{bar_hours}h" / f"{base}{quote}_{bar_hours}h.pkl"


def _fetch_bars(symbol: str, start_ms: int, now_ms: int, bar_hours: int) -> pd.DataFrame:
    step = bar_hours * 3_600_000
    rows: list = []
    while start_ms + step <= now_ms:
        batch = _get("/api/v3/klines", {"symbol": symbol, "interval": f"{bar_hours}h", "startTime": start_ms,
                                        "endTime": now_ms - 1, "limit": 1000})
        if not batch:
            break
        rows.extend(batch)
        start_ms = int(batch[-1][0]) + step
        if len(batch) < 1000:
            break
    rows = [r for r in rows if int(r[0]) + step <= now_ms]  # closed by the cutoff only
    df = pd.DataFrame([[r[0], r[1], r[2], r[3], r[4], r[5], r[7]] for r in rows], columns=BAR_COLS)
    df["time"] = pd.to_datetime(df["time"], unit="ms")
    for c in BAR_COLS[1:]:
        df[c] = df[c].astype(float)
    return df.set_index("time")


def load_bars(base: str, quote: str, start, update: bool = True, now_ms: int | None = None,
              bar_hours: int = 4) -> pd.DataFrame | None:
    """Cached intraday bars of one coin (index = bar open time, UTC), updated with every bar
    that has closed by `now_ms`. Same conventions as load_symbol: one cutoff for all coins,
    atomic writes, cached data kept if an update fails."""
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    path = bar_path(base, quote, bar_hours)
    cached = _read_cache(path, "time")
    if cached is not None:
        cached = _deduped(cached)
    if not update:
        return cached
    step = bar_hours * 3_600_000
    if cached is not None and len(cached):
        start_ms = int(cached.index[-1].timestamp() * 1000) + step
    else:
        start_ms = int(pd.Timestamp(start).timestamp() * 1000)
    if start_ms + step > now_ms:
        return cached
    try:
        fresh = _fetch_bars(f"{base}{quote}", start_ms, now_ms, bar_hours)
    except DataError as e:
        if cached is not None:
            print(f"  warning: {base}{quote} {bar_hours}h: update failed ({e}); using cached bars")
            return cached
        print(f"  warning: {base}{quote} {bar_hours}h: no bars ({e}); skipping")
        return None
    df = _deduped(fresh if cached is None else pd.concat([cached, fresh]))
    _write_cache(df, path)
    return df


def load_method_panels(cfg: dict, update: bool = True, verbose: bool = False, workers: int = 1,
                       common_end: bool = True, since=None):
    """The data the configured method trades on.

    With `tranches.count` = 1 (the single daily decision at 00:00 UTC) this is load_panel's
    panel. With K > 1 it is {hour: panel}, one panel per tranche, each on daily candles that
    close at that hour UTC, built from 4-hour bars (cryptobot/tranches.py); hour 0 is the
    exchange's daily panel itself. Daily candles and bars share one cutoff time.

    `common_end` (backtests, calibration, the audit) ends every tranche on the last day label
    that has closed for all of them, so all copies cover the same days. The live trader passes
    False: each tranche then acts on its own newest closed day.

    `since` (the live trader, to save memory) keeps only the days from that date on, in every
    panel. The daily panel and the dynamic universe's membership are built on the whole history
    first and then cut; each coin's bars are cut as soon as they are loaded (and saved)."""
    from .tranches import tranche_hours, shifted_panel  # tranches imports backtest; keep data light

    hours = tranche_hours(cfg)
    now_ms = int(time.time() * 1000)
    if cfg.get("universe_mode", "fixed") == "dynamic":
        daily = _load_dynamic(cfg, update, verbose, now_ms)
    else:
        daily = load_panel(cfg, update, verbose)
    if hours == [0]:
        return _trim(daily, since)
    # where each coin's bars start: its first day in the whole history, not in the cut panel
    firsts = {c: daily["close"][c].first_valid_index() for c in daily["close"].columns}
    daily = _trim(daily, since)
    cut = None if since is None else pd.Timestamp(since)
    bar_hours = int(cfg.get("tranches", {}).get("bar_hours", 4))
    quote = cfg["data_quote"]
    from .universe import load_candidates
    ended = set((load_candidates() or {}).get("ended", {})) if cfg.get("universe_mode") == "dynamic" else set()
    bases = sorted({c.split("~")[0] for c in daily["close"].columns})

    def one(base: str):
        first = min((f for c, f in firsts.items() if c.split("~")[0] == base and f is not None), default=None)
        b = load_bars(base, quote, first, update=update and base not in ended, now_ms=now_ms, bar_hours=bar_hours)
        return base, (b if b is None or cut is None else b.loc[b.index >= cut])

    if workers > 1:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=workers) as pool:
            got = list(pool.map(one, bases))
    else:
        got = [one(b) for b in bases]
    bars = {b: df for b, df in got if df is not None and len(df)}
    missing = [b for b in bases if b not in bars]
    if missing and verbose:
        print(f"  no {bar_hours}h bars for {len(missing)} coin(s): {', '.join(missing[:10])}{' ...' if len(missing) > 10 else ''}")
    if cfg["regime_coin"] not in bars:
        raise DataError(f"no {bar_hours}h bars for regime coin {cfg['regime_coin']}; run `fetch` with a network connection")
    out = {0: daily}
    for h in hours:
        if h:
            out[h] = shifted_panel(daily, bars, h, cfg, bar_hours=bar_hours, ended=ended)
    if common_end:
        regime = cfg["regime_coin"]
        end = min(p["close"][regime].last_valid_index() for p in out.values())
        out = {h: {k: v.loc[:end] for k, v in p.items()} for h, p in out.items()}
    return out


def latest_prices(coins: list[str], quote: str) -> dict[str, float]:
    """Current market prices (public ticker)."""
    symbols = json.dumps([f"{c}{quote}" for c in coins], separators=(",", ":"))
    rows = _get("/api/v3/ticker/price", {"symbols": symbols})
    return {r["symbol"][: -len(quote)]: float(r["price"]) for r in rows}


def data_quality(panel: dict[str, pd.DataFrame]) -> list[dict]:
    """Basic integrity checks on the cached history."""
    problems = []
    close = panel["close"]
    for coin in close.columns:
        s = close[coin].dropna()
        if s.empty:
            continue
        expected = pd.date_range(s.index[0], s.index[-1], freq="D")
        missing = len(expected) - len(s)
        if missing:
            problems.append({"coin": coin, "problem": f"{missing} missing day(s) inside its history"})
        jumps = s.pct_change().abs()
        big = jumps[jumps > 0.6]
        if len(big):
            problems.append({"coin": coin, "problem": f"{len(big)} daily move(s) over 60% (first {big.index[0].date()})"})
        zero_vol = int((panel["quote_volume"][coin].reindex(s.index) <= 0).sum())
        if zero_vol:
            problems.append({"coin": coin, "problem": f"{zero_vol} day(s) with zero volume (exchange outage or halt)"})
    return problems

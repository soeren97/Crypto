"""Point-in-time coin universe, to measure and remove survivorship bias.

A fixed list of coins that are large *today* flatters any backtest: coins that
were large in the past and then collapsed or were delisted (LUNA, FTT, ...) are
never in it. The dynamic universe fixes that in two steps:

1. `build_candidates()` (command: `python -m cryptobot universe`) lists every
   spot pair that ever traded against the quote currency on Binance - including
   delisted ones, which Binance's public archive keeps - downloads their daily
   candles, drops stablecoins, fiat, wrapped and leveraged tokens, and keeps every
   coin that was ever among the `candidate_rank` most-traded. Result: data/universe.json.
2. `membership()` decides, day by day and using only data up to that day, which
   candidates are in the universe: the `universe_size` coins with the highest
   median daily trading volume over the previous `universe_volume_days` days.

A coin whose history has a long gap (delisted, later relisted under the same
ticker, as LUNA was) is split: the part before the gap becomes its own coin
named e.g. "LUNA~2022", so an old collapse is never glued onto a new token.
"""
from __future__ import annotations

import json
import math
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from .config import DATA_DIR, write_json_atomic

UNIVERSE_PATH = DATA_DIR / "universe.json"
ARCHIVE_LISTING = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
LEVERAGED_SUFFIXES = ("UP", "DOWN", "BULL", "BEAR")
# Binance's 3x BTC tokens were listed under the bare names, with no coin before the suffix.
LEVERAGED_NAMES = {"BULL", "BEAR"}
# Tokens that track another asset rather than being one: wrapped or staked coins, gold,
# and Binance's tokenized shares and ETFs (ticker + "B").
PEGGED = {"WBTC", "WBETH", "BETH", "WETH", "BTCB", "STETH", "BNSOL", "PAXG", "XAUT", "BTCST",
          "AAPLB", "SPYB", "QQQB", "JPMB", "BRKBB", "CRCLB", "MSTRB", "SNDKB", "SOXLB", "SPCXB", "MUB"}
# A history gap this long means the ticker was delisted and later reused for a new token:
# LUNA was relisted 18 days after the 2022 collapse as a different coin.
GAP_SPLIT_DAYS = 7
# Typical yearly volatility (median over 90-day windows) below this = stablecoin or fiat. The
# median, not the whole-history figure, so a stablecoin that later broke its peg (UST) is caught.
MIN_REAL_VOL = 0.30
# Tokenized shares and ETFs (ticker + "B", e.g. NVDAB, from mid-2026) barely move on weekends, when their
# stock market is closed: their median weekend move is at most 0.56 of the Tuesday-Thursday one, against
# 0.65 or more for every crypto coin whose ticker ends in B (ARB, BNB, TRB, SHIB, ...). Measured 6 Dec 2026.
SHARE_WEEKEND_RATIO = 0.60
MIN_WEEKEND_DAYS = 8
# A price jump this large across missing days is a token swap or redenomination (COCOS x1295, QUICK /1000,
# BNX /110), not a market move: the history is split there, as at a long gap.
SWAP_JUMP = 20.0


def list_archive_symbols(quote: str) -> list[str]:
    """Every spot symbol ever archived by Binance (listed or delisted) that ends in `quote`."""
    prefix = "data/spot/monthly/klines/"
    marker, symbols = "", []
    while True:
        query = urllib.parse.urlencode({"prefix": prefix, "delimiter": "/", "marker": marker})
        req = urllib.request.Request(f"{ARCHIVE_LISTING}?{query}", headers={"User-Agent": "cryptobot/1.0"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = resp.read().decode("utf-8")
        found = re.findall(r"<Prefix>" + re.escape(prefix) + r"([A-Z0-9]+)/</Prefix>", body)
        symbols.extend(found)
        nxt = re.search(r"<NextMarker>([^<]+)</NextMarker>", body)
        if "<IsTruncated>true</IsTruncated>" not in body or not nxt:
            break
        marker = nxt.group(1)
    return sorted({s for s in symbols if s.endswith(quote) and len(s) > len(quote)})


def weekend_ratio(close: pd.Series) -> float:
    """Median absolute daily move on Saturdays and Sundays over that on Tuesdays to Thursdays."""
    moves = np.log(close).diff().abs().dropna()
    days = moves.index.dayofweek
    weekend, midweek = moves[days >= 5], moves[(days >= 1) & (days <= 3)]
    if len(weekend) < MIN_WEEKEND_DAYS or len(midweek) < MIN_WEEKEND_DAYS or not midweek.median() > 0:
        return float("nan")
    return float(weekend.median() / midweek.median())


def exclusion_reason(base: str, all_bases: set[str], df: pd.DataFrame | None) -> str:
    if base in LEVERAGED_NAMES:
        return "leveraged token"
    for suffix in LEVERAGED_SUFFIXES:
        if base.endswith(suffix) and base[: -len(suffix)] in all_bases:
            return "leveraged token"
    if base in PEGGED:
        return "tracks another asset"
    if df is None or len(df) < 30:
        return "too little history"
    vol = float((df["close"].pct_change().rolling(90, min_periods=30).std() * math.sqrt(365)).median())
    if not np.isfinite(vol) or vol < MIN_REAL_VOL:
        return "stablecoin or fiat"
    if base.endswith("B") and weekend_ratio(df["close"]) < SHARE_WEEKEND_RATIO:
        return "tokenized share or ETF"
    return ""


def split_at_gaps(df: pd.DataFrame, coin: str) -> dict[str, pd.DataFrame]:
    """Splits a history into separate coins at a long gap (delisted, ticker later reused) or at a token
    swap (missing days with a price jump of SWAP_JUMP or more); earlier parts get a ~year suffix."""
    idx = df.index
    if len(idx) < 2:
        return {coin: df}
    days = np.diff(idx.values).astype("timedelta64[D]").astype(int)
    jump = np.abs(np.diff(np.log(df["close"].to_numpy(dtype=float)))) if "close" in df else np.zeros(len(days))
    swap = (days > 1) & (np.nan_to_num(jump) > math.log(SWAP_JUMP))
    gaps = np.nonzero((days > GAP_SPLIT_DAYS) | swap)[0]
    if not len(gaps):
        return {coin: df}
    out, start = {}, 0
    for g in gaps:
        part = df.iloc[start: g + 1]
        name = f"{coin}~{part.index[-1].year}"
        while name in out:  # two splits in one year
            name += "b"
        out[name] = part
        start = g + 1
    out[coin] = df.iloc[start:]
    return out


def membership(quote_volume: pd.DataFrame, size: int, days: int) -> pd.DataFrame:
    """True where a coin is among the `size` most-traded on that day (trailing median, no look-ahead)."""
    med = quote_volume.rolling(days, min_periods=days).median()
    rank = med.rank(axis=1, ascending=False, method="first")
    return (rank <= size) & med.notna()


def build_candidates(cfg: dict, verbose: bool = True) -> dict:
    from .data import load_symbol  # local import: data imports config only

    quote = cfg["data_quote"]
    symbols = list_archive_symbols(quote)
    bases = {s[: -len(quote)] for s in symbols}
    if verbose:
        print(f"Binance has archived {len(symbols)} {quote} pairs (listed and delisted). Downloading daily candles...")
    def fetch(sym: str):
        try:
            return load_symbol(sym, cfg["start_date"], update=True)
        except Exception as e:  # one bad symbol must not stop the scan
            if verbose:
                print(f"  warning: {sym}: {e}")
            return None

    wanted = [s for s in symbols if not exclusion_reason(s[: -len(quote)], bases, pd.DataFrame({"close": [1.0] * 30})).startswith(("leveraged", "tracks"))]
    loaded: dict[str, pd.DataFrame | None] = {}
    with ThreadPoolExecutor(max_workers=6) as pool:  # well inside Binance's public rate limit
        for n, (sym, df) in enumerate(zip(wanted, pool.map(fetch, wanted)), 1):
            loaded[sym] = df
            if verbose and n % 100 == 0:
                print(f"  {n}/{len(wanted)} pairs downloaded")
    frames, excluded = {}, {}
    for sym in symbols:
        base = sym[: -len(quote)]
        df = loaded.get(sym)
        reason = exclusion_reason(base, bases, df)
        if reason:
            excluded[base] = reason
        else:
            frames.update(split_at_gaps(df, base))
    qv = pd.DataFrame({c: d["quote_volume"] for c, d in frames.items()})
    qv = qv.reindex(pd.date_range(qv.index.min(), qv.index.max(), freq="D"))
    days = int(cfg["universe_volume_days"])
    ever_top = membership(qv, int(cfg["candidate_rank"]), days).any()
    candidates = sorted(ever_top[ever_top].index)
    for c in cfg["universe"]:  # the fixed list is always available for comparison
        if c in frames and c not in candidates:
            candidates.append(c)
    out = {
        "built": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "quote": quote,
        "rule": f"ever among the {cfg['candidate_rank']} most-traded {quote} pairs by {days}-day median volume",
        "pairs_scanned": len(symbols),
        "candidates": sorted(candidates),
        "ended": {c: str(frames[c].index[-1].date()) for c in candidates
                  if (qv.index[-1] - frames[c].index[-1]).days > 7},
        "excluded": dict(sorted(excluded.items())),
    }
    write_json_atomic(UNIVERSE_PATH, out)
    if verbose:
        print(f"{len(candidates)} candidates ({len(out['ended'])} no longer trading). Saved to {UNIVERSE_PATH}")
    return out


def load_candidates() -> dict | None:
    if UNIVERSE_PATH.exists():
        return json.loads(UNIVERSE_PATH.read_text(encoding="utf-8"))
    return None

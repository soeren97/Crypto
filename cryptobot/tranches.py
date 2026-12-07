"""Spreading the trading time across tranches.

The strategy decides once a day on a daily candle. Which hour that candle closes at is
arbitrary, and results depend on it ("timing luck": at six different hours the same method
earned 15-21% a year walk-forward, research/experiments/tranches.md). The tranche form runs K
copies of the same strategy, each with 1/K of the capital, each on daily candles that close at
a different hour (K = 3: 00, 08 and 16 UTC), and adds them up.

Pieces (all pure; downloading is in data.py):

* tranche_hours(): the decision hours from `cfg["tranches"]`.
* resample_daily() / shifted_panel(): daily candles closing at hour h, built from 4-hour bars.
  Day D covers [D + h, D + 1 day + h) and is labelled D, so every offset shares one date
  index (the same warm-up and walk-forward folds) and h = 0 is the exchange's own daily candle.
* run_method(): the backtest of the configured method - run_backtest for one copy, otherwise
  one run_backtest per copy at capital / K, marked to market together at 00:00 UTC.

A "panel" handed to run_method is either a normal panel ({field: DataFrame}) or, for K > 1,
{hour: panel} (data.load_method_panels builds it); as_books() turns either into the latter.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .backtest import BacktestResult, run_backtest
from .data import FIELDS
from .universe import membership

DAY = pd.Timedelta(days=1)


def tranche_hours(cfg: dict) -> list[int]:
    """Decision hours (UTC) of the K copies: evenly spaced, starting at 00:00."""
    t = cfg.get("tranches", {}) or {}
    bar = int(t.get("bar_hours", 4))
    if t.get("hours"):
        hours = sorted(int(h) for h in t["hours"])
    else:
        k = int(t.get("count", 1))
        if k < 1 or 24 % k or (24 // k) % bar:
            raise ValueError(f"tranches.count={k} must split the day into multiples of {bar} hours")
        hours = [i * 24 // k for i in range(k)]
    if hours[0] != 0 or any(h % bar or not 0 <= h < 24 for h in hours):
        raise ValueError(f"tranche hours {hours} must include 0 and be multiples of {bar} below 24")
    return hours


def is_books(panel: dict) -> bool:
    """True for {hour: panel} (tranches), False for a normal {field: DataFrame} panel."""
    return bool(panel) and all(isinstance(k, (int, np.integer)) for k in panel)


def as_books(panel: dict) -> dict[int, dict]:
    return dict(panel) if is_books(panel) else {0: panel}


def base_panel(panel: dict) -> dict:
    """The 00:00 UTC panel (the exchange's daily candles), for diagnostics and benchmarks."""
    return panel[0] if is_books(panel) else panel


def map_books(panel: dict, fn) -> dict:
    """Applies fn to every panel (one, or each tranche's), keeping the shape."""
    return {h: fn(p) for h, p in panel.items()} if is_books(panel) else fn(panel)


# --- daily candles at other hours ------------------------------------------------------

def resample_daily(bars: pd.DataFrame, hour: int, bar_hours: int = 4, as_of=None) -> pd.DataFrame:
    """Daily candles that close at `hour` UTC, from bars indexed by their open time.

    Day D (the label) covers [D + hour, D + 1 day + hour): open = first bar's open, high/low =
    max/min, close = last bar's close, volumes summed. Days whose close time is after `as_of`
    are dropped, so a half-formed day is never returned. A day with missing bars inside it
    (exchange outage, first day of a listing) uses the bars it has, as the exchange's own daily
    candle does.
    """
    if hour % bar_hours:
        raise ValueError(f"hour {hour} is not a multiple of the {bar_hours}h bar length")
    if bars is None or bars.empty:
        return pd.DataFrame(columns=FIELDS, dtype=float)
    bars = bars.sort_index()
    step = pd.Timedelta(hours=bar_hours)
    if not (bars.index == bars.index.floor(step)).all():
        raise ValueError("bars must open on the bar grid")
    shift = pd.Timedelta(hours=hour)
    label = (bars.index - shift).floor("D")
    g = bars.groupby(label)
    out = pd.DataFrame({
        "open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(), "close": g["close"].last(),
        "volume": g["volume"].sum(), "quote_volume": g["quote_volume"].sum(),
    })
    out.index.name = "date"
    as_of = bars.index[-1] + step if as_of is None else pd.Timestamp(as_of)
    return out[out.index + DAY + shift <= as_of]


def shifted_panel(daily: dict[str, pd.DataFrame], bars: dict[str, pd.DataFrame], hour: int, cfg: dict,
                  end=None, bar_hours: int = 4, ended=()) -> dict[str, pd.DataFrame]:
    """The panel on days that close at `hour` UTC.

    `daily` is the normal panel (load_panel), `bars` maps a base symbol to its intraday bars.
    Only coins with bars are included. A reused ticker (columns like "LUNA~2022" and "LUNA")
    shares one bar file and is sliced to the dates of each part. Membership of the dynamic
    universe is re-ranked on the shifted volumes; candidates without bars keep their 00:00
    volumes in that ranking.

    A day is complete when the newest bar of all has closed past it (`as_of`). A coin that
    still trades but whose own bars stop earlier (a late update) does not get those days: its
    last day would otherwise be built from part of the bars. A coin in `ended` (no longer
    trading) keeps its final, partial day, like the exchange's daily candle for that day.
    """
    index = daily["close"].index
    if end is not None:
        index = index[index <= pd.Timestamp(end)]
    step = pd.Timedelta(hours=bar_hours)
    newest = max(b.index[-1] for b in bars.values() if b is not None and len(b)) + step
    as_of = min(index[-1] + DAY + pd.Timedelta(hours=hour), newest)
    ended = set(ended)
    cols, frames = [], {}
    for coin in daily["close"].columns:
        base = coin.split("~")[0]
        b = bars.get(base)
        if b is None or not len(b):
            continue
        s = daily["close"][coin].loc[: index[-1]]
        first, last = s.first_valid_index(), s.last_valid_index()
        if first is None:
            continue
        own = as_of if base in ended else min(as_of, b.index[-1] + step)
        d = resample_daily(b, hour, bar_hours, as_of=own)
        frames[coin] = d.loc[first:last]
        cols.append(coin)
    panel = {f: pd.DataFrame({c: frames[c][f] for c in cols}, index=index, columns=cols).astype(float) for f in FIELDS}
    if "member" in daily:
        qv = daily["quote_volume"].reindex(index).copy()
        qv[cols] = panel["quote_volume"][cols]
        mem = membership(qv, int(cfg["universe_size"]), int(cfg["universe_volume_days"]))
        panel["member"] = mem[cols]
    return panel


# --- running the copies together ---------------------------------------------------------

def mark_at_common_time(equity: pd.Series, weights: pd.DataFrame, own_close: pd.DataFrame,
                        mark_px: pd.DataFrame) -> pd.Series:
    """Value of a copy at 00:00 UTC instead of at its own close.

    In run_backtest, equity[D] and weights[D] are the copy's holdings during its day D, valued
    at the day's close (D + 1 day + h). Those holdings are fixed from the fill at the start of
    that day (D + h) to its close, and 00:00 UTC of D + 1 lies inside that span. So their value
    then is equity x (cash share + sum of weight x price at 00:00 / price at the close), with no
    information from after 00:00 left in it. `mark_px` = the 00:00 panel's closes (label D =
    00:00 of D + 1); a coin without a price keeps its last one, as in the backtest."""
    w = weights.reindex(equity.index).fillna(0.0)
    c = own_close.ffill().reindex(equity.index)[w.columns]
    p = mark_px.reindex(columns=w.columns).ffill().reindex(equity.index)
    ratio = (p / c).where(w > 0, 1.0).fillna(1.0)
    return equity * (1.0 - w.sum(axis=1) + (w * ratio).sum(axis=1))


@dataclass
class TrancheResult:
    """run_backtest's result for K copies, marked together at 00:00 UTC."""
    equity: pd.Series
    copies: dict                      # hour -> BacktestResult (each at capital / K, own clock)
    marked: dict                      # hour -> copy equity marked at 00:00 UTC
    fees: float
    traded_value: float
    n_orders: int
    breaker_trips: int
    halt_dates: list
    weights: pd.DataFrame | None = None
    trades: pd.DataFrame | None = None
    extra: dict = field(default_factory=dict)

    @property
    def returns(self) -> pd.Series:
        return self.equity.pct_change().fillna(0.0)


def run_tranches(panels: dict[int, dict], params: dict, cfg: dict, signals: dict | None = None,
                 record: bool = True, **kw) -> TrancheResult:
    """K copies (one per panel, keyed by hour) at capital / K each, summed at 00:00 UTC.

    `signals` optionally maps hour -> precomputed signals. Extra keyword arguments
    (cost_mult, exec_delay, enforce_halt, ...) go to run_backtest for every copy."""
    hours = sorted(panels)
    if hours[0] != 0:
        raise ValueError("the tranche panels must include hour 0 (the 00:00 UTC mark)")
    sub = dict(cfg, initial_capital=float(cfg["initial_capital"]) / len(hours))
    mark_px = panels[0]["close"]
    copies, marked = {}, {}
    for h in hours:
        res = run_backtest(panels[h], params, sub, signals=(signals or {}).get(h), record=True, **kw)
        copies[h] = res
        marked[h] = mark_at_common_time(res.equity, res.weights, panels[h]["close"], mark_px)
    total = sum(marked[h] for h in hours)
    total.name = "equity"
    weights = trades = None
    if record:
        # value held in each coin at 00:00 across the copies, as a share of the total
        held = None
        for h in hours:
            r = copies[h]
            w = r.weights.reindex(r.equity.index).fillna(0.0)
            c = panels[h]["close"].ffill().reindex(r.equity.index)[w.columns]
            p = mark_px.reindex(columns=w.columns).ffill().reindex(r.equity.index)
            ratio = (p / c).where(w > 0, 1.0).fillna(1.0)
            v = (w * ratio).mul(r.equity, axis=0)
            held = v if held is None else held.add(v, fill_value=0.0)
        weights = held.div(total, axis=0).fillna(0.0)
        trades = pd.concat([copies[h].trades.assign(tranche=h) for h in hours], ignore_index=True)
    return TrancheResult(equity=total, copies=copies, marked=marked,
                         fees=sum(c.fees for c in copies.values()),
                         traded_value=sum(c.traded_value for c in copies.values()),
                         n_orders=sum(c.n_orders for c in copies.values()),
                         breaker_trips=sum(c.breaker_trips for c in copies.values()),
                         halt_dates=sorted({d for c in copies.values() for d in c.halt_dates}),
                         weights=weights, trades=trades)


def run_method(panel: dict, params: dict, cfg: dict, *, signals=None, **kw) -> BacktestResult | TrancheResult:
    """The backtest of the configured method: one copy on a normal panel, or the tranche
    portfolio on {hour: panel}. `signals` is one signals dict, or {hour: signals}."""
    if not is_books(panel):
        return run_backtest(panel, params, cfg, signals=signals, **kw)
    if len(panel) == 1:
        h = next(iter(panel))
        return run_backtest(panel[h], params, cfg, signals=(signals or {}).get(h) if signals else None, **kw)
    return run_tranches(panel, params, cfg, signals=signals, **kw)

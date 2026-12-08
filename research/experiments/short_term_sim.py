"""Stage 1 of the short-term experiment: event study on 4-hour (default) or 1-hour / 15-minute candles.

Declared in short-term.md (committed before this ran). Research only: reads market data from the main
checkout, writes short-term.json next to this file, touches nothing else.

    python research/experiments/short_term_sim.py            # from the worktree root (4-hour bars)
    python research/experiments/short_term_sim.py 1h         # part 2: 1-hour bars -> short-term-1h.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]                          # worktree (or main checkout) root
sys.path.insert(0, str(HERE))
import harness  # noqa: E402  (main checkout data, this checkout's cryptobot)

if not harness.MAIN_DATA.exists():               # running from a git worktree: data lives in the main checkout
    import subprocess
    common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=HERE,
                            capture_output=True, text=True, check=True).stdout.strip()
    harness.MAIN_DATA = Path(common).parent / "data"
MAIN_DATA = harness.MAIN_DATA
BAR = "4h"
FREQ = "4h"                                     # pandas frequency of BAR ("15m" would mean 15 month-ends)
BAR_DIR = MAIN_DATA / "intraday_4h"
OUT = "short-term.json"
FUND = MAIN_DATA / "funding"

CUTOFF = pd.Timestamp("2026-12-02 00:00")       # holdout starts here: no bar opening at/after it is used
DISCOVERY = (pd.Timestamp("2018-01-01"), pd.Timestamp("2023-01-01"))
TEST = (pd.Timestamp("2023-01-01"), CUTOFF)
COST = 0.003                                    # round trip: (0.10% fee + 0.05% slippage) x 2
WIN = 180                                       # 30 days of 4-hour bars
MINP = 120
HORIZONS = {"4h": 1, "1d": 6, "3d": 18}
RUN = ["A_volume_burst_momentum", "B_capitulation_bounce", "C_btc_led_catch_up", "D_negative_funding"]

VARIANTS = {
    "A_volume_burst_momentum": {"buckets": [2, 3, 4], "unit": "z"},
    "B_capitulation_bounce": {"buckets": [2, 3, 4], "unit": "-z"},
    "C_btc_led_catch_up": {"buckets": [1, 2, 3], "unit": "shortfall/sigma"},
    "D_negative_funding": {"buckets": [0.0001, 0.0003, 0.001], "unit": "-funding per 8h"},
}


# ---------------------------------------------------------------- data

def configure(bar: str) -> None:
    """Switch every bar-dependent setting (declared in short-term.md, part 2). Thresholds stay in bar units."""
    global BAR, FREQ, BAR_DIR, OUT, WIN, MINP, HORIZONS, RUN
    FREQ = bar.replace("m", "min") if bar.endswith("m") else bar
    per_day = int(pd.Timedelta("1D") / pd.Timedelta(FREQ))
    BAR, BAR_DIR, OUT = bar, MAIN_DATA / f"intraday_{bar}", f"short-term-{bar}.json"
    WIN, MINP = 30 * per_day, 20 * per_day
    if bar == "1h":
        HORIZONS = {"1h": 1, "4h": 4, "1d": 24, "3d": 72}
    else:
        HORIZONS = {"15m": 1, "1h": 4, "4h": 16, "1d": 96}
    RUN = ["A_volume_burst_momentum", "B_capitulation_bounce", "C_btc_led_catch_up"]


def load_bars() -> dict[str, pd.DataFrame]:
    frames = {}
    # 4-hour bars are pickles since Dec 2026; the 1-hour and 15-minute research bars stay CSV
    for base, p in harness.candle_files(BAR_DIR, f"USDT_{BAR}").items():
        df = harness.read_candles(p)
        df = df[~df.index.duplicated()]
        frames[base] = df[df.index < CUTOFF]
    idx = pd.date_range(min(f.index[0] for f in frames.values()), CUTOFF - pd.Timedelta(FREQ), freq=FREQ)
    return {f: pd.DataFrame({b: d[f] for b, d in frames.items()}).reindex(idx)
            for f in ("open", "close", "quote_volume")}


def member_4h(h: harness.H, idx: pd.DatetimeIndex, bases: list[str]) -> pd.DataFrame:
    """True where the coin was a universe member at the close of the PREVIOUS day."""
    panel = h.panel(h.cfg())
    mem = panel["member"].astype(bool)
    by_base = pd.DataFrame({b: mem[[c for c in mem.columns if c.split("~")[0] == b]].any(axis=1)
                            if any(c.split("~")[0] == b for c in mem.columns) else False
                            for b in bases}, index=mem.index)
    prev = by_base.shift(1, fill_value=False)
    days = idx.floor("D")
    return pd.DataFrame(prev.reindex(days, fill_value=False).to_numpy(), index=idx, columns=bases)


def load_funding(idx: pd.DatetimeIndex, bases: list[str]) -> pd.DataFrame:
    """Funding rate known at a bar's close (funding time T -> the bar opening at T - one bar)."""
    smap = json.loads((FUND / "_symbol_map.json").read_text())
    out = pd.DataFrame(np.nan, index=idx, columns=bases)
    for b in bases:
        sym = smap.get(b)
        p = FUND / f"{sym}.csv" if sym else None
        if not p or not p.exists():
            continue
        f = pd.read_csv(p)
        t = pd.to_datetime(f["fundingTime"], unit="ms").dt.floor(FREQ) - pd.Timedelta(FREQ)
        s = pd.Series(f["fundingRate"].to_numpy(), index=t)
        s = s[~s.index.duplicated(keep="last")]
        out[b] = s.reindex(idx)
    return out


load_4h = load_bars  # name used by short_term_sleeve.py


# ---------------------------------------------------------------- signals

def signals(px: dict, member: pd.DataFrame, funding: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Conviction per (bar, coin) where the variant fires, NaN elsewhere."""
    close, qv = px["close"], px["quote_volume"]
    r = np.log(close / close.shift(1))
    sig = r.rolling(WIN, min_periods=MINP).std().shift(1)
    z = r / sig
    vmed = qv.rolling(WIN, min_periods=MINP).median().shift(1)
    burst = qv >= 3 * vmed
    ok = member & z.notna()

    rb = r["BTC"]
    zb = z["BTC"]
    cov = r.rolling(WIN, min_periods=MINP).cov(rb).shift(1)
    var_b = rb.rolling(WIN, min_periods=MINP).var().shift(1)
    beta = cov.div(var_b, axis=0)
    shortfall = (beta.mul(rb, axis=0) - r) / sig
    c_ok = ok & (zb >= 2).to_numpy()[:, None]
    c_ok["BTC"] = False

    return {
        "A_volume_burst_momentum": z.where(ok & burst & (z >= 2)),
        "B_capitulation_bounce": (-z).where(ok & burst & (z <= -2)),
        "C_btc_led_catch_up": shortfall.where(c_ok & (shortfall >= 1)),
        "D_negative_funding": (-funding).where(member & close.notna() & (funding <= -0.0001)),
    }


# ---------------------------------------------------------------- measurement

def forward(px: dict, n: int) -> pd.DataFrame:
    """Buy at the next bar's open, sell at the close of bar t+n."""
    fwd = px["close"].shift(-n) / px["open"].shift(-1) - 1
    return fwd


def day_clustered_t(ret: pd.Series, days: pd.Series) -> tuple[float, int]:
    g = ret.groupby(days.to_numpy()).mean()
    if len(g) < 3 or g.std() == 0:
        return float("nan"), len(g)
    return float(g.mean() / g.std() * np.sqrt(len(g))), len(g)


def summarise(ev: pd.DataFrame) -> dict:
    if ev.empty:
        return {"n": 0}
    t, nd = day_clustered_t(ev["net"], ev["day"])
    t2, _ = day_clustered_t(ev["net"] - COST, ev["day"])
    tx, _ = day_clustered_t(ev["excess"], ev["day"])
    return {
        "n": int(len(ev)), "days": nd,
        "mean_gross": round(float(ev["gross"].mean()), 5),
        "mean_net": round(float(ev["net"].mean()), 5),
        "mean_net_2x": round(float(ev["net"].mean() - COST), 5),
        "median_net": round(float(ev["net"].median()), 5),
        # mean of per-day means: what the day-clustered t tests (each day counts once)
        "day_mean_net": round(float(ev["net"].groupby(ev["day"].to_numpy()).mean().mean()), 5),
        "hit_rate_net": round(float((ev["net"] > 0).mean()), 3),
        "excess_vs_market": round(float(ev["excess"].mean()), 5),
        "vs_matched": round(float((ev["gross"] - ev["matched"]).mean()), 5),
        "t_day_net": round(t, 2), "t_day_net_2x": round(t2, 2), "t_day_excess": round(tx, 2),
        "sd": round(float(ev["gross"].std()), 4),
    }


def run() -> dict:
    h = harness.setup(ROOT)
    px = load_bars()
    idx, bases = px["close"].index, list(px["close"].columns)
    member = member_4h(h, idx, bases)
    member &= px["close"].notna() & px["open"].notna()
    funding = load_funding(idx, bases)
    sigs = signals(px, member, funding)

    btc = px["close"]["BTC"]
    btc_up = (btc > btc.rolling(WIN, min_periods=MINP).mean()).to_numpy()

    out = {"declared_in": "short-term.md", "cutoff": str(CUTOFF), "cost_round_trip": COST,
           "coins_4h": len(bases), "results": {}}
    for hz, n in HORIZONS.items():
        fwd = forward(px, n)
        valid_exit = pd.Series(idx, index=idx).shift(-n).notna().to_numpy()[:, None]
        fwd = fwd.where(valid_exit & member)
        mkt = fwd.mean(axis=1)
        for name, conv in ((k, sigs[k]) for k in RUN):
            fired = conv.notna() & fwd.notna()
            # matched baseline: same coin, same BTC state, same period, bars where it did not fire
            base_pool = fwd.where(~fired)
            st = np.where(btc_up, 1, 0)
            matched = {}
            for per, (a, b) in (("discovery", DISCOVERY), ("test", TEST)):
                sel = (idx >= a) & (idx < b)
                for s in (0, 1):
                    m = base_pool[sel & (st == s)].mean()
                    matched[(per, s)] = m
            rows = np.argwhere(fired.to_numpy())
            t_i, c_i = rows[:, 0], rows[:, 1]
            ev = pd.DataFrame({
                "time": idx[t_i], "coin": np.array(bases)[c_i],
                "conv": conv.to_numpy()[t_i, c_i], "gross": fwd.to_numpy()[t_i, c_i],
                "mkt": mkt.to_numpy()[t_i], "btc_up": st[t_i],
            })
            ev["net"] = ev["gross"] - COST
            ev["excess"] = ev["gross"] - ev["mkt"]
            ev["day"] = ev["time"].dt.floor("D")
            ev["period"] = np.where(ev["time"] < DISCOVERY[1], "discovery", "test")
            ev = ev[ev["time"] >= DISCOVERY[0]].copy()
            ev["matched"] = [matched[(p, s)].get(c, np.nan) for p, s, c in zip(ev["period"], ev["btc_up"], ev["coin"])]

            # walk-forward top 10%: threshold = 90th pct of conviction of all events strictly earlier
            ev = ev.sort_values("time", kind="stable").reset_index(drop=True)
            q = ev["conv"].expanding(min_periods=200).quantile(0.9).shift(1)
            ev["wf_thr"] = q.groupby(ev["time"]).transform("first")
            ev["wf_top"] = ev["conv"] >= ev["wf_thr"]

            edges = VARIANTS[name]["buckets"] + [np.inf]
            res = {}
            for per in ("discovery", "test"):
                e = ev[ev["period"] == per]
                res[per] = {"all": summarise(e)}
                for lo, hi in zip(edges[:-1], edges[1:]):
                    res[per][f"[{lo},{hi})"] = summarise(e[(e["conv"] >= lo) & (e["conv"] < hi)])
                res[per]["wf_top10"] = summarise(e[e["wf_top"]])
            top_lo = edges[-2]
            strongest = ev[ev["conv"] >= top_lo]
            res["strongest_by_year"] = {int(y): summarise(g) for y, g in strongest.groupby(strongest["time"].dt.year)}
            # POST-HOC diagnostic (added after the first results, not part of the declaration and not a
            # trial): strongest bucket split by BTC trend state, to see whether it is a market-rebound bet.
            res["posthoc_strongest_by_btc_state"] = {
                per: {("btc_up" if s else "btc_down"): summarise(g[g["btc_up"] == s]) for s in (1, 0)}
                for per, g in strongest.groupby("period")}
            wf = ev[ev["wf_top"]]
            res["wf_top10_by_year"] = {int(y): summarise(g) for y, g in wf.groupby(wf["time"].dt.year)}
            out["results"][f"{name}|{hz}"] = res
            s_t = res["test"][f"[{top_lo},inf)"]
            print(f"{name:<26} {hz:>3} | test strongest n={s_t.get('n',0):>5} net={s_t.get('mean_net',float('nan')):+.4f} "
                  f"2x={s_t.get('mean_net_2x',float('nan')):+.4f} t2x={s_t.get('t_day_net_2x',float('nan')):+.2f} "
                  f"vsM={s_t.get('vs_matched',float('nan')):+.4f} | test all n={res['test']['all'].get('n',0)} "
                  f"net={res['test']['all'].get('mean_net',float('nan')):+.4f}", flush=True)
    return out


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] != "4h":
        configure(sys.argv[1])
    result = run()
    result["bar"] = BAR
    (HERE / OUT).write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
    print("wrote", HERE / OUT)

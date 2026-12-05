"""Stage 2 of the short-term experiment: the 3-day capitulation-bounce sleeve (trial 81).

Declared in short-term.md ("Declaration, stage 2"), committed before this ran. Research only: writes
short-term-sleeve.json next to this file.

    python research/experiments/short_term_sleeve.py
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

import short_term_sim as st  # same data loading, universe and signal definitions as stage 1

HERE = Path(__file__).resolve().parent
SLOTS = 5
HOLD = 18
MIN_CONV = 4.0
SIDE_COST = 0.0015
WF_START = pd.Timestamp("2020-03-04")
LAST_DAY = pd.Timestamp("2026-12-01")
POOLS = (0.10, 0.20, 0.30)


def simulate(px: dict, conv: pd.DataFrame, side_cost: float, delay: int) -> dict:
    idx = px["close"].index
    O = px["open"].to_numpy()
    C = px["close"].to_numpy()
    Cff = px["close"].ffill().to_numpy()           # last available close (exit / marking when a bar is missing)
    cv = conv.to_numpy()
    T, N = C.shape
    # signals at bar t -> entry at bar t + 1 + delay
    entries: dict[int, list] = {}
    for t, c in np.argwhere(np.nan_to_num(cv, nan=-np.inf) >= MIN_CONV):
        entries.setdefault(t + 1 + delay, []).append((cv[t, c], c))

    cash, eq_prev = 1.0, 1.0
    pos: dict[int, tuple[float, int, float, int]] = {}   # coin -> (units, exit bar, cost basis, entry bar)
    equity = np.empty(T)
    trades = []
    skipped_full = 0
    for b in range(T):
        # entries at the open of bar b
        for k, c in sorted(entries.get(b, []), reverse=True):
            if c in pos:
                continue
            if len(pos) >= SLOTS:
                skipped_full += 1
                continue
            price = O[b, c]
            if not np.isfinite(price) or price <= 0:
                continue
            notional = min(eq_prev / SLOTS, cash)
            if notional <= 0:
                continue
            units = notional * (1 - side_cost) / price
            cash -= notional
            pos[c] = (units, min(b + HOLD - 1, T - 1), notional, b)
        # exits at the close of bar b
        for c in [c for c, p in pos.items() if p[1] == b]:
            units, _, basis, eb = pos.pop(c)
            proceeds = units * Cff[b, c] * (1 - side_cost)
            cash += proceeds
            trades.append({"entry": idx[eb], "exit": idx[b], "coin": c, "ret": proceeds / basis - 1,
                           "missing_exit_bar": bool(not np.isfinite(C[b, c]))})
        mtm = sum(u * Cff[b, c] for c, (u, *_rest) in pos.items())
        equity[b] = cash + mtm
        eq_prev = equity[b]

    eq4 = pd.Series(equity, index=idx)
    daily = eq4[eq4.index.hour == 20]
    daily.index = daily.index.floor("D")             # bar 20:00-24:00 closes the day
    daily = daily[daily.index <= LAST_DAY]
    tr = pd.DataFrame(trades)
    return {"equity": daily, "trades": tr, "skipped_full": skipped_full}


def summ(h, eq: pd.Series) -> dict:
    m = h.metrics.compute_metrics(eq.astype(float))
    yr = h.metrics.yearly_returns(eq.astype(float))
    d = {k: round(float(m[k]), 4) for k in ("cagr", "volatility", "sharpe", "max_drawdown", "longest_underwater_days")}
    d["start"], d["end"] = str(eq.index[0].date()), str(eq.index[-1].date())
    d["years"] = {int(k): round(float(v), 4) for k, v in yr.items()}
    return d


def combine(spot: pd.Series, pool: pd.Series, p: float) -> pd.Series:
    s = spot / spot.iloc[0]
    q = pool.reindex(spot.index).ffill()
    q = q / q.iloc[0]
    return (1 - p) * s + p * q


def trade_stats(tr: pd.DataFrame, names: list[str]) -> dict:
    if tr.empty:
        return {"trades": 0}
    yrs = tr["exit"].dt.year
    return {
        "trades": int(len(tr)),
        "trades_per_year": {int(y): int(n) for y, n in yrs.value_counts().sort_index().items()},
        "mean_trade": round(float(tr["ret"].mean()), 4),
        "median_trade": round(float(tr["ret"].median()), 4),
        "hit_rate": round(float((tr["ret"] > 0).mean()), 3),
        "worst_trade": round(float(tr["ret"].min()), 4),
        "worst_trade_coin": names[int(tr.loc[tr["ret"].idxmin(), "coin"])],
        "worst_trade_entry": str(tr.loc[tr["ret"].idxmin(), "entry"]),
        "missing_exit_bar": int(tr["missing_exit_bar"].sum()),
        "mean_trade_by_year": {int(y): round(float(g.mean()), 4) for y, g in tr["ret"].groupby(yrs)},
    }


def main() -> None:
    h = st.harness.setup(st.ROOT)
    px = st.load_4h()
    idx, bases = px["close"].index, list(px["close"].columns)
    member = st.member_4h(h, idx, bases) & px["close"].notna() & px["open"].notna()
    funding = st.load_funding(idx, bases)
    conv = st.signals(px, member, funding)["B_capitulation_bounce"]
    conv = conv[conv.index >= st.DISCOVERY[0]].reindex(idx)

    cfg = h.cfg()
    panel = h.panel(cfg)
    fit = h.optimize.fit(panel, cfg, verbose=False, save=False, use_cache=False)
    spot = fit["wf"]["oos_equity"]
    spot = spot[(spot.index >= WF_START) & (spot.index <= LAST_DAY)]
    base = summ(h, spot)
    print(f"[trend WF] cagr {base['cagr']:.1%} sharpe {base['sharpe']:.2f} dd {base['max_drawdown']:.1%}", flush=True)

    out = {"declared_in": "short-term.md (stage 2)", "trial": 81, "slots": SLOTS, "hold_bars": HOLD,
           "min_conviction": MIN_CONV, "trend_walk_forward": base, "cases": {}}
    cash_pool = pd.Series(1.0, index=spot.index)
    out["pool_held_as_cash"] = {f"{int(p*100)}%": summ(h, combine(spot, cash_pool, p)) for p in POOLS}

    for label, cost, delay in (("base", SIDE_COST, 0), ("2x_costs", 2 * SIDE_COST, 0), ("late_fill", SIDE_COST, 1)):
        sim = simulate(px, conv, cost, delay)
        pool = sim["equity"]
        r = {"pool_full_2018": summ(h, pool),
             "pool_walk_forward_window": summ(h, pool[pool.index >= WF_START]),
             "trade_stats": trade_stats(sim["trades"], bases),
             "signals_skipped_all_slots_full": sim["skipped_full"],
             "combined": {f"{int(p*100)}%": summ(h, combine(spot, pool, p)) for p in POOLS}}
        out["cases"][label] = r
        pf, ts = r["pool_full_2018"], r["trade_stats"]
        print(f"[{label}] pool 2018+: cagr {pf['cagr']:.1%} sharpe {pf['sharpe']:.2f} dd {pf['max_drawdown']:.1%} "
              f"trades {ts['trades']} mean {ts['mean_trade']:+.2%} hit {ts['hit_rate']:.0%} | years "
              + ", ".join(f"{y}:{v:+.1%}" for y, v in pf["years"].items()), flush=True)
        for p in POOLS:
            c = r["combined"][f"{int(p*100)}%"]
            k = out["pool_held_as_cash"][f"{int(p*100)}%"]
            print(f"    combined {int(p*100)}%: cagr {c['cagr']:.1%} sharpe {c['sharpe']:.2f} dd {c['max_drawdown']:.1%}"
                  f"   (pool as cash: {k['cagr']:.1%} / {k['sharpe']:.2f} / {k['max_drawdown']:.1%})", flush=True)

    (HERE / "short-term-sleeve.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    print("wrote", HERE / "short-term-sleeve.json")


if __name__ == "__main__":
    main()

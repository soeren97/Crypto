"""Upper bound for a strategy selector: pick, with hindsight, the best strategy in each period.

Reads selector-oracle-returns.csv (walk-forward daily returns of the current method and every
variant tested in December 2026, rebuilt from the experiment/* branches), writes selector-oracle.json.
No switching costs: this is a ceiling, not a strategy.
"""
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
START, END = pd.Timestamp("2020-03-04"), pd.Timestamp("2026-12-02")

R = pd.read_csv(HERE / "selector-oracle-returns.csv", index_col=0, parse_dates=True)
R["cash"] = 0.0
assert R.index[0] == START and R.index[-1] == END, (R.index[0], R.index[-1])


def stats(r: pd.Series) -> dict:
    e = (1 + r).cumprod()
    yrs = (r.index[-1] - r.index[0]).days / 365.25
    sd = r.std()
    return {"cagr": round(float(e.iloc[-1] ** (1 / yrs) - 1), 4),
            "sharpe": round(float(r.mean() / sd * math.sqrt(365)) if sd > 0 else 0.0, 2),
            "max_dd": round(float((1 - e / e.cummax()).max()), 4),
            "years": {int(y): round(float((1 + g).prod() - 1), 4) for y, g in r.groupby(r.index.year)}}


trend_family = [c for c in R.columns if not c.startswith("short pool")]
sets = {
    "placebo: trend + its 4h-exit tweaks": ["trend (current)"] + [c for c in R.columns if c.startswith("4h exits")],
    "trend + cash only": ["trend (current)", "cash"],
    "18 long-only strategies + cash": trend_family,
    "everything incl. short pools": list(R.columns),
}
freqs = {"year": "YE", "quarter": "QE", "month": "ME"}

out = {"strategies": {c: stats(R[c]) for c in R.columns}, "oracle": {}, "chase": {}}
print(f"{len(R.columns)} strategies, {R.index[0].date()}..{R.index[-1].date()}")
base = out["strategies"]["trend (current)"]
print(f"trend (current): cagr {base['cagr']:.1%} sharpe {base['sharpe']:.2f} dd {base['max_dd']:.1%}\n")

for sname, cols in sets.items():
    for fname, fq in freqs.items():
        g = R[cols].groupby(pd.Grouper(freq=fq))
        period_ret = g.apply(lambda x: (1 + x).prod() - 1)
        best = period_ret.idxmax(axis=1)
        pick = best.reindex(R.index, method="bfill")  # each day takes its period's winner
        r = pd.Series([R.at[d, pick[d]] for d in R.index], index=R.index)
        s = stats(r)
        s["share_of_periods_not_trend"] = round(float((best != "trend (current)").mean()), 3)
        s["picks"] = best.value_counts().to_dict()
        out["oracle"][f"{sname} | {fname}"] = s
        print(f"ORACLE {sname:38s} {fname:8s} cagr {s['cagr']:6.1%} sharpe {s['sharpe']:5.2f} dd {s['max_dd']:5.1%}"
              f"  periods not trend {s['share_of_periods_not_trend']:.0%}")
    print()

# a real selector with no hindsight: hold last period's winner (performance chasing)
for sname in ("18 long-only strategies + cash", "everything incl. short pools"):
    cols = sets[sname]
    for fname, fq in (("quarter", "QE"), ("month", "ME")):
        period_ret = R[cols].groupby(pd.Grouper(freq=fq)).apply(lambda x: (1 + x).prod() - 1)
        prev_best = period_ret.idxmax(axis=1).shift(1).fillna("trend (current)")
        pick = prev_best.reindex(R.index, method="bfill")
        r = pd.Series([R.at[d, pick[d]] for d in R.index], index=R.index)
        s = stats(r)
        out["chase"][f"{sname} | {fname}"] = s
        print(f"CHASE  {sname:38s} {fname:8s} cagr {s['cagr']:6.1%} sharpe {s['sharpe']:5.2f} dd {s['max_dd']:5.1%}")

# how far apart are the strategies at all? yearly return table
yr = pd.DataFrame({c: out["strategies"][c]["years"] for c in R.columns}).T
print("\nYearly returns (%):")
print((yr * 100).round(1).to_string())
print("\nBest strategy per year and its margin over trend (pp):")
for y in yr.columns:
    b = yr[y].idxmax()
    print(f"  {y}: {b:35s} {yr.at[b, y]:+.1%}  vs trend {yr.at['trend (current)', y]:+.1%}  "
          f"margin {100 * (yr.at[b, y] - yr.at['trend (current)', y]):+.1f}")
(HERE / "selector-oracle.json").write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")

"""Part 2 decision rules (declared in short-term.md, part 2): gate per cell, and finer bar vs 4-hour.

    python research/experiments/short_term_compare.py 1h        # reads short-term.json and short-term-1h.json
    python research/experiments/short_term_compare.py 15m 1h    # 15-minute against the 1-hour results
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
COST = 0.003
TEST_YEARS = (2023, 2024, 2025, 2026)


def strongest_key(cell: dict) -> str:
    return [k for k in cell["test"] if k.startswith("[")][-1]


def gate(cell: dict) -> dict:
    k = strongest_key(cell)
    t, d = cell["test"][k], cell["discovery"][k]
    if not t.get("n"):
        return {"bucket": k, "n": 0, "pass": False}
    years = cell["strongest_by_year"]
    pos_years = sum(1 for y in TEST_YEARS if years.get(str(y), {}).get("mean_net_2x", -1) > 0)
    checks = {
        "1_mean_and_per_day_net_2x_positive": t["mean_net_2x"] > 0 and t["day_mean_net"] - COST > 0,
        "2_t_2x_above_2": t["t_day_net_2x"] > 2,
        "3_beats_market_t_above_1": t["excess_vs_market"] > 0 and t.get("t_day_excess", float("nan")) > 1,
        "4_discovery_per_day_net_positive": bool(d.get("n")) and d["day_mean_net"] > 0,
        "5_positive_2x_in_3_of_4_test_years": pos_years >= 3,
    }
    return {"bucket": k, "n": t["n"], "days": t["days"], "net_2x": t["mean_net_2x"],
            "per_day_net_2x": round(t["day_mean_net"] - COST, 5), "t_2x": t["t_day_net_2x"],
            "excess": t["excess_vs_market"], "t_excess": t.get("t_day_excess"),
            "discovery_per_day_net": d.get("day_mean_net"), "positive_test_years_2x": pos_years,
            "checks": checks, "pass": all(checks.values())}


def main(bar: str, against: str = "4h") -> dict:
    fine = json.loads((HERE / f"short-term-{bar}.json").read_text())["results"]
    coarse = json.loads((HERE / ("short-term.json" if against == "4h" else f"short-term-{against}.json")).read_text())["results"]
    gates = {k: gate(v) for k, v in fine.items()}
    shared, wins = [], 0
    for k, v in fine.items():
        if k in coarse:
            f = v["test"][strongest_key(v)].get("day_mean_net")
            c = coarse[k]["test"][strongest_key(coarse[k])].get("day_mean_net")
            better = f is not None and c is not None and f > c       # same cost on both sides, so 1x = 2x ordering
            wins += better
            shared.append({"cell": k, f"{bar}_per_day_net_2x": None if f is None else round(f - COST, 5),
                           f"{against}_per_day_net_2x": None if c is None else round(c - COST, 5), "finer_better": better})
    out = {"bar": bar, "against": against, "gate": gates, "cells_passing": [k for k, g in gates.items() if g["pass"]],
           "shared_cells": shared, "finer_better_count": wins, "shared_count": len(shared)}
    out["go_finer"] = bool(out["cells_passing"]) or (len(shared) == 9 and wins >= 6)
    for k, g in gates.items():
        if g.get("n"):
            print(f"{k:<30} {g['bucket']:<9} n={g['n']:>5} d={g['days']:>4} net2x={g['net_2x']:+.4f} "
                  f"perday2x={g['per_day_net_2x']:+.4f} t2x={g['t_2x']:+.2f} xs={g['excess']:+.4f} "
                  f"txs={g['t_excess']:+.2f} disc={g['discovery_per_day_net']:+.4f} yrs={g['positive_test_years_2x']} "
                  f"{'PASS' if g['pass'] else 'fail ' + ','.join(c[0] for c, ok in g['checks'].items() if not ok)}")
        else:
            print(f"{k:<30} no events")
    for s in shared:
        print(f"  {s['cell']:<30} {bar} {s[f'{bar}_per_day_net_2x']:+.4f} vs {against} {s[f'{against}_per_day_net_2x']:+.4f} "
              f"{'finer better' if s['finer_better'] else ''}")
    print(f"cells passing: {out['cells_passing']}; finer better in {wins}/{len(shared)}; go finer: {out['go_finer']}")
    (HERE / f"short-term-{bar}-vs-{against}.json" if against != "4h" else HERE / f"short-term-{bar}-decision.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "1h", sys.argv[2] if len(sys.argv) > 2 else "4h")

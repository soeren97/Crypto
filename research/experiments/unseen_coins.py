"""The frozen method on coins it was never designed on (diagnostic, not a variant).

Run from the repository root of a worktree (or the main checkout):

    python research/experiments/unseen_coins.py

Reads market data from the main checkout's data/ through harness.py (read-only), writes
research/experiments/unseen-coins-universe.json (the unseen coin list, same shape as
data/universe.json) and research/experiments/unseen-coins.json (raw results).
See unseen-coins.md for what is measured and how it is read.
"""
from __future__ import annotations

import copy
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import harness  # noqa: E402

if not harness.MAIN_DATA.exists() and ROOT.parent.name == "worktrees":
    # running inside a git worktree (.claude/worktrees/<name>): market data lives in the main checkout
    harness.MAIN_DATA = ROOT.parents[2] / "data"

END = pd.Timestamp("2026-12-02")      # model.json data_through; later days are the frozen holdout
WF_START = pd.Timestamp("2020-03-04")  # first walk-forward test day of the baseline
UNSEEN_PATH = HERE / "unseen-coins-universe.json"
OUT_PATH = HERE / "unseen-coins.json"


# ---------------------------------------------------------------- the unseen coin set
def build_unseen(h, cfg: dict) -> dict:
    """Every USDT coin in data/ that `universe.build_candidates` would keep (same exclusion_reason and
    split_at_gaps), minus every coin and gap-split piece that is in data/universe.json's candidates."""
    quote = cfg["data_quote"]
    real = json.loads((harness.MAIN_DATA / "universe.json").read_text(encoding="utf-8"))
    cands = set(real["candidates"])
    syms = sorted(f"{b}{quote}" for b in harness.candle_files(harness.MAIN_DATA, f"{quote}_1d"))  # pickle or CSV
    # all_bases for the leveraged-token test: every archived pair, i.e. the scanned files plus the
    # ones build_candidates excluded without downloading (leveraged / pegged)
    bases = {s[: -len(quote)] for s in syms} | set(real["excluded"])
    frames, excluded = {}, {}
    for sym in syms:
        base = sym[: -len(quote)]
        df = h.data.load_symbol(sym, cfg["start_date"], update=False)
        if df is not None:
            df = df[df.index <= END]
        reason = h.universe.exclusion_reason(base, bases, df)
        if reason:
            excluded[base] = reason
        else:
            frames.update(h.universe.split_at_gaps(df, base))
    unseen = sorted(c for c in frames if c not in cands)
    last = max(f.index[-1] for f in frames.values())
    out = {
        "built": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "quote": quote,
        "rule": "unseen: every coin build_candidates would keep that is NOT in data/universe.json candidates "
                f"(never among the {cfg['candidate_rank']} most traded); data cut at {END.date()}",
        "pairs_scanned": len(syms),
        "candidates": unseen,
        "ended": {c: str(frames[c].index[-1].date()) for c in unseen if (last - frames[c].index[-1]).days > 7},
        "excluded": dict(sorted(excluded.items())),
        "history_days": {c: int(len(frames[c])) for c in unseen},
    }
    UNSEEN_PATH.write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out


# ---------------------------------------------------------------- panels
def truncate(panel: dict) -> dict:
    return {k: v.loc[:END] for k, v in panel.items()}


def real_panel(h, cfg: dict) -> dict:
    h.universe.UNIVERSE_PATH = harness.MAIN_DATA / "universe.json"
    return truncate(h.data.load_panel(cfg, update=False))


def unseen_panel(h, cfg: dict) -> dict:
    """Unseen coins plus BTC. BTC is only the regime coin: it is left out of the volume ranking and its
    membership is False every day, so it can never be bought. `universe_size` unseen coins are members."""
    h.universe.UNIVERSE_PATH = UNSEEN_PATH
    try:
        panel = truncate(h.data.load_panel(cfg, update=False))
    finally:
        h.universe.UNIVERSE_PATH = harness.MAIN_DATA / "universe.json"
    regime = cfg["regime_coin"]
    qv = panel["quote_volume"].drop(columns=[regime])
    mem = h.universe.membership(qv, int(cfg["universe_size"]), int(cfg["universe_volume_days"]))
    panel["member"] = mem.reindex(columns=panel["close"].columns, fill_value=False).astype(bool)
    assert not panel["member"][regime].any()
    return panel


# ---------------------------------------------------------------- measurement
def summ(h, eq: pd.Series, res=None, start=None) -> dict:
    eq = eq.dropna()
    if start is not None:
        eq = eq.loc[start:]
    m = h.metrics.compute_metrics(eq)
    yr = h.metrics.yearly_returns(eq)
    d = {k: round(float(m[k]), 4) for k in ("cagr", "volatility", "sharpe", "max_drawdown", "longest_underwater_days")}
    d["start"], d["end"] = str(eq.index[0].date()), str(eq.index[-1].date())
    d["years"] = {int(k): round(float(v), 4) for k, v in yr.items()}
    if res is not None and start is None:
        years = max((eq.index[-1] - eq.index[0]).days / 365.25, 1e-9)
        d["orders"] = int(res.n_orders)
        d["breaker_trips"] = int(res.breaker_trips)
        d["halt_hit_days"] = len(res.halt_dates)
        d["first_halt_hit"] = str(res.halt_dates[0].date()) if res.halt_dates else None
        d["turnover_per_year"] = round(res.traded_value / float(eq.mean()) / years, 2)
        d["fees"] = round(float(res.fees), 2)
        if res.weights is not None:
            w = res.weights.loc[eq.index[0]:]
            inv = w.sum(axis=1)
            d["avg_invested"] = round(float(inv.mean()), 4)
            d["share_days_invested"] = round(float((inv > 0.01).mean()), 4)
            held = (w > 1e-6)
            d["distinct_coins_held"] = int(held.any().sum())
            first = inv[inv > 0.01]
            d["first_invested"] = str(first.index[0].date()) if len(first) else None
    elif res is not None and res.weights is not None:  # a slice of a longer run: exposure only
        inv = res.weights.loc[eq.index[0]:].sum(axis=1)
        d["avg_invested"] = round(float(inv.mean()), 4)
        d["share_days_invested"] = round(float((inv > 0.01).mean()), 4)
    return d


def coin_pnl(res, since=None, top: int = 8) -> dict:
    t = res.trades
    if t is None or t.empty:
        return {"n_trades": 0}
    if since is not None:
        t = t[t["exit"] >= since]
    by = t.groupby("coin")["pnl"].sum().sort_values(ascending=False)
    pos = by[by > 0].sum()
    total = by.sum()
    return {
        "n_trades": int(len(t)),
        "total_pnl": round(float(total), 2),
        "best": {c: round(float(v), 2) for c, v in by.head(top).items()},
        "worst": {c: round(float(v), 2) for c, v in by.tail(5).items()},
        "best_coin_share_of_total": round(float(by.iloc[0] / total), 3) if total > 0 else None,
        "best_coin_share_of_gains": round(float(by.iloc[0] / pos), 3) if pos > 0 else None,
        "pnl_without_best_coin": round(float(total - by.iloc[0]), 2),
    }


def members_basket(panel: dict, cfg: dict) -> pd.Series:
    """Equal weight, daily rebalanced, no costs, in yesterday's members (no look-ahead)."""
    close = panel["close"]
    r = close.pct_change(fill_method=None)
    mem = panel["member"].shift(1, fill_value=False).astype(bool)
    r = r.where(mem).iloc[int(cfg["warmup_days"]):].mean(axis=1, skipna=True).fillna(0.0)
    r.iloc[0] = 0.0
    return float(cfg["initial_capital"]) * (1.0 + r).cumprod()


def eligible_stats(h, panel: dict, params: dict, cfg: dict) -> dict:
    sig = h.backtest.compute_signals(panel, params, cfg["risk"], cfg["regime_coin"])
    allowed_n = sig["eligible"].sum(axis=1)
    mem_n = panel["member"].sum(axis=1)
    wf = slice(WF_START, END)
    return {
        "avg_members_full": round(float(mem_n.iloc[int(cfg["warmup_days"]):].mean()), 2),
        "avg_members_wf": round(float(mem_n.loc[wf].mean()), 2),
        "avg_eligible_full": round(float(allowed_n.iloc[int(cfg["warmup_days"]):].mean()), 2),
        "avg_eligible_wf": round(float(allowed_n.loc[wf].mean()), 2),
        "eligible_by_year": {int(y): round(float(v), 2) for y, v in allowed_n.groupby(allowed_n.index.year).mean().items()},
        "members_by_year": {int(y): round(float(v), 2) for y, v in mem_n.groupby(mem_n.index.year).mean().items()},
    }


def run_row(h, label: str, panel: dict, cfg: dict, params: dict, *, wf_fit: bool = True,
            cost_mult: float = 1.0, exec_delay: int = 0, benchmarks: bool = True) -> dict:
    t0 = time.time()
    out = {"label": label, "params": params,
           "settings": {"universe_size": cfg["universe_size"], "min_quote_volume": cfg["risk"]["min_quote_volume"],
                        "impact": cfg["costs"]["impact"], "cost_mult": cost_mult, "exec_delay": exec_delay},
           "coins_in_panel": int(panel["close"].shape[1])}
    full = h.backtest.run_backtest(panel, params, cfg, record=True, cost_mult=cost_mult, exec_delay=exec_delay)
    out["full"] = summ(h, full.equity, full)
    out["wf_slice"] = summ(h, full.equity, full, start=WF_START)  # primary walk-forward-period figure
    fresh = h.backtest.run_backtest(panel, params, cfg, record=True, cost_mult=cost_mult, exec_delay=exec_delay,
                                    start_date=WF_START)
    out["wf_fresh"] = summ(h, fresh.equity, fresh)
    out["coin_pnl_full"] = coin_pnl(full)
    out["coin_pnl_wf_fresh"] = coin_pnl(fresh)
    if benchmarks:
        out["eligibility"] = eligible_stats(h, panel, params, cfg)
        coins = [c for c in panel["close"].columns if c != cfg["regime_coin"]]
        bh_all = h.backtest.buy_and_hold(panel, cfg, coins)
        bh_mem = members_basket(panel, cfg)
        out["bh_all_full"] = summ(h, bh_all)
        out["bh_all_wf"] = summ(h, bh_all, start=WF_START)
        out["bh_members_full"] = summ(h, bh_mem)
        out["bh_members_wf"] = summ(h, bh_mem, start=WF_START)
    if wf_fit:
        f = h.optimize.fit(panel, cfg, verbose=False, save=False, use_cache=False)
        out["harness_wf"] = summ(h, f["wf"]["oos_equity"])
        out["harness_wf"]["fold_params"] = [{k: fo["params"][k] for k in ("top_k", "trail_stop")} | {"test_start": fo["test_start"]}
                                             for fo in f["model"]["walk_forward"]["folds"]]
        out["harness_wf"]["refit_params"] = {k: f["model"]["params"][k] for k in ("top_k", "trail_stop")}
    out["seconds"] = round(time.time() - t0, 1)
    s, w = out["full"], out["wf_slice"]
    line = (f"[{label}] full {s['cagr']:.1%} sh {s['sharpe']:.2f} dd {s['max_drawdown']:.1%} ord {s['orders']} "
            f"| WF-slice {w['cagr']:.1%} sh {w['sharpe']:.2f} dd {w['max_drawdown']:.1%}")
    if "harness_wf" in out:
        hw = out["harness_wf"]
        line += f" | harness WF {hw['cagr']:.1%} sh {hw['sharpe']:.2f} dd {hw['max_drawdown']:.1%}"
    print(line + f" ({out['seconds']}s)", flush=True)
    return out


def main() -> None:
    h = harness.setup(ROOT)
    model = json.loads((ROOT / "model.json").read_text(encoding="utf-8"))
    params = dict(model["params"])
    base_cfg = h.cfg()
    assert base_cfg["universe_mode"] == "dynamic"

    results = {"meta": {"end": str(END.date()), "wf_start": str(WF_START.date()), "params": params}}
    rows = []

    # 1. baseline (real dynamic universe)
    p_real = real_panel(h, base_cfg)
    rows.append(run_row(h, "1 baseline: real dynamic universe", p_real, base_cfg, params))
    ref = model["walk_forward"]["oos_metrics"]
    # model.json's stored walk-forward figures were computed with flat slippage (before costs.impact
    # existed): reproduce them with impact 0; the impact-on run above is the reference row.
    flat = copy.deepcopy(base_cfg)
    flat["costs"]["impact"] = 0.0
    fm = h.metrics.compute_metrics(h.optimize.fit(p_real, flat, verbose=False, save=False, use_cache=False)["wf"]["oos_equity"])
    results["meta"]["baseline_flat_cost_wf"] = {k: round(float(fm[k]), 6) for k in ("cagr", "sharpe", "max_drawdown")}
    results["meta"]["model_json_wf"] = {k: round(float(ref[k]), 6) for k in ("cagr", "sharpe", "max_drawdown")}
    results["meta"]["baseline_reproduces_model_json_at_flat_costs"] = bool(
        all(abs(fm[k] - ref[k]) < 1e-6 for k in ("cagr", "sharpe", "max_drawdown")))
    print("baseline (flat costs) reproduces model.json walk-forward:",
          results["meta"]["baseline_reproduces_model_json_at_flat_costs"], flush=True)
    rows.append(run_row(h, "1s baseline, 2x costs", p_real, base_cfg, params, wf_fit=False, cost_mult=2.0, benchmarks=False))
    rows.append(run_row(h, "1s baseline, fills a day late", p_real, base_cfg, params, wf_fit=False, exec_delay=1, benchmarks=False))

    # the unseen set
    u = build_unseen(h, base_cfg)
    results["meta"]["unseen"] = {"coins": len(u["candidates"]), "ended": len(u["ended"]),
                                 "gap_pieces": [c for c in u["candidates"] if "~" in c],
                                 "with_400_days": sum(v >= 400 for v in u["history_days"].values()),
                                 "excluded_locally": len(u["excluded"])}
    print("unseen set:", results["meta"]["unseen"], flush=True)

    def cfg_with(size=12, mqv=None, impact=1.0):
        c = copy.deepcopy(base_cfg)
        c["universe_size"] = size
        if mqv is not None:
            c["risk"]["min_quote_volume"] = mqv
        c["costs"]["impact"] = impact
        return c

    c2 = cfg_with()
    rows.append(run_row(h, "2 unseen top 12, min volume 5M, impact on", unseen_panel(h, c2), c2, params))
    c3 = cfg_with(mqv=0)
    p3 = unseen_panel(h, c3)
    rows.append(run_row(h, "3 unseen top 12, min volume 0, impact on", p3, c3, params))
    c4 = cfg_with(mqv=0, impact=0.0)
    rows.append(run_row(h, "4 unseen top 12, min volume 0, flat costs", p3, c4, params))
    c5 = cfg_with(size=1000, mqv=0)
    rows.append(run_row(h, "5 unseen all eligible, min volume 0, impact on", unseen_panel(h, c5), c5, params))
    rows.append(run_row(h, "6a row 3 at 2x costs", p3, c3, params, wf_fit=False, cost_mult=2.0, benchmarks=False))
    rows.append(run_row(h, "6b row 3 filled a day late", p3, c3, params, wf_fit=False, exec_delay=1, benchmarks=False))

    results["rows"] = rows
    OUT_PATH.write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
    print(f"saved {OUT_PATH}", flush=True)


if __name__ == "__main__":
    main()

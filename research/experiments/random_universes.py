"""Is the real coin universe lucky or typical? Diagnostic of the unchanged method (no new variant).

Runs the method at the fixed parameters in model.json on many random point-in-time 12-coin universes
chosen without regard to trading volume, and compares with the real universe (the 12 most-traded of
the 186 candidates). See random-universes.md for the declared procedure.

Run from the worktree (or main checkout) root:

    python research/experiments/random_universes.py               # declared run, writes random-universes.json
    python research/experiments/random_universes.py --check       # equivalence checks only (scratch seed)

Reads market data from the main checkout's data/ (read-only); never writes there.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
MAIN_EXPERIMENTS = Path(r"C:\Code\Misc\Crypto\research\experiments")  # harness that reads the main checkout's data/
OUT = Path(__file__).resolve().parent / "random-universes.json"

SEED = 20261205          # declared seed
SCRATCH_SEED = 777       # used only by --check
END = pd.Timestamp("2026-12-02")      # last in-sample day (holdout starts after the freeze)
WF_START = pd.Timestamp("2020-03-04")  # first walk-forward test day
SIZE = 12
N_A, N_A0, N_B, N_WF = 1000, 500, 1000, 30
POOL_ID = {"A": 0, "A0": 0, "B": 1}  # A and A0 share priorities: the same draws with and without the volume filter

_G: dict = {}  # per-process state


# ----------------------------------------------------------------------------- data
def _setup():
    if "h" in _G:
        return _G
    sys.path.insert(0, str(MAIN_EXPERIMENTS))
    import harness  # noqa
    h = harness.setup(ROOT)
    cfg = h.cfg()
    params = json.loads((ROOT / "model.json").read_text(encoding="utf-8"))["params"]
    pa = h.data.load_panel(cfg, update=False)
    pa = {k: v.loc[:END] for k, v in pa.items()}
    index = pa["close"].index
    real_member = pa.pop("member")
    pb = _pool_b_panel(h, cfg, index)
    pools = {"A": pa, "B": pb}
    elig = {}
    for name, p in pools.items():
        close = p["close"]
        alive = close.ffill().notna() & close.bfill().notna()  # inside the coin's data span
        hist = close.notna().cumsum() >= int(cfg["risk"]["min_history_days"])
        elig[name] = (alive & hist).to_numpy()
    _G.update(h=h, cfg=cfg, params=params, pools=pools, elig=elig, real_member=real_member, sig={})
    return _G


def _pool_b_panel(h, cfg, index):
    """Every usable coin in data/: the exclusions and gap splits of universe.build_candidates."""
    quote = cfg["data_quote"]
    files = sorted(h.data.DATA_DIR.glob(f"*{quote}_1d.csv"))
    bases = {f.name[: -len(f"{quote}_1d.csv")] for f in files}
    frames = {}
    for f in files:
        base = f.name[: -len(f"{quote}_1d.csv")]
        df = pd.read_csv(f, parse_dates=["date"]).set_index("date")
        if h.universe.exclusion_reason(base, bases, df):
            continue
        frames.update(h.universe.split_at_gaps(df, base))
    frames = {c: d.loc[:END] for c, d in frames.items() if len(d.loc[:END])}
    return {f: pd.DataFrame({c: d[f] for c, d in frames.items()}).reindex(index) for f in h.data.FIELDS}


def _cfg_for(run: str) -> dict:
    import copy
    cfg = copy.deepcopy(_G["cfg"])
    if run in ("A0", "B"):
        cfg["risk"]["min_quote_volume"] = 0.0
    return cfg


def _base_signals(run: str) -> dict:
    """Signals for the whole pool without any membership mask (computed once per run type)."""
    if run not in _G["sig"]:
        pool = "B" if run == "B" else "A"
        cfg = _cfg_for(run)
        _G["sig"][run] = _G["h"].backtest.compute_signals(_G["pools"][pool], _G["params"], cfg["risk"], cfg["regime_coin"])
    return _G["sig"][run]


# ----------------------------------------------------------------------------- draws
def draw_member(pool: str, i: int, seed: int) -> pd.DataFrame:
    """Each coin gets a random priority; each day the universe is the SIZE highest-priority coins that
    are inside their data span and have min_history_days of history that day."""
    close = _G["pools"][pool]["close"]
    elig = _G["elig"][pool]
    rng = np.random.default_rng([seed, POOL_ID[pool], i])
    prio = rng.permutation(close.shape[1])
    order = np.argsort(-prio, kind="stable")             # highest priority first
    es = elig[:, order]
    ms = es & (np.cumsum(es, axis=1) <= SIZE)
    m = np.zeros_like(ms)
    m[:, order] = ms
    return pd.DataFrame(m, index=close.index, columns=close.columns)


def run_with_member(run: str, member: pd.DataFrame, subset: bool = True):
    """Backtest of the unchanged method with `member` as the universe. Returns (result, panel, signals)."""
    h, params = _G["h"], _G["params"]
    cfg = _cfg_for(run)
    pool = "B" if run == "B" else "A"
    panel = _G["pools"][pool]
    sig0 = _base_signals(run)
    cols = list(panel["close"].columns)
    if subset:  # coins that are never members can never be bought; dropping them changes nothing (checked)
        cols = [c for c in cols if member[c].any() or c == cfg["regime_coin"]]
    p = {k: v[cols] for k, v in panel.items()}
    mem = member[cols].reindex(p["close"].index).fillna(False).astype(bool)
    p["member"] = mem
    sig = {k: (v[cols] if isinstance(v, pd.DataFrame) else v) for k, v in sig0.items()}
    # identical to compute_signals with p["member"]: membership only zeroes strength (checked in --check)
    sig["strength"] = sig["strength"].where(mem, 0.0)
    sig["eligible"] = sig["eligible"] & mem
    res = h.backtest.run_backtest(p, params, cfg, signals=sig, record=True)
    return res, p, sig


def bh_member(panel: dict, member: pd.DataFrame, start: pd.Timestamp) -> pd.Series:
    """Equal-weight buy and hold of the day's members (held from yesterday's close), daily rebalanced, no costs."""
    close = panel["close"][member.columns]
    r = close.pct_change(fill_method=None)
    held = member.shift(1, fill_value=False)
    rr = r.where(held)
    daily = rr.mean(axis=1, skipna=True).fillna(0.0)
    daily = daily.loc[start:]
    daily.iloc[0] = 0.0
    return 10000.0 * (1.0 + daily).cumprod()


def _summ(eq: pd.Series, halt_full: bool | None = None, floor: float = 0.80, halt_dd: float = 0.25) -> dict:
    m = _G["h"].metrics.compute_metrics(eq)
    d = {k: float(m[k]) for k in ("cagr", "sharpe", "max_drawdown", "longest_underwater_days")}
    d["total_return"] = float(eq.iloc[-1] / eq.iloc[0] - 1.0)
    if halt_full is None:  # from the curve itself: drawdown from its own high >= 25% or below 80% of its start
        dd = 1.0 - eq / eq.cummax()
        d["halt"] = bool((dd >= halt_dd - 1e-12).any() or (eq <= floor * eq.iloc[0]).any())
    else:
        d["halt"] = bool(halt_full)
    return d


def _slice_wf(eq: pd.Series) -> pd.Series:
    # start at the close before WF_START so the first walk-forward day's return is included
    i = eq.index.searchsorted(WF_START)
    return eq.iloc[max(i - 1, 0):]


def evaluate_member(run: str, member: pd.DataFrame, label) -> dict:
    res, p, sig = run_with_member(run, member)
    real = _G["real_member"].reindex(columns=member.columns, fill_value=False).reindex(member.index).fillna(False)
    eq = res.equity
    start = eq.index[0]
    wf_mask = member.index >= WF_START
    mem_np = member.to_numpy()
    # tradable members: member, history and the volume filter (what compute_signals calls "allowed")
    cfg = _cfg_for(run)
    adv = sig["adv"]
    liquid = (adv >= float(cfg["risk"]["min_quote_volume"])).reindex(columns=member.columns, fill_value=False).to_numpy()
    allowed = mem_np & liquid
    in_bt = member.index >= start
    out = {"label": label, "run": run}
    out["full"] = _summ(eq, halt_full=len(res.halt_dates) > 0)
    out["wf"] = _summ(_slice_wf(eq))
    bh = bh_member(p, p["member"], start)
    out["bh_full"] = _summ(bh)
    out["bh_wf"] = _summ(_slice_wf(bh))
    out["breaker_trips"] = int(res.breaker_trips)
    out["orders"] = int(res.n_orders)
    out["fees"] = float(res.fees)
    w = res.weights
    out["avg_invested_full"] = float(w.sum(axis=1).mean())
    out["avg_invested_wf"] = float(w.loc[WF_START:].sum(axis=1).mean())
    for tag, mask in (("full", in_bt), ("wf", wf_mask)):
        md = mem_np[mask]
        out[f"members_per_day_{tag}"] = float(md.sum(axis=1).mean())
        out[f"tradable_per_day_{tag}"] = float(allowed[mask].sum(axis=1).mean())
        rd = real.to_numpy()[mask]
        out[f"overlap_real_{tag}"] = float((md & rd).sum() / max(md.sum(), 1))
    out["distinct_members"] = int(mem_np[in_bt].any(axis=0).sum())
    # membership churn: coins entering per year
    enters = (mem_np[1:] & ~mem_np[:-1])[in_bt[1:]].sum()
    out["entries_per_year"] = float(enters / (in_bt.sum() / 365.25))
    return out


def _task(args):
    run, i, seed = args
    _setup()
    pool = "B" if run == "B" else "A"
    t0 = time.time()
    out = evaluate_member(run, draw_member(pool, i, seed), i)
    out["seconds"] = round(time.time() - t0, 2)
    return out


def _wf_task(args):
    i, seed = args
    _setup()
    t0 = time.time()
    member = draw_member("A", i, seed)
    out = {"label": i, "run": "A-refit"}
    out.update(_refit(member))
    out["seconds"] = round(time.time() - t0, 2)
    return out


def _refit(member: pd.DataFrame) -> dict:
    h = _G["h"]
    cfg = _cfg_for("A")
    panel = _G["pools"]["A"]
    cols = [c for c in panel["close"].columns if member[c].any() or c == cfg["regime_coin"]]
    p = {k: v[cols] for k, v in panel.items()}
    p["member"] = member[cols]
    fit = h.optimize.fit(p, cfg, verbose=False, save=False, use_cache=False)
    wf_eq = fit["wf"]["oos_equity"]
    d = _summ(wf_eq)
    d["params_final"] = {k: fit["model"]["params"][k] for k in ("top_k", "trail_stop")}
    d["fold_params"] = [(f["params"]["top_k"], f["params"]["trail_stop"]) for f in fit["model"]["walk_forward"]["folds"]]
    return {"wf_refit": d}


# ----------------------------------------------------------------------------- references
def references() -> dict:
    g = _setup()
    h = g["h"]
    out = {}
    real = g["real_member"]
    for run in ("A", "A0"):
        out[f"real_{run}"] = evaluate_member(run, real, f"real universe ({'min_quote_volume 0' if run == 'A0' else 'as traded'})")
    # BTC buy and hold
    btc = g["pools"]["A"]["close"]["BTC"]
    idx0 = g["pools"]["A"]["close"].index[int(g["cfg"]["warmup_days"])]
    btc_eq = 10000.0 * btc.loc[idx0:] / btc.loc[idx0]
    out["btc_bh"] = {"full": _summ(btc_eq), "wf": _summ(_slice_wf(btc_eq))}
    # walk-forward with refit on the real universe (should reproduce model.json: 18.2%, Sharpe 1.40)
    p = dict(g["pools"]["A"]); p["member"] = real
    fit = h.optimize.fit(p, g["cfg"], verbose=False, save=False, use_cache=False)
    out["real_refit"] = _summ(fit["wf"]["oos_equity"])
    # eligible pool size (inside data span + 200 days of history) on 1 January of each year
    sizes = {}
    for name in ("A", "B"):
        e = pd.DataFrame(g["elig"][name], index=g["pools"][name]["close"].index)
        sizes[name] = {str(d.year): int(e.loc[d].sum()) for d in pd.date_range("2018-03-05", END, freq="YS")}
    sizes["A_first_day"] = int(g["elig"]["A"][int(g["cfg"]["warmup_days"])].sum())
    out["eligible_coins_jan1"] = sizes
    out["pool_sizes"] = {k: int(v["close"].shape[1]) for k, v in g["pools"].items()}
    return out


# ----------------------------------------------------------------------------- summary
METRICS = ("cagr", "sharpe", "max_drawdown", "longest_underwater_days")
LOWER_BETTER = {"max_drawdown", "longest_underwater_days"}


def _pct(a, q):
    return float(np.percentile(a, q))


def summarize(rows: list, real: dict) -> dict:
    out = {"n": len(rows)}
    for per in ("wf", "full"):
        s = {}
        for m in METRICS:
            a = np.array([r[per][m] for r in rows])
            rv = real[per][m]
            better = (a > rv) if m in LOWER_BETTER else (a < rv)
            ties = np.isclose(a, rv)
            s[m] = {"p5": _pct(a, 5), "p25": _pct(a, 25), "median": _pct(a, 50), "p75": _pct(a, 75), "p95": _pct(a, 95),
                    "mean": float(a.mean()), "real": rv,
                    # share of draws the real universe does better than (ties count half); 100 = better than all
                    "real_percentile": float(100.0 * (better.sum() + 0.5 * ties.sum()) / len(a))}
        s["share_losing_money"] = float(np.mean([r[per]["total_return"] < 0 for r in rows]))
        s["share_hit_halt_or_floor"] = float(np.mean([r[per]["halt"] for r in rows]))
        # trend rules vs equal-weight buy and hold of the same draw's coins (paired)
        bh = f"bh_{per}"
        d_cagr = np.array([r[per]["cagr"] - r[bh]["cagr"] for r in rows])
        d_sh = np.array([r[per]["sharpe"] - r[bh]["sharpe"] for r in rows])
        d_dd = np.array([r[per]["max_drawdown"] - r[bh]["max_drawdown"] for r in rows])
        s["vs_buy_and_hold"] = {
            "bh_cagr_median": _pct([r[bh]["cagr"] for r in rows], 50),
            "bh_sharpe_median": _pct([r[bh]["sharpe"] for r in rows], 50),
            "bh_max_drawdown_median": _pct([r[bh]["max_drawdown"] for r in rows], 50),
            "bh_share_losing_money": float(np.mean([r[bh]["total_return"] < 0 for r in rows])),
            "cagr_diff": {"p5": _pct(d_cagr, 5), "median": _pct(d_cagr, 50), "p95": _pct(d_cagr, 95)},
            "sharpe_diff": {"p5": _pct(d_sh, 5), "median": _pct(d_sh, 50), "p95": _pct(d_sh, 95)},
            "drawdown_diff": {"p5": _pct(d_dd, 5), "median": _pct(d_dd, 50), "p95": _pct(d_dd, 95)},
            "share_higher_cagr": float(np.mean(d_cagr > 0)),
            "share_higher_sharpe": float(np.mean(d_sh > 0)),
            "share_smaller_drawdown": float(np.mean(d_dd < 0)),
            "real": {"bh_cagr": real[bh]["cagr"], "bh_sharpe": real[bh]["sharpe"], "bh_max_drawdown": real[bh]["max_drawdown"]},
        }
        out[per] = s
    for k in ("avg_invested_wf", "tradable_per_day_wf", "members_per_day_wf", "overlap_real_wf", "overlap_real_full",
              "distinct_members", "entries_per_year", "orders", "breaker_trips"):
        a = np.array([r[k] for r in rows], dtype=float)
        out[k] = {"p5": _pct(a, 5), "median": _pct(a, 50), "p95": _pct(a, 95), "real": real.get(k)}
    # does a draw's result track how much it overlaps the real universe or how much it can trade?
    wf_c = np.array([r["wf"]["cagr"] for r in rows])
    for k in ("overlap_real_wf", "tradable_per_day_wf", "avg_invested_wf"):
        a = np.array([r[k] for r in rows])
        out[f"corr_wf_cagr_vs_{k}"] = float(np.corrcoef(a, wf_c)[0, 1]) if a.std() > 0 else None
    return out


def summarize_refit(rows: list, real_refit: dict, fixed_rows: list, real_fixed: dict) -> dict:
    out = {"n": len(rows)}
    for m in METRICS:
        a = np.array([r["wf_refit"][m] for r in rows])
        rv = real_refit[m]
        better = (a > rv) if m in LOWER_BETTER else (a < rv)
        out[m] = {"p5": _pct(a, 5), "p25": _pct(a, 25), "median": _pct(a, 50), "p75": _pct(a, 75), "p95": _pct(a, 95),
                  "real": rv, "real_percentile": float(100.0 * better.mean())}
        f = np.array([r["wf"][m] for r in fixed_rows])  # the same draws at fixed parameters
        out[m]["fixed_same_draws_median"] = _pct(f, 50)
        out[m]["refit_minus_fixed_median"] = _pct(a - f, 50)
        out[m]["corr_refit_fixed"] = float(np.corrcoef(a, f)[0, 1]) if a.std() > 0 and f.std() > 0 else None
        out[m]["real_fixed"] = real_fixed["wf"][m]
    out["share_losing_money"] = float(np.mean([r["wf_refit"]["total_return"] < 0 for r in rows]))
    out["share_hit_halt_or_floor"] = float(np.mean([r["wf_refit"]["halt"] for r in rows]))
    return out


# ----------------------------------------------------------------------------- checks
def check() -> None:
    g = _setup()
    h, cfg, params = g["h"], g["cfg"], g["params"]
    # 1. real membership through this script's path == plain run_backtest on load_panel's panel
    pa = dict(g["pools"]["A"]); pa["member"] = g["real_member"]
    direct = h.backtest.run_backtest(pa, params, cfg, record=False).equity
    mine = run_with_member("A", g["real_member"])[0].equity
    print("real via script path, max abs diff:", float((direct - mine).abs().max()), "| full cagr",
          round(h.metrics.compute_metrics(mine)["cagr"], 4))
    # 2. pool B panel restricted to the 186 candidates reproduces pool A
    pb = g["pools"]["B"]
    cand = list(g["pools"]["A"]["close"].columns)
    pbr = {k: v[cand] for k, v in pb.items()}; pbr["member"] = g["real_member"]
    eqb = h.backtest.run_backtest(pbr, params, cfg, record=False).equity
    print("pool B panel on the 186 candidates, max abs diff:", float((direct - eqb).abs().max()))
    # 3. subset + strength shortcut == full-width compute_signals with the member mask
    for run in ("A", "A0", "B"):
        pool = "B" if run == "B" else "A"
        mem = draw_member(pool, 0, SCRATCH_SEED)
        eq_fast = run_with_member(run, mem)[0].equity
        c = _cfg_for(run)
        pf = dict(g["pools"][pool]); pf["member"] = mem
        eq_slow = h.backtest.run_backtest(pf, params, c, record=False).equity
        print(f"draw path {run}: max abs diff {float((eq_fast - eq_slow).abs().max()):.3e}, members/day "
              f"{mem.to_numpy().sum(axis=1)[-1]}, distinct {int(mem.any().sum())}")
    t0 = time.time(); _task(("A", 1, SCRATCH_SEED)); print("A draw seconds", round(time.time() - t0, 2))
    t0 = time.time(); _task(("B", 1, SCRATCH_SEED)); print("B draw seconds", round(time.time() - t0, 2))
    t0 = time.time(); _wf_task((1, SCRATCH_SEED)); print("refit draw seconds", round(time.time() - t0, 2))


def _init():
    _setup()
    for run in ("A", "A0", "B"):
        _base_signals(run)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--n", type=str, default=None, help="override draws: A,A0,B,WF (for quick tests)")
    a = ap.parse_args()
    if a.check:
        check()
        return
    n_a, n_a0, n_b, n_wf = (N_A, N_A0, N_B, N_WF) if a.n is None else [int(x) for x in a.n.split(",")]
    out_path = OUT if a.n is None and a.seed == SEED else OUT.with_name("random-universes-test.json")
    t0 = time.time()
    _init()
    refs = references()
    print(f"references done ({time.time() - t0:.0f}s): real fixed WF cagr {refs['real_A']['wf']['cagr']:.4f}, "
          f"refit WF cagr {refs['real_refit']['cagr']:.4f} sharpe {refs['real_refit']['sharpe']:.3f}", flush=True)
    result = {"seed": a.seed, "size": SIZE, "end": str(END.date()), "wf_start": str(WF_START.date()),
              "params": _G["params"], "references": refs, "runs": {}, "summary": {}}
    tasks = [("A", i, a.seed) for i in range(n_a)] + [("A0", i, a.seed) for i in range(n_a0)] + \
            [("B", i, a.seed) for i in range(n_b)]
    rows: dict = {"A": [], "A0": [], "B": []}
    with Pool(a.workers, initializer=_init) as pool:
        for k, r in enumerate(pool.imap(_task, tasks, chunksize=4), 1):
            rows[r["run"]].append(r)
            if k % 50 == 0:
                print(f"  {k}/{len(tasks)} draws ({time.time() - t0:.0f}s)", flush=True)
        wf_rows = list(pool.imap(_wf_task, [(i, a.seed) for i in range(n_wf)]))
    print(f"draws done ({time.time() - t0:.0f}s)", flush=True)
    for run in rows:
        result["runs"][run] = rows[run]
        if rows[run]:
            # headline: against the real universe as traded; also against the real universe with the
            # volume filter off (the same setting the A0 and B draws run with)
            result["summary"][run] = summarize(rows[run], refs["real_A"])
            if run != "A":
                result["summary"][run + "_vs_real_vol0"] = summarize(rows[run], refs["real_A0"])
    result["runs"]["A-refit"] = wf_rows
    if wf_rows:
        result["summary"]["A-refit"] = summarize_refit(wf_rows, refs["real_refit"], rows["A"][:n_wf], refs["real_A"])
    result["seconds"] = round(time.time() - t0)
    out_path.write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
    print(f"saved {out_path} ({result['seconds']}s)")


if __name__ == "__main__":
    main()

"""Calibration on historical data, with walk-forward validation.

Every parameter combination in the grid is backtested once over the full history.
Then, repeatedly: pick the best combination using only data *before* a cut-off
date, and record how that choice performed in the months *after* it. Stitching
those "after" periods together gives an out-of-sample equity curve - an honest
estimate of how the whole fit-then-trade procedure would have done.

Selection favours parameter "plateaus" over isolated peaks: a combination's score
is blended with the scores of its grid neighbours, because a setting that only
works at one exact value is usually a fluke.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import pickle
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from .config import DATA_DIR, MODEL_PATH, write_json_atomic
from .metrics import compute_metrics, objective
from .strategy import compute_signals
from .tranches import as_books, is_books, run_method

SIGNAL_KEYS = ("trend_window", "mom_window", "regime_window")


def grid_combos(grid: dict) -> tuple[list[str], list[tuple]]:
    names = list(grid.keys())
    return names, list(itertools.product(*[[_hashable(v) for v in grid[k]] for k in names]))


def _plain(v):
    if isinstance(v, (list, tuple)):
        return [int(x) for x in v]
    return float(v) if isinstance(v, float) else int(v)


def _hashable(v):
    """Window lists (ensembles) become tuples so combinations can be dictionary keys."""
    return tuple(v) if isinstance(v, (list, tuple)) else v


def _grid_fingerprint(panel: dict, cfg: dict) -> str:
    blob = json.dumps(
        {k: cfg.get(k) for k in ("grid", "risk", "costs", "universe", "universe_mode", "universe_size", "universe_volume_days",
                                  "warmup_days", "initial_capital", "data_quote", "cash_yield", "tranches")},
        sort_keys=True,
    )
    for h, p in sorted(as_books(panel).items()):
        close = p["close"]
        blob += f"|{h}|{close.index[-1]}|{close.shape}|{float(np.nansum(close.iloc[-1])):.6f}"
    return hashlib.sha1(blob.encode()).hexdigest()[:16]


def run_grid(panel: dict, cfg: dict, verbose: bool = True, use_cache: bool = True) -> dict:
    """Backtests every grid combination. Returns {names, combos, index, returns[C x T]}."""
    cache = DATA_DIR / "grid_cache.pkl"
    fp = _grid_fingerprint(panel, cfg)
    if use_cache and cache.exists():
        try:
            saved = pickle.loads(cache.read_bytes())
            if saved.get("fingerprint") == fp:
                return saved
        except Exception:
            pass
    names, combos = grid_combos(cfg["grid"])
    books = as_books(panel)
    sig_cache: dict = {}
    rows = []
    index = None
    for n, combo in enumerate(combos):
        params = dict(zip(names, combo))
        sig_key = tuple(params[k] for k in SIGNAL_KEYS)
        if sig_key not in sig_cache:
            sig_cache[sig_key] = {h: compute_signals(p, params, cfg["risk"], cfg["regime_coin"]) for h, p in books.items()}
        sig = sig_cache[sig_key]
        res = run_method(panel, params, cfg, signals=sig if is_books(panel) else sig[0], record=False)
        index = res.equity.index
        rows.append(res.returns.to_numpy())
        if verbose and (n + 1) % 20 == 0:
            print(f"  tested {n + 1}/{len(combos)} parameter combinations")
    out = {"fingerprint": fp, "names": names, "combos": combos, "index": index, "returns": np.vstack(rows)}
    if use_cache:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(pickle.dumps(out))
    return out


def _neighbours(names: list[str], combos: list[tuple], grid: dict) -> list[list[int]]:
    pos = {c: i for i, c in enumerate(combos)}
    out = []
    for combo in combos:
        near = []
        for d, name in enumerate(names):
            values = [_hashable(v) for v in grid[name]]
            j = values.index(combo[d])
            for jj in (j - 1, j + 1):
                if 0 <= jj < len(values):
                    near.append(pos[combo[:d] + (values[jj],) + combo[d + 1:]])
        out.append(near)
    return out


def score_window(grid_res: dict, grid: dict, lo: int, hi: int) -> tuple[np.ndarray, np.ndarray]:
    """(raw, plateau-smoothed) objective of every combination over rows lo:hi."""
    raw = np.array([objective(r[lo:hi]) for r in grid_res["returns"]])
    near = _neighbours(grid_res["names"], grid_res["combos"], grid)
    smooth = np.array([0.5 * raw[i] + 0.5 * (np.mean(raw[nb]) if nb else raw[i]) for i, nb in enumerate(near)])
    return raw, smooth


def walk_forward(grid_res: dict, cfg: dict) -> dict:
    wf = cfg["walk_forward"]
    T = grid_res["returns"].shape[1]
    index = grid_res["index"]
    test_days = int(wf["test_days"])
    first_cut = int(wf["min_train_days"] if wf.get("anchored", True) else wf["train_days"])
    folds = []
    oos = np.zeros(T)
    cut = first_cut
    while cut < T:
        hi = min(cut + test_days, T)
        lo = 0 if wf.get("anchored", True) else cut - int(wf["train_days"])
        raw, smooth = score_window(grid_res, cfg["grid"], lo, cut)
        best = int(np.argmax(smooth))
        test_r = grid_res["returns"][best, cut:hi]
        oos[cut:hi] = test_r
        all_test = np.array([objective(r[cut:hi]) for r in grid_res["returns"]])
        folds.append({
            "train_start": str(index[lo].date()), "train_end": str(index[cut - 1].date()),
            "test_start": str(index[cut].date()), "test_end": str(index[hi - 1].date()),
            "params": dict(zip(grid_res["names"], grid_res["combos"][best])),
            "train_objective": float(raw[best]),
            "test_objective": float(objective(test_r)),
            "test_return": float(np.prod(1.0 + test_r) - 1.0),
            # where the chosen combination ranked among all combinations in the unseen period (1.0 = best)
            "test_percentile": float((all_test <= all_test[best]).mean()),
        })
        cut = hi
    oos_index = index[first_cut:]
    equity = pd.Series(float(cfg["initial_capital"]) * np.cumprod(1.0 + oos[first_cut:]), index=oos_index, name="oos_equity")
    return {"folds": folds, "oos_equity": equity}


def fit(panel: dict, cfg: dict, verbose: bool = True, save: bool = True, use_cache: bool = True) -> dict:
    """Calibrates on history, validates walk-forward, and writes model.json."""
    grid_res = run_grid(panel, cfg, verbose=verbose, use_cache=use_cache)
    wf = walk_forward(grid_res, cfg)
    T = grid_res["returns"].shape[1]
    anchored = cfg["walk_forward"].get("anchored", True)
    lo = 0 if anchored else max(0, T - int(cfg["walk_forward"]["train_days"]))
    raw, smooth = score_window(grid_res, cfg["grid"], lo, T)
    best = int(np.argmax(smooth))
    params = {k: _plain(v) for k, v in zip(grid_res["names"], grid_res["combos"][best])}
    oos_metrics = compute_metrics(wf["oos_equity"])
    model = {
        "params": params,
        "fitted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "data_through": str(grid_res["index"][-1].date()),
        "train_start": str(grid_res["index"][lo].date()),
        "train_objective": float(raw[best]),
        "plateau_objective": float(smooth[best]),
        "combinations_tested": len(grid_res["combos"]),
        "walk_forward": {
            "folds": wf["folds"],
            "oos_metrics": oos_metrics,
        },
    }
    if save:
        write_json_atomic(MODEL_PATH, model)
    return {"model": model, "grid": grid_res, "wf": wf, "raw": raw, "smooth": smooth, "best": best}

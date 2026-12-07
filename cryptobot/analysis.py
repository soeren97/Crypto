"""Self-audit: scores the current method and lists concrete problems with it.

The headline numbers come from the walk-forward out-of-sample curve (parameters
chosen without seeing the period they are judged on). On top of that the audit
runs stress tests and looks for the usual ways a backtest fools you: overfitting,
fragile parameters, profits that hinge on a few lucky days or one coin, an edge
that has faded, costs, timing sensitivity and a signal with no predictive power.
"""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd

from . import research
from .backtest import buy_and_hold
from .config import REPORT_DIR, STATE_DIR, active_params, write_json_atomic
from .data import DataError, data_quality, load_method_panels
from .metrics import (bootstrap_band, compute_metrics, deflated_sharpe, drawdown, monthly_returns, objective,
                      trade_stats, yearly_returns)
from .optimize import _hashable, _neighbours, fit
from .strategy import compute_signals
from .tranches import base_panel, is_books, map_books, run_method
from .universe import load_candidates

SEVERITY_ORDER = {"critical": 0, "serious": 1, "warning": 2, "info": 3}
# "overfitting" holds the deflated Sharpe ratio, the only check that depends on how many method variants
# have been tried; it was one of five equal parts of "luck_independence" (weight 15), so 12 + 3 keeps the
# overall score exactly where it was.
WEIGHTS = {"growth": 15, "steadiness": 25, "risk_control": 20, "robustness": 20, "luck_independence": 12,
           "overfitting": 3, "predictive_power": 5}


def _lin(x: float, lo: float, hi: float) -> float:
    """0 at `lo`, 100 at `hi`, linear between (lo may be greater than hi for 'lower is better')."""
    if not np.isfinite(x):
        return 0.0
    return float(np.clip((x - lo) / (hi - lo), 0.0, 1.0) * 100.0)


def _ratio(a: float, b: float) -> float:
    return float(a / b) if b > 0 else 0.0


def monte_carlo(returns: np.ndarray, halt_dd: float, horizon: int = 365, sims: int = 2000, block: int = 20, seed: int = 7) -> dict:
    """Block bootstrap: reshuffles history in 20-day chunks to see the spread of one-year outcomes."""
    rng = np.random.default_rng(seed)
    n = len(returns)
    if n < block * 3:
        return {}
    n_blocks = math.ceil(horizon / block)
    starts = rng.integers(0, n - block, size=(sims, n_blocks))
    idx = (starts[:, :, None] + np.arange(block)[None, None, :]).reshape(sims, -1)[:, :horizon]
    paths = np.cumprod(1.0 + returns[idx], axis=1)
    final = paths[:, -1] - 1.0
    dd = (1.0 - paths / np.maximum.accumulate(np.maximum(paths, 1.0), axis=1)).max(axis=1)
    return {
        "p_loss_1y": float((final < 0).mean()),
        "p5_return_1y": float(np.percentile(final, 5)),
        "median_return_1y": float(np.median(final)),
        "p95_return_1y": float(np.percentile(final, 95)),
        "p95_max_drawdown_1y": float(np.percentile(dd, 95)),
        "p_halt_1y": float((dd >= halt_dd).mean()),
    }


def signal_power(panel: dict, signals: dict, warmup: int, horizon: int = 7) -> dict:
    """Does the score actually predict? Rank correlation between score and the next week's return.

    Measured only on coins the bot could rank that day: in the dynamic universe, that
    day's members (about 12), not every coin with price data (over 100, most of them
    never tradable). In the fixed universe the panel already holds only the fixed list.
    """
    close = panel["close"]
    fwd = close.shift(-horizon) / close - 1.0
    rows = slice(warmup, len(close) - horizon, horizon)  # non-overlapping samples
    score, f = signals["score"].iloc[rows], fwd.iloc[rows]
    valid = score.notna() & f.notna()
    if "member" in panel:
        valid &= panel["member"].reindex_like(close).fillna(False).astype(bool).iloc[rows]
    enough = valid.sum(axis=1) >= 4
    ic = score.where(valid).rank(axis=1).corrwith(f.where(valid).rank(axis=1), axis=1)[enough].dropna()
    elig = signals["eligible"].iloc[rows]
    f_all = f.where(valid)
    in_ret = f_all.where(elig).stack()
    out_ret = f_all.where(~elig).stack()
    return {
        "horizon_days": horizon,
        "mean_ic": float(ic.mean()) if len(ic) else 0.0,
        "ic_t_stat": float(ic.mean() / ic.std() * math.sqrt(len(ic))) if len(ic) > 2 and ic.std() > 0 else 0.0,
        "ic_samples": int(len(ic)),
        "fwd_return_when_buyable": float(in_ret.mean()) if len(in_ret) else 0.0,
        "fwd_return_when_not": float(out_ret.mean()) if len(out_ret) else 0.0,
        "hit_rate_when_buyable": float((in_ret > 0).mean()) if len(in_ret) else 0.0,
        "hit_rate_when_not": float((out_ret > 0).mean()) if len(out_ret) else 0.0,
    }


def live_drift(panel: dict, params: dict, cfg: dict, expected_returns: np.ndarray | None = None) -> dict | None:
    """Compares what the running bot actually earned with what the backtest says it should have."""
    path = STATE_DIR / f"{cfg['live']['mode']}.json"
    if not path.exists():
        return None
    state = json.loads(path.read_text(encoding="utf-8"))
    hist = state.get("history", [])
    if len(hist) < 14:
        return {"days": len(hist), "enough": False}
    live = pd.Series([h["equity"] for h in hist], index=pd.to_datetime([h["date"] for h in hist]))
    sim_cfg = dict(cfg, initial_capital=float(live.iloc[0]))
    if state.get("mode") == "live":
        sim_cfg["cash_yield"] = 0.0  # live cash earns nothing unless you arrange it yourself
    sim = run_method(panel, params, sim_cfg, record=False, start_date=live.index[0]).equity
    sim = sim.reindex(live.index).ffill()
    out = {
        "days": len(hist), "enough": True, "mode": state.get("mode", "paper"),
        "live_return": float(live.iloc[-1] / live.iloc[0] - 1.0),
        "backtest_return": float(sim.iloc[-1] / sim.iloc[0] - 1.0),
    }
    if expected_returns is not None:
        out.update(_versus_history(out["live_return"], expected_returns, len(hist) - 1))
    return out


def _versus_history(actual: float, past_returns: np.ndarray, days: int) -> dict:
    """Where a realised return over `days` falls among what resampled history says to expect."""
    band = bootstrap_band(past_returns, days)
    if not len(band):
        return {}
    return {"expected_p5": float(np.percentile(band, 5)), "expected_median": float(np.median(band)),
            "expected_p95": float(np.percentile(band, 95)), "percentile": float((band <= actual).mean())}


def holdout_check(oos_eq: pd.Series, fingerprint: str) -> dict:
    """Walk-forward results after the design freeze: the only data not seen while designing."""
    frz = research.load_freeze()
    if not frz:
        return {"frozen": False}
    out = {"frozen": True, "holdout_start": frz["holdout_start"], "frozen_at": frz["frozen_at"],
           "valid": frz["fingerprint"] == fingerprint}
    if not out["valid"]:
        return out
    start = pd.Timestamp(frz["holdout_start"])
    before, after = oos_eq.loc[:start], oos_eq.loc[start:]
    days = len(after) - 1
    out["days"] = max(days, 0)
    if days >= 1:
        out["return"] = float(after.iloc[-1] / after.iloc[0] - 1.0)
        out.update(_versus_history(out["return"], before.pct_change().dropna().to_numpy(), days))
    return out


def _shock(panel: dict, day: pd.Timestamp, factors: list[float], coins: list[str] | None = None) -> dict:
    """Copy of the panel where `coins` (default: all) follow `factors` (multipliers on the close) from `day` on."""
    idx = panel["close"].index
    i0 = idx.get_loc(day)
    f_close = np.ones(len(idx))
    f_close[i0:i0 + len(factors)] = factors
    f_close[i0 + len(factors):] = factors[-1]
    f_open = np.ones(len(idx))
    f_open[1:] = f_close[:-1]  # each day opens where the previous one closed
    out = dict(panel)
    cols = list(panel["close"].columns) if coins is None else coins
    for key, f in (("close", f_close), ("open", f_open), ("high", np.maximum(f_open, f_close)),
                   ("low", np.minimum(f_open, f_close))):
        out[key] = panel[key].copy()
        out[key][cols] = panel[key][cols].mul(f, axis=0)
    return out


def crash_scenarios(panel: dict, params: dict, cfg: dict, weights: pd.DataFrame, events: int = 3) -> dict:
    """Injects market-wide crashes on the days the strategy held the most, and measures the loss.

    History never tripped the circuit breaker, so this is the only evidence that the
    protections work. Slow crash: every coin -8% a day for 6 days (-39%). One coin:
    the same slide in the largest holding only, which the market filter does not see.
    Gap: every coin -35% in a single day, which no once-a-day rule can react to.
    """
    exposure = weights.sum(axis=1)
    last_ok = exposure.index[-1] - pd.Timedelta(days=90)
    picks: list = []
    for d in exposure.loc[:last_ok].sort_values(ascending=False).index:
        if all(abs((d - q).days) > 180 for q in picks):
            picks.append(d)
        if len(picks) == events:
            break
    no_stop = dict(params, trail_stop=0.0)
    variants = [("All protections on", params, {}, True),
                ("Circuit breaker off", params, {"breaker_drawdown": 9.9}, True),
                ("Trailing stop off", no_stop, {}, True),
                ("All off (breaker, stop and hard halt)", no_stop, {"breaker_drawdown": 9.9}, False)]
    slide = [0.92 ** (k + 1) for k in range(6)]
    shapes = {"slow": (slide, False), "single": (slide, True), "gap": ([0.65], False)}
    losses: dict = {}
    for shape, (factors, one_coin) in shapes.items():
        for day in picks:
            coins = [str(weights.loc[day].idxmax())] if one_coin else None
            # with tranches, every copy gets the crash in its next daily candle after `day`
            shocked = map_books(panel, lambda p: _shock(p, day + pd.Timedelta(days=1), factors,
                                                       None if coins is None else [c for c in coins if c in p["close"]]))
            sig = _signals(shocked, params, cfg)
            for label, p, override, halt in (variants if shape != "gap" else variants[:1] + variants[-1:]):
                eq = run_method(shocked, p, cfg, signals=sig, record=False, risk_override=override,
                                enforce_halt=halt).equity
                window = eq.loc[day: day + pd.Timedelta(days=60)]
                losses.setdefault((shape, label), []).append(float(1.0 - window.min() / window.iloc[0]))
    rows = [{"shape": shape, "label": label, "avg_loss": float(np.mean(v)), "worst_loss": float(np.max(v))}
            for (shape, label), v in losses.items()]
    return {"dates": [str(d.date()) for d in picks], "exposure": [float(exposure.loc[d]) for d in picks], "rows": rows}


def universe_comparison(cfg: dict, oos_start: pd.Timestamp) -> dict | None:
    """Walk-forward result with the other universe mode, to measure survivorship bias."""
    mode = cfg.get("universe_mode", "fixed")
    alt = "dynamic" if mode == "fixed" else "fixed"
    if alt == "dynamic" and not load_candidates():
        return None
    alt_cfg = dict(cfg, universe_mode=alt)
    try:
        alt_panel = load_method_panels(alt_cfg, update=False)
    except DataError:
        return None
    eq = fit(alt_panel, alt_cfg, verbose=False, save=False, use_cache=False)["wf"]["oos_equity"].loc[oos_start:]
    m = compute_metrics(eq)
    return {"mode": alt, "coins": int(base_panel(alt_panel)["close"].shape[1]), "cagr": m["cagr"],
            "max_drawdown": m["max_drawdown"], "sharpe": m["sharpe"], "equity": eq}


def _signals(panel: dict, params: dict, cfg: dict):
    """Signals for one panel, or {hour: signals} for tranche panels."""
    one = lambda p: compute_signals(p, params, cfg["risk"], cfg["regime_coin"])  # noqa: E731
    return map_books(panel, one)


def analyze(panel: dict, cfg: dict, verbose: bool = True) -> dict:
    """The audit. `panel` is what data.load_method_panels returns: one panel, or {hour: panel}
    with tranches. Figures for the method (walk-forward, full history, stress tests, crashes,
    the holdout and the running bot) use every tranche; the coin-level diagnostics (signal
    power, data quality, benchmarks) use the 00:00 UTC panel."""
    p0 = base_panel(panel)
    params, model = active_params(cfg)
    risk = cfg["risk"]
    warmup = int(cfg["warmup_days"])
    issues: list[dict] = []

    def issue(severity, title, detail, suggestion=""):
        issues.append({"severity": severity, "title": title, "detail": detail, "suggestion": suggestion})

    if verbose:
        print("Re-running calibration and walk-forward validation...")
    fitted = fit(panel, cfg, verbose=verbose, save=False)
    grid, wf = fitted["grid"], fitted["wf"]
    oos_eq: pd.Series = wf["oos_equity"]
    oos_r = oos_eq.pct_change().fillna(0.0).to_numpy()
    oos = compute_metrics(oos_eq)

    if verbose:
        print("Backtesting current parameters and running stress tests...")
    signals = _signals(panel, params, cfg)
    full_res = run_method(panel, params, cfg, signals=signals)
    full = compute_metrics(full_res.equity)
    trades = full_res.trades
    tstats = trade_stats(trades)
    exposure = full_res.weights.sum(axis=1)

    btc_eq = buy_and_hold(p0, cfg, [cfg["regime_coin"]])
    ew_eq = buy_and_hold(p0, cfg)
    btc_oos = btc_eq.loc[oos_eq.index[0]:]
    bench = {"btc_full": compute_metrics(btc_eq), "btc_oos": compute_metrics(btc_oos),
             "equal_weight_oos": compute_metrics(ew_eq.loc[oos_eq.index[0]:])}

    # ---- stress tests on the current parameters ----------------------------
    def variant(label, run_cfg=None, **kw):
        m = compute_metrics(run_method(panel, params, run_cfg or cfg, signals=signals, record=False, **kw).equity)
        return {"label": label, "cagr": m["cagr"], "max_drawdown": m["max_drawdown"], "sharpe": m["sharpe"]}

    stress = [
        {"label": "Baseline (current parameters, full history)", "cagr": full["cagr"], "max_drawdown": full["max_drawdown"], "sharpe": full["sharpe"]},
        variant("Trading costs x2", cost_mult=2.0),
        variant("Trading costs x3", cost_mult=3.0),
        variant("Orders filled one day late", exec_delay=1),
        variant("Circuit breaker switched off", risk_override={"breaker_drawdown": 9.9}),
        # market impact grows with order size, so a bigger account earns less per unit
        variant("Account 10x larger", run_cfg=dict(cfg, initial_capital=10 * float(cfg["initial_capital"]))),
        variant("Account 100x larger", run_cfg=dict(cfg, initial_capital=100 * float(cfg["initial_capital"]))),
    ]
    cash_yield = float(cfg.get("cash_yield", 0.0))
    if cash_yield > 0:
        stress.append(variant("Idle-cash interest removed", cash_yield=0.0))
    else:
        stress.append(variant("What-if: idle cash earns 3% a year (not arranged by the bot)", cash_yield=0.03))
    no_stop = dict(params, trail_stop=0.0)
    m_ns = compute_metrics(run_method(panel, no_stop, cfg, signals=signals, record=False).equity)
    stress.append({"label": "Trailing stops switched off", "cagr": m_ns["cagr"], "max_drawdown": m_ns["max_drawdown"], "sharpe": m_ns["sharpe"]})
    by_label = {s["label"]: s for s in stress}
    halted_run = run_method(panel, params, cfg, signals=signals, record=False, enforce_halt=True)

    # ---- overfitting / parameter stability ----------------------------------
    names, combos = grid["names"], grid["combos"]
    raw_full = np.array([objective(r) for r in grid["returns"]])
    cur_key = tuple(_hashable(params[k]) for k in names)
    in_grid = cur_key in combos
    cur_i = combos.index(cur_key) if in_grid else fitted["best"]
    near = _neighbours(names, combos, cfg["grid"])[cur_i]
    neighbour_ratio = _ratio(float(np.mean(raw_full[near])), float(raw_full[cur_i])) if near else 1.0
    worst_neighbour_ratio = _ratio(float(np.min(raw_full[near])), float(raw_full[cur_i])) if near else 1.0
    grid_p10_ratio = _ratio(float(np.percentile(raw_full, 10)), float(np.max(raw_full)))
    grid_positive = float((np.prod(1.0 + grid["returns"], axis=1) > 1.0).mean())
    folds = wf["folds"]
    mean_train_obj = float(np.mean([f["train_objective"] for f in folds]))
    oos_obj = objective(oos_r)
    oos_is_ratio = _ratio(oos_obj, mean_train_obj)
    selection_pct = float(np.mean([f["test_percentile"] for f in folds]))
    losing_folds = [f for f in folds if f["test_return"] < 0]
    stability = {
        "oos_objective": oos_obj, "mean_train_objective": mean_train_obj, "oos_vs_train": oos_is_ratio,
        "neighbour_ratio": neighbour_ratio, "worst_neighbour_ratio": worst_neighbour_ratio,
        "grid_p10_vs_best": grid_p10_ratio, "grid_share_profitable": grid_positive,
        "selection_percentile": selection_pct, "folds": len(folds), "losing_folds": len(losing_folds),
    }

    # ---- luck / concentration -----------------------------------------------
    log_r = np.log1p(oos_r)
    total_log = float(log_r.sum())
    top10_share = _ratio(float(np.sort(log_r)[-10:].sum()), total_log)
    months = monthly_returns(oos_eq)
    without_best3 = float(np.prod(1.0 + months.sort_values().iloc[:-3]) ** (12.0 / max(len(months) - 3, 1)) - 1.0) if len(months) > 6 else 0.0
    years = yearly_returns(oos_eq)
    year_log = np.log1p(years)
    best_year_share = _ratio(float(year_log.max()), float(year_log[year_log > 0].sum()))
    neg_years = [int(y) for y in years.index[years < 0]]
    half = len(oos_eq) // 2
    first_half, second_half = compute_metrics(oos_eq.iloc[:half]), compute_metrics(oos_eq.iloc[half:])
    last_365 = float(oos_eq.iloc[-1] / oos_eq.iloc[-366] - 1.0) if len(oos_eq) > 366 else float("nan")
    last_730 = float(oos_eq.iloc[-1] / oos_eq.iloc[-731] - 1.0) if len(oos_eq) > 731 else float("nan")
    coin_pnl = trades.groupby("coin")["pnl"].sum().sort_values(ascending=False) if len(trades) else pd.Series(dtype=float)
    gains = coin_pnl[coin_pnl > 0]
    top_coin_share = _ratio(float(gains.max()), float(gains.sum())) if len(gains) else 0.0
    net_pnl = float(trades["pnl"].sum()) if len(trades) else 0.0
    top5_trade_share = _ratio(float(trades["pnl"].nlargest(5).sum()), net_pnl) if net_pnl > 0 else 1.0
    concentration = {
        "top10_days_share": top10_share, "cagr_without_best_3_months": without_best3,
        "best_year_share": best_year_share, "negative_years": neg_years,
        "top_coin_share": top_coin_share, "top_coin": str(gains.idxmax()) if len(gains) else "",
        "top5_trades_share": top5_trade_share,
        "first_half_sharpe": first_half["sharpe"], "second_half_sharpe": second_half["sharpe"],
        "first_half_cagr": first_half["cagr"], "second_half_cagr": second_half["cagr"],
        "last_365d_return": last_365, "last_730d_return": last_730,
    }

    mc = monte_carlo(oos_r, risk["halt_drawdown"])
    power = signal_power(p0, signals[0] if is_books(panel) else signals, warmup)
    quality = data_quality(p0)
    fingerprint = research.method_fingerprint(cfg)
    trials = research.trial_count(cfg, fingerprint)
    deflated = deflated_sharpe(oos_r[1:], trials["total"])
    holdout = holdout_check(oos_eq, fingerprint)
    seen = oos_eq.loc[:pd.Timestamp(holdout["holdout_start"])] if holdout.get("valid") else oos_eq
    drift = live_drift(panel, params, cfg, seen.pct_change().dropna().to_numpy())
    if verbose:
        print("Injecting crashes to test the circuit breaker and stops...")
    crash = crash_scenarios(panel, params, cfg, full_res.weights)
    if verbose:
        print("Re-running walk-forward on the other coin universe (survivorship check)...")
    alt_universe = universe_comparison(cfg, oos_eq.index[0])
    mode = cfg.get("universe_mode", "fixed")
    if alt_universe is None:
        survivor_ratio = None
    elif mode == "fixed":
        survivor_ratio = _ratio(alt_universe["cagr"], oos["cagr"])
    else:
        survivor_ratio = 1.0  # already tested on a survivorship-free universe

    # ---- scores ---------------------------------------------------------------
    delay_ratio = _ratio(by_label["Orders filled one day late"]["cagr"], full["cagr"])
    cost2_ratio = _ratio(by_label["Trading costs x2"]["cagr"], full["cagr"])
    half_ratio = _ratio(second_half["sharpe"], first_half["sharpe"]) if first_half["sharpe"] > 0 else 0.0
    pos_years = float((years > 0).mean()) if len(years) else 0.0
    scores = {
        "growth": _lin(oos["cagr"], 0.0, 0.25),
        "steadiness": float(np.mean([
            _lin(oos["positive_active_months"], 0.40, 0.70),
            _lin(oos["trend_r2"], 0.50, 0.95),
            _lin(oos["longest_underwater_days"], 730, 120),
            _lin(oos["ulcer_index"], 0.12, 0.02),
            _lin(pos_years, 0.40, 1.0),
        ])),
        "risk_control": float(np.mean([
            _lin(oos["max_drawdown"], 0.35, 0.08),
            _lin(oos["worst_month"], -0.15, -0.03),
            _lin(mc.get("p_loss_1y", 1.0), 0.40, 0.05),
            0.0 if full_res.halt_dates else 100.0,
        ])),
        "robustness": float(np.mean([
            _lin(oos_is_ratio, 0.10, 0.80),
            _lin(neighbour_ratio, 0.50, 0.95),
            _lin(grid_p10_ratio, 0.20, 0.80),
            _lin(delay_ratio, 0.50, 0.95),
            _lin(cost2_ratio, 0.40, 0.90),
        ] + ([] if survivor_ratio is None else [_lin(survivor_ratio, 0.30, 0.90)]))),
        "luck_independence": float(np.mean([
            _lin(top10_share, 0.80, 0.25),
            _lin(top_coin_share, 0.60, 0.25),
            _lin(best_year_share, 0.70, 0.30),
            _lin(half_ratio, 0.0, 0.8),
        ])),
        # falls as more method variants are tried (research.trial_count)
        "overfitting": _lin(deflated["dsr"], 0.50, 0.95),
        "predictive_power": float(np.mean([
            _lin(power["ic_t_stat"], 0.0, 3.0),
            _lin(power["fwd_return_when_buyable"] - power["fwd_return_when_not"], 0.0, 0.01),
        ])),
    }
    overall = sum(scores[k] * w for k, w in WEIGHTS.items()) / sum(WEIGHTS.values())
    grade = "A" if overall >= 80 else "B" if overall >= 65 else "C" if overall >= 50 else "D" if overall >= 35 else "F"

    # ---- issues -----------------------------------------------------------------
    pct = lambda v: f"{v:.1%}"
    if model is None:
        issue("warning", "No fitted model", "Trading on built-in default parameters; nothing has been calibrated on history yet.", "Run `python -m cryptobot fit`.")
    else:
        fitted_params = fitted["model"]["params"]
        if any(_hashable(fitted_params[k]) != _hashable(params.get(k)) for k in fitted_params):
            issue("info", "Model is out of date", f"A fresh calibration would now choose {fitted_params}; the saved model uses {params}.", "Run `python -m cryptobot fit` (the trader also refits on its own schedule).")
    if cash_yield > 0:
        without = by_label["Idle-cash interest removed"]
        issue("warning", "Results include assumed interest on idle cash",
              f"All figures and scores assume {pct(cash_yield)} a year on unused cash. From trading alone, the current parameters grow {pct(without['cagr'])}/yr over the full history (with interest: {pct(full['cagr'])}/yr). The bot does not earn this interest itself.",
              "Keep cash_yield only if you really earn that rate on the idle balance; otherwise set it to 0.")
    if oos["cagr"] <= 0:
        issue("critical", "No out-of-sample profit", f"Walk-forward return was {pct(oos['cagr'])}/yr. The method has not made money on data it had not seen.", "Do not trade real money with this configuration.")
    elif oos["cagr"] < 0.05:
        issue("serious", "Out-of-sample growth is marginal", f"Walk-forward growth of {pct(oos['cagr'])}/yr is close to what cash or a savings account earns.", "Raise risk.target_vol only if the drawdown numbers leave room; otherwise the edge is too thin.")
    if full_res.halt_dates:
        issue("critical", "Hard loss limit would have been hit", f"Equity breached the halt limit on {len(full_res.halt_dates)} day(s), first on {full_res.halt_dates[0].date()}. Live, the bot would have sold everything and stopped (enforced-halt run ends at {halted_run.equity.iloc[-1]:,.0f}).", "Lower risk.target_vol or tighten risk.breaker_drawdown.")
    if oos["max_drawdown"] > 0.20:
        issue("serious", "Deep drawdown", f"Worst out-of-sample peak-to-trough loss was {pct(oos['max_drawdown'])}.", "Lower risk.target_vol or risk.max_exposure.")
    if oos["longest_underwater_days"] > 365:
        issue("serious" if oos["longest_underwater_days"] > 540 else "warning", "Long stretch without a new high",
              f"The out-of-sample curve went {oos['longest_underwater_days']} days without making a new high. Growth is not steady through sideways/bear markets - the strategy mostly waits in cash.",
              "Expect multi-year flat periods; this is inherent to long-only trend following.")
    if np.isfinite(last_730) and last_730 <= 0.02:
        issue("serious", "No growth in the last two years", f"Out-of-sample return over the last 730 days was {pct(last_730)} (last 365 days: {pct(last_365)}).", "The edge may have faded. Keep in paper mode until recent performance recovers.")
    if first_half["sharpe"] > 0 and half_ratio < 0.5:
        issue("serious", "Edge has weakened over time", f"Sharpe ratio fell from {first_half['sharpe']:.2f} in the first half of the test period to {second_half['sharpe']:.2f} in the second ({pct(first_half['cagr'])}/yr vs {pct(second_half['cagr'])}/yr).", "Treat long-run averages as optimistic; size positions for the recent, weaker numbers.")
    if oos_is_ratio < 0.5:
        issue("serious" if oos_is_ratio < 0.25 else "warning", "Results degrade out of sample", f"Out-of-sample objective is {oos_obj:.2f} versus {mean_train_obj:.2f} on the data used for fitting ({pct(oos_is_ratio)} retained). Fitted numbers overstate what to expect.", "Shrink the parameter grid or lengthen the training window.")
    if selection_pct < 0.5:
        issue("warning", "Calibration is not adding value", f"On unseen data the chosen parameters ranked on average at the {selection_pct:.0%} percentile of all {len(combos)} combinations - no better than picking at random.", "The result comes from the rule family, not the tuning. Consider fixing parameters at mid-grid values instead of refitting.")
    if neighbour_ratio < 0.75:
        issue("warning", "Parameters sit on a narrow peak", f"Neighbouring settings score {pct(neighbour_ratio)} of the chosen one on average (worst: {pct(worst_neighbour_ratio)}).", "Prefer a setting whose neighbours perform similarly.")
    if grid_positive < 0.9:
        issue("warning", "Some parameter settings lose money", f"Only {pct(grid_positive)} of tested combinations were profitable over the full history.", "The rule family is sensitive to tuning; narrow the grid around stable regions.")
    if delay_ratio < 0.7:
        issue("warning", "Sensitive to execution timing", f"Filling orders one day late cuts growth from {pct(full['cagr'])} to {pct(by_label['Orders filled one day late']['cagr'])}/yr.", "Keep the bot running continuously so orders go out right after the daily close.")
    if cost2_ratio < 0.6:
        issue("warning", "Sensitive to trading costs", f"Doubling fees and slippage cuts growth from {pct(full['cagr'])} to {pct(by_label['Trading costs x2']['cagr'])}/yr.", "Widen risk.rebalance_band or use a lower-fee venue.")
    if top10_share > 0.5:
        issue("serious" if top10_share > 0.8 else "warning", "Profit depends on a handful of days", f"The 10 best days produced {pct(top10_share)} of all out-of-sample growth; without the best 3 months growth would be {pct(without_best3)}/yr.", "This is the 'lucky burst' pattern: missing a few days (downtime, outage) changes the result materially.")
    if best_year_share > 0.5 and len(years) >= 4:
        issue("warning", "One year carries the result", f"{int(year_log.idxmax())} produced {pct(best_year_share)} of all positive yearly growth.", "Judge the strategy on its ordinary years, not its best one.")
    if neg_years:
        issue("info" if len(neg_years) <= 1 else "warning", "Losing calendar years", "Out-of-sample losses in: " + ", ".join(f"{y} ({pct(years[y])})" for y in neg_years) + ".", "")
    if top_coin_share > 0.4:
        issue("warning", "Gains concentrated in one coin", f"{concentration['top_coin']} produced {pct(top_coin_share)} of all winning-coin profit.", "Widen the universe or lower risk.max_weight.")
    if top5_trade_share > 0.6:
        issue("warning", "A few trades make the profit", f"The 5 best trades account for {pct(top5_trade_share)} of net profit across {tstats['n_trades']} trades.", "")
    if oos["t_stat"] < 2.0 and deflated["dsr"] >= 0.95:
        issue("serious" if oos["t_stat"] < 1.0 else "warning", "Result is not statistically convincing", f"t-statistic of daily out-of-sample returns is {oos['t_stat']:.2f} (below 2 is hard to tell apart from luck).", "Collect more history or paper-trade longer before committing capital.")
    if mc and mc["p_loss_1y"] > 0.25:
        issue("warning", "Meaningful chance of a losing year", f"Resampled history gives a {pct(mc['p_loss_1y'])} chance of ending a 12-month period down (5th-percentile outcome {pct(mc['p5_return_1y'])}).", "A losing year is normal for this method; plan for it.")
    if mc and mc["p_halt_1y"] > 0.02:
        issue("warning", "Hard halt is reachable", f"Resampled history hits the {pct(risk['halt_drawdown'])} halt limit in {pct(mc['p_halt_1y'])} of simulated years.", "Lower risk.target_vol.")
    if power["ic_t_stat"] < 2.0:
        issue("warning" if power["ic_t_stat"] > 0 else "serious", "Coin ranking has weak predictive power", f"Rank correlation between score and next-{power['horizon_days']}-day return is {power['mean_ic']:.3f} (t = {power['ic_t_stat']:.2f}). Picking which coin to hold adds little; most of the benefit comes from when to be invested.", "Consider holding a broader equal-risk basket when the market filter is on.")
    if power["fwd_return_when_buyable"] <= power["fwd_return_when_not"]:
        issue("serious", "Buy filter does not separate good from bad periods", f"Average next-week return when a coin is buyable ({pct(power['fwd_return_when_buyable'])}) is not higher than when it is not ({pct(power['fwd_return_when_not'])}).", "Revisit the trend and regime rules.")
    b_off = by_label["Circuit breaker switched off"]
    if b_off["cagr"] > full["cagr"] * 1.1 and b_off["max_drawdown"] <= full["max_drawdown"] * 1.15:
        issue("info", "Circuit breaker costs more than it saves", f"Without it: {pct(b_off['cagr'])}/yr and {pct(b_off['max_drawdown'])} max drawdown, versus {pct(full['cagr'])}/yr and {pct(full['max_drawdown'])} with it.", "It is cheap insurance against conditions not seen in history; loosen risk.breaker_drawdown rather than removing it.")
    if float(exposure.mean()) < 0.25:
        issue("info", "Capital is mostly idle", f"On average only {pct(float(exposure.mean()))} of equity is invested (in the market {pct(float((exposure > 0.01).mean()))} of days). Returns are low relative to capital committed, by design.", "Idle cash could earn interest elsewhere; raise risk.target_vol only if you accept proportionally deeper drawdowns.")
    listed = p0["close"].notna().idxmax()
    if mode == "fixed" and alt_universe is None:
        issue("warning", "Survivorship bias not measured", f"The universe is {len(listed)} coins that are large today; coins that were large and later collapsed are not in the test, so results are flattered by an unknown amount.", "Run `python -m cryptobot universe` once; the audit then measures the bias.")
    elif mode == "fixed":
        gap = oos["cagr"] - alt_universe["cagr"]
        sev = "serious" if survivor_ratio < 0.5 else "warning" if survivor_ratio < 0.8 else "info"
        issue(sev, "Survivorship bias in the coin list",
              f"Choosing coins day by day from what was most traded at the time ({alt_universe['coins']} candidates, delisted ones included) gives {pct(alt_universe['cagr'])}/yr walk-forward (Sharpe {alt_universe['sharpe']:.2f}, worst drawdown {pct(alt_universe['max_drawdown'])}) versus {pct(oos['cagr'])}/yr for today's fixed list. Hindsight in the list is worth about {pct(gap)}/yr.",
              'Expect live results closer to the point-in-time figure. Set universe_mode to "dynamic" to trade and audit that universe.')
    if deflated["dsr"] < 0.95:
        issue("serious" if deflated["dsr"] < 0.8 else "warning", "Not significant after counting all attempts",
              f"{trials['total']} method variants have been tried ({trials['prior']} before the log began, {trials['logged']} logged). The best of that many would show a Sharpe ratio of about {deflated['sharpe_bar']:.2f} by luck alone; the walk-forward Sharpe of {oos['sharpe']:.2f} clears it with probability {pct(deflated['dsr'])} (95% wanted).",
              "Stop adding variants; let the frozen holdout and paper trading decide.")
    if not holdout["frozen"]:
        issue("warning", "No unseen data left", "Every past day has been looked at while designing the method, so the walk-forward figures are no longer a clean test.", "When the design is final, run `python -m cryptobot freeze`; results after that date are an honest test as long as the method is not changed.")
    elif not holdout["valid"]:
        issue("serious", "Method changed after the freeze", f"The method was frozen on {holdout['frozen_at'][:10]} but its code or settings have changed since, so the period after {holdout['holdout_start']} has been used for design and is no longer unseen.", "Undo the change, or accept it and run `python -m cryptobot freeze` again to restart the holdout.")
    elif holdout.get("days", 0) >= 30 and holdout.get("percentile", 1.0) < 0.05:
        issue("serious", "Unseen period falls short of history", f"Since the freeze ({holdout['days']} days) the method returned {pct(holdout['return'])}; history says 95% of such periods do better than {pct(holdout['expected_p5'])}.", "The edge may be gone. Keep it in paper mode.")
    crash_by = {(r["shape"], r["label"]): r["avg_loss"] for r in crash["rows"]}
    if crash_by:
        on, off = crash_by[("slow", "All protections on")], crash_by[("slow", "All off (breaker, stop and hard halt)")]
        one_on, one_off = crash_by[("single", "All protections on")], crash_by[("single", "All off (breaker, stop and hard halt)")]
        gap = crash_by[("gap", "All protections on")]
        saved = max(off - on, one_off - one_on)
        issue("info", "Breaker and stops are backup only" if saved < 0.01 else "Crash losses are mostly limited by the trend rules",
              f"In injected crashes the trend and market filters sell before the breaker or stop fire. Market-wide slide of 39% over 6 days: {pct(on)} loss with every protection, {pct(off)} with none. Same slide in the largest holding only: {pct(one_on)} vs {pct(one_off)}. A one-day 35% gap costs {pct(gap)} either way: nothing acts within a day.",
              "Keep them as backup: they cost nothing in history, and live the loss limits are also checked every poll, which a daily backtest cannot show. The gap case is what limits how much to invest.")
    issue("info", "History covers few independent market cycles", f"{full['years']:.1f} years of data contain only a handful of bull/bear cycles; all statistics here rest on that small sample.", "")
    if quality:
        coins_hit = sorted({q["coin"] for q in quality})
        if len(coins_hit) <= 8:
            detail = "; ".join(f"{q['coin']}: {q['problem']}" for q in quality) + "."
        else:
            kinds = {"daily move": "daily moves over 60%", "missing day": "missing days", "zero volume": "zero-volume days"}
            parts = [f"{len({q['coin'] for q in quality if key in q['problem']})} coins with {label}" for key, label in kinds.items()
                     if any(key in q["problem"] for q in quality)]
            detail = f"{len(coins_hit)} of {p0['close'].shape[1]} coins: " + ", ".join(parts) + ". The full list is in analysis.json under data_quality."
        issue("info", "Unusual candles in the price history", detail, "Extreme days are usually real in crypto, but a bad tick would distort the backtest - worth a glance.")
    if drift and drift.get("enough"):
        gap = drift["live_return"] - drift["backtest_return"]
        if abs(gap) > 0.03:
            issue("serious", "Running bot diverges from backtest", f"Over {drift['days']} days the {drift['mode']} account returned {pct(drift['live_return'])} but the backtest for the same days says {pct(drift['backtest_return'])}.", "Check logs for missed runs, rejected orders, or worse fills than assumed in costs.")
        if drift["days"] >= 30 and drift.get("percentile", 1.0) < 0.05:
            issue("serious", "Running bot is below what history predicts", f"The {drift['mode']} account returned {pct(drift['live_return'])} in {drift['days']} days; history says 95% of such periods do better than {pct(drift['expected_p5'])}.", "The edge may have faded. Do not add capital.")
    issues.sort(key=lambda i: SEVERITY_ORDER[i["severity"]])

    result = {
        "generated_for_data_through": str(p0["close"].index[-1].date()),
        "tranches": sorted(panel) if is_books(panel) else [0],
        "params": params,
        "cash_yield": cash_yield,
        "model_fitted_at": model.get("fitted_at") if model else None,
        "overall_score": overall, "grade": grade, "scores": scores, "score_weights": WEIGHTS,
        "issues": issues,
        "out_of_sample": oos, "full_history": full, "benchmarks": bench,
        "trade_stats": tstats,
        "costs": {"fees_paid": full_res.fees, "orders": full_res.n_orders, "breaker_trips": full_res.breaker_trips,
                  "turnover_per_year": _ratio(full_res.traded_value / full["years"], float(full_res.equity.mean()))},
        "exposure": {"average": float(exposure.mean()), "share_of_days_invested": float((exposure > 0.01).mean()), "max": float(exposure.max())},
        "stress_tests": stress, "stability": stability, "concentration": concentration,
        "monte_carlo": mc, "signal_power": power, "live_drift": drift,
        "research": {"fingerprint": fingerprint, "trials": trials, "deflated_sharpe": deflated, "holdout": holdout},
        "crash_tests": crash,
        "data_quality": quality,
        "universe_mode": mode,
        "universe_comparison": None if alt_universe is None else {k: v for k, v in alt_universe.items() if k != "equity"},
        "walk_forward_folds": folds,
        "yearly_returns": {int(y): float(v) for y, v in years.items()},
        "yearly_returns_btc": {int(y): float(v) for y, v in yearly_returns(btc_oos).items()},
        "coin_pnl": {c: float(v) for c, v in coin_pnl.items()},
        "universe_listed": {c: str(d.date()) for c, d in listed.items()},
    }
    series = {
        "oos_equity": oos_eq, "full_equity": full_res.equity, "btc_equity": btc_eq,
        "oos_drawdown": drawdown(oos_eq), "btc_drawdown": drawdown(btc_oos),
        "monthly": months, "exposure": exposure,
    }
    if alt_universe is not None:
        series["alt_universe_equity"] = alt_universe["equity"]
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    write_json_atomic(REPORT_DIR / "analysis.json", result)
    research.record_trial(fingerprint, cfg, {
        "data_through": result["generated_for_data_through"], "params": params, "score": round(overall, 1),
        "oos_cagr": round(oos["cagr"], 4), "oos_sharpe": round(oos["sharpe"], 3),
        "oos_max_drawdown": round(oos["max_drawdown"], 4), "deflated_sharpe": round(deflated["dsr"], 3)})
    return {"result": result, "series": series}


def print_summary(result: dict) -> None:
    o, f, b = result["out_of_sample"], result["full_history"], result["benchmarks"]["btc_oos"]
    line = "-" * 78
    print(line)
    print(f"METHOD SCORE: {result['overall_score']:.0f}/100  (grade {result['grade']})    parameters: {result['params']}")
    print(line)
    for k, w in result["score_weights"].items():
        s = result["scores"][k]
        print(f"  {k.replace('_', ' '):<20} {s:5.0f}  {'#' * int(round(s / 5)):<20}  weight {w}%")
    print(line)
    print(f"{'':<26}{'walk-forward (honest)':>26}{'current params, full':>26}")
    rows = [("period", f"{o['start']} -> {o['end']}", f"{f['start']} -> {f['end']}"),
            ("growth per year", f"{o['cagr']:.1%}", f"{f['cagr']:.1%}"),
            ("worst drawdown", f"{o['max_drawdown']:.1%}", f"{f['max_drawdown']:.1%}"),
            ("Sharpe ratio", f"{o['sharpe']:.2f}", f"{f['sharpe']:.2f}"),
            ("winning months (active)", f"{o['positive_active_months']:.0%}", f"{f['positive_active_months']:.0%}"),
            ("longest time under water", f"{o['longest_underwater_days']} days", f"{f['longest_underwater_days']} days"),
            ("worst month", f"{o['worst_month']:.1%}", f"{f['worst_month']:.1%}")]
    for name, a, c in rows:
        print(f"  {name:<24}{a:>26}{c:>26}")
    print(f"  BTC buy & hold over the same walk-forward period: {b['cagr']:.1%}/yr, worst drawdown {b['max_drawdown']:.1%}")
    print(line)
    print(f"ISSUES FOUND ({len(result['issues'])})")
    for i in result["issues"]:
        print(f"  [{i['severity'].upper():<8}] {i['title']}: {i['detail']}")
        if i["suggestion"]:
            print(f"{'':13}-> {i['suggestion']}")
    print(line)

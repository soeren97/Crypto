"""Experiment: raise the volatility budget risk.target_vol (declared in target-vol.md).

Config-only: every variant changes risk.target_vol (and one also risk.breaker_drawdown); no file in
cryptobot/ is edited. Helpers that need more than the public functions (orders captured with the hard
halt enforced, the walk-forward with the halt enforced, sizing diagnostics) wrap the unchanged code
from outside, as tax.backtest_with_fills does.

    python research/experiments/target_vol.py check     # reproduce the baseline (no variant run)
    python research/experiments/target_vol.py run       # all declared variants -> target-vol.json

The six-hour robustness rows need cryptobot/tranches.py from the experiment/tranches branch in the
working tree (`git checkout experiment/tranches -- cryptobot/tranches.py`; not committed here).
Never writes model.json, research/trials.jsonl, research/freeze.json or state/.
"""
from __future__ import annotations

import copy
import importlib
import json
import math
import sys
import time
from functools import partial
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
MAIN = Path(r"C:\Code\Misc\Crypto")
sys.path.insert(0, str(MAIN / "research" / "experiments"))
import harness  # noqa: E402

h = harness.setup(ROOT)
strategy = importlib.import_module("cryptobot.strategy")
analysis = importlib.import_module("cryptobot.analysis")
tax = importlib.import_module("cryptobot.tax")
tax.DATA_DIR = harness.MAIN_DATA          # FX cache of the main checkout; load_fx(update=False) never downloads
OUT = Path(__file__).resolve().parent / "target-vol.json"

VARIANTS = [  # (key, target_vol, breaker_drawdown); the first is the baseline
    ("tv0.20", 0.20, 0.12),
    ("tv0.25", 0.25, 0.12),
    ("tv0.30", 0.30, 0.12),
    ("tv0.40", 0.40, 0.12),
    ("tv0.30_b0.18", 0.30, 0.18),
]
GAIN, LOSS = 0.37, 0.26
HOURS = [0, 4, 8, 12, 16, 20]
BAR_CUT = pd.Timestamp("2026-12-04 00:00")   # no 4-hour bar at or after this (holdout starts after 2026-12-03)


def r4(x):
    return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else round(float(x), 4)


def variant_cfg(tv: float, breaker: float) -> dict:
    cfg = h.cfg()
    cfg["risk"]["target_vol"] = tv
    cfg["risk"]["breaker_drawdown"] = breaker
    return cfg


# --- instrumented Engine: same decisions, plus sizing / breaker diagnostics --------------------
class Probe(strategy.Engine):
    """Calls the unchanged Engine.decide and records, per decision, whether max_weight or
    max_exposure bound, recomputing the sizing step for the coins it selected. The recomputed
    weights are checked against the Engine's output on every coin not held back by the band."""
    log: list = []
    last = None

    def decide(self, close, score, eligible, vol, cur_w, equity, enforce_halt=True, ret_window=None):
        trips0 = self.breaker_trips
        Probe.last = self
        tw, mask = super().decide(close, score, eligible, vol, cur_w, equity, enforce_halt, ret_window)
        rec = {"trip": self.breaker_trips > trips0, "halted": self.halted, "invested_target": float(tw.sum()),
               "w_bind": False, "x_bind": False, "pre_total": 0.0}
        sel = np.nonzero(tw > 0)[0]
        if len(sel):
            r = self.risk
            k = int(self.params["top_k"])
            strength = np.asarray(eligible, dtype=float)
            base = (r["target_vol"] / k) / vol[sel]
            if len(sel) > 1 and ret_window is not None and r.get("sizing", "correlation") == "correlation":
                corr = strategy.correlation(ret_window[:, sel])
                base = base * (len(sel) / math.sqrt(max(float(corr.sum()), 1e-12)))
                base = np.minimum(base, (r["target_vol"] / k) / vol[sel] * math.sqrt(len(sel)))
            capped = np.minimum(r["max_weight"], base) * strength[sel]
            total = float(capped.sum())
            scaled = capped * (r["max_exposure"] / total if total > r["max_exposure"] else 1.0)
            moved = mask[sel]                       # coins not held back by the rebalance band
            assert np.allclose(scaled[moved], tw[sel][moved], rtol=1e-9, atol=1e-12), "sizing recompute differs"
            rec["w_bind"] = bool((base >= r["max_weight"]).any())
            rec["x_bind"] = total > r["max_exposure"]
            rec["pre_total"] = total
        Probe.log.append(rec)
        return tw, mask


def run_probe(panel, params, cfg, **kw):
    """run_backtest with the Probe engine; returns (result, per-day diagnostics frame)."""
    Probe.log = []
    with mock.patch.object(h.backtest, "Engine", Probe):
        res = h.backtest.run_backtest(panel, params, cfg, record=True, **kw)
    diag = pd.DataFrame(Probe.log, index=res.equity.index)
    return res, diag


def risk_summary(res, diag) -> dict:
    eq = res.equity
    m = h.metrics.compute_metrics(eq)
    yr = h.metrics.yearly_returns(eq)
    inv = res.weights.sum(axis=1)
    invested = diag["invested_target"] > 0
    trips = [str(d.date()) for d in diag.index[diag["trip"]]]
    return {
        "final_equity": round(float(eq.iloc[-1]), 2), "orders": int(res.n_orders),
        "cagr": r4(m["cagr"]), "sharpe": r4(m["sharpe"]), "volatility": r4(m["volatility"]),
        "max_drawdown": r4(m["max_drawdown"]), "longest_underwater_days": int(m["longest_underwater_days"]),
        "cagr_per_dd": r4(m["cagr"] / m["max_drawdown"]) if m["max_drawdown"] > 0 else None,
        "worst_year": {"year": int(yr.idxmin()), "return": r4(yr.min())},
        "years": {int(k): r4(v) for k, v in yr.items()},
        "avg_invested_all_days": r4(inv.mean()),
        "avg_invested_when_invested": r4(inv[inv > 1e-6].mean()),
        "peak_invested": r4(inv.max()), "peak_invested_date": str(inv.idxmax().date()),
        "invested_days": int(invested.sum()),
        "max_weight_binds_share": r4(diag.loc[invested, "w_bind"].mean()),
        "max_exposure_binds_share": r4(diag.loc[invested, "x_bind"].mean()),
        "avg_target_before_exposure_cap": r4(diag.loc[invested, "pre_total"].mean()),
        "breaker_trips": int(res.breaker_trips), "breaker_trip_dates": trips,
        "halt_limit_days": len(res.halt_dates),
        "first_halt_limit_date": str(res.halt_dates[0].date()) if res.halt_dates else None,
        "halted": bool(diag["halted"].any()),
        "halt_reason": Probe.last.halt_reason or None,
        "first_halt_limit_reason": halt_reason(res),
    }


def halt_reason(res, capital: float = 10000.0, floor: float = 0.80):
    """Why the first hard-limit day breached: 'floor' (equity at or below 80% of the start) or 'drawdown'."""
    if not res.halt_dates:
        return None
    return "floor" if float(res.equity.loc[res.halt_dates[0]]) <= floor * capital else "drawdown"


def summ_plain(res) -> dict:
    m = h.metrics.compute_metrics(res.equity)
    return {"final_equity": round(float(res.equity.iloc[-1]), 2), "cagr": r4(m["cagr"]), "sharpe": r4(m["sharpe"]),
            "max_drawdown": r4(m["max_drawdown"]), "orders": int(res.n_orders), "breaker_trips": int(res.breaker_trips),
            "halt_limit_days": len(res.halt_dates),
            "first_halt_limit_date": str(res.halt_dates[0].date()) if res.halt_dates else None,
            "first_halt_limit_reason": halt_reason(res)}


# --- walk-forward with the hard halt enforced in every grid backtest ---------------------------
def folds(fit) -> list:
    return [(f["test_start"], f["params"]["top_k"], f["params"]["trail_stop"]) for f in fit["wf"]["folds"]]


def wf_enforced(panel, cfg) -> dict:
    """optimize.fit with enforce_halt=True in every grid backtest; records which combinations halted."""
    halts = []

    def run(*a, **k):
        res = h.backtest.run_backtest(*a, enforce_halt=True, **k)
        if res.halt_dates:
            p = a[1]
            halts.append({"top_k": p["top_k"], "trail_stop": p["trail_stop"], "date": str(res.halt_dates[0].date()),
                          "reason": halt_reason(res)})
        return res

    with mock.patch.object(h.optimize, "run_backtest", run):
        fit = h.optimize.fit(panel, copy.deepcopy(cfg), verbose=False, save=False, use_cache=False)
    return {"params": fit["model"]["params"], "walk_forward": h._summ(fit["wf"]["oos_equity"]),
            "folds": folds(fit), "halted_combinations": halts, "oos_equity": fit["wf"]["oos_equity"]}


# --- tax: cmd_tax's private-person path, orders captured with enforce_halt passed through ------
def backtest_with_fills(panel, params, cfg, enforce_halt: bool):
    bt = h.backtest
    real, rows = bt.rebalance, []

    def spy(*a, **k):
        out = real(*a, **k)
        caller = sys._getframe(1).f_locals
        day, coins = caller["dates"][caller["t"]], caller["coins"]
        rows.extend((day, coins[i], qty, px, paid) for i, qty, px, paid in out[2])
        return out

    with mock.patch.object(bt, "rebalance", spy):
        res = bt.run_backtest(panel, params, cfg, enforce_halt=enforce_halt)
    assert len(rows) == res.n_orders, f"captured {len(rows)} orders, backtest counted {res.n_orders}"
    return res, pd.DataFrame(rows, columns=["date", "coin", "qty", "price", "fee"])


def after_tax(panel, params, cfg, enforce_halt: bool) -> dict:
    res, fills = backtest_with_fills(panel, params, cfg, enforce_halt)
    eq = res.equity
    tcfg = copy.deepcopy(cfg["tax"])
    tcfg.update(entity="private", gain_rate=GAIN, loss_rate=LOSS, netting="runs")
    rules = tax.effective_rules(tcfg)
    fx = tax.load_fx(rules["currency"], start=str((eq.index[0] - pd.Timedelta(days=10)).date()), end=eq.index[-1],
                     update=False)
    last = panel["close"].ffill().iloc[-1].to_dict()
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    out = {"orders": len(fills), "years": round(years, 3),
           "before_tax_usd": r4(tax.cagr(eq.iloc[0], eq.iloc[-1], years))}
    for name, qa in (("usdt_as_crypto", True), ("usdt_as_money", False)):
        x = tax.after_tax(eq, fills, fx, dict(rules, quote_is_asset=qa), quote=cfg["data_quote"], final_prices=last)
        out["before_tax_dkk"] = r4(tax.cagr(x["start"], x["end_pre_tax"], years))
        out[name] = {"kept": r4(tax.cagr(x["start"], x["end_kept"], years)),
                     "sold_at_end": r4(tax.cagr(x["start"], x["end_liquidated"], years)),
                     "end_kept_dkk": round(x["end_kept"]), "end_liquidated_dkk": round(x["end_liquidated"])}
    return out


# --- injected crashes ----------------------------------------------------------------------------
def gap_at(panel, params, cfg, weights, dates) -> list:
    """35% one-day gap on every coin the day after each date, all protections on: loss from the day,
    drawdown from the all-time high, and whether the 25% halt or 80% floor fires within 60 days."""
    gap = []
    for d in pd.to_datetime(dates):
        shocked = analysis._shock(panel, d + pd.Timedelta(days=1), [0.65])
        res = h.backtest.run_backtest(shocked, params, cfg, record=False, enforce_halt=True)
        eq = res.equity
        win = eq.loc[d: d + pd.Timedelta(days=60)]
        hwm = float(eq.loc[:d].max())
        halts = [x for x in res.halt_dates if d <= x <= d + pd.Timedelta(days=60)]
        gap.append({"date": str(d.date()), "exposure": r4(weights.sum(axis=1).loc[d]),
                    "loss_from_day": r4(1 - win.min() / win.iloc[0]),
                    "drawdown_from_all_time_high": r4(1 - win.min() / hwm),
                    "halt_fired": bool(halts), "halt_date": str(halts[0].date()) if halts else None,
                    "halt_reason": ("floor" if float(eq.loc[halts[0]]) <= 8000 else "drawdown") if halts else None})
    return gap


def crashes(panel, params, cfg, weights, baseline_dates=None) -> dict:
    out = analysis.crash_scenarios(panel, params, cfg, weights)
    out["gap_detail"] = gap_at(panel, params, cfg, weights, out["dates"])
    if baseline_dates is not None:     # paired: the same three dates as the baseline
        out["gap_at_baseline_dates"] = gap_at(panel, params, cfg, weights, baseline_dates)
    return out


# --- six close hours at fixed params ------------------------------------------------------------
def hour_panels(cfg) -> tuple[dict, str]:
    tranches = importlib.import_module("cryptobot.tranches")
    daily = h.panel(cfg)
    bars = {}
    for col in daily["close"].columns:
        base = col.split("~")[0]
        if base in bars:
            continue
        b = tranches.load_bars(harness.MAIN_DATA / "intraday_4h", base)
        if b is not None:
            bars[base] = b.loc[b.index < BAR_CUT]
    newest = max(b.index[-1] for b in bars.values() if len(b)) + pd.Timedelta(hours=4)
    # last day label complete at every hour: label L closes at L + 1 day + 20h
    end = (newest - pd.Timedelta(days=1, hours=20)).floor("D")
    end = min(end, daily["close"].index[-1])
    panels = {hr: tranches.shifted_panel(daily, bars, hr, cfg, end=end) for hr in HOURS}
    return panels, str(end.date())


def hours_rows(panels, params, cfg) -> dict:
    rows = {}
    for hr, p in panels.items():
        res = h.backtest.run_backtest(p, params, cfg, record=False, enforce_halt=True)
        m = h.metrics.compute_metrics(res.equity)
        rows[hr] = {"cagr": r4(m["cagr"]), "sharpe": r4(m["sharpe"]), "max_drawdown": r4(m["max_drawdown"]),
                    "breaker_trips": int(res.breaker_trips), "halt_limit_days": len(res.halt_dates),
                    "orders": int(res.n_orders)}
    return rows


# --- main ---------------------------------------------------------------------------------------
def fixed_params() -> dict:
    params, model = h.config.active_params(h.cfg())
    assert model is not None and params["top_k"] == 5 and params["trail_stop"] == 0.2, params
    return params


def check() -> dict:
    cfg = h.cfg()
    panel = h.panel(cfg)
    params = fixed_params()
    print(f"panel {panel['close'].index[0].date()} -> {panel['close'].index[-1].date()}, {panel['close'].shape[1]} coins")
    res = h.backtest.run_backtest(panel, params, cfg)
    print(f"full history, fixed params: final {res.equity.iloc[-1]:,.2f}, orders {res.n_orders}")
    ev = h.evaluate(cfg, "baseline check", stress=False)
    t = after_tax(panel, params, cfg, enforce_halt=False)
    print("after tax:", json.dumps(t))
    ok = (abs(res.equity.iloc[-1] - 37574.29) < 0.01 and res.n_orders == 2136
          and abs(ev["walk_forward"]["cagr"] - 0.1816) < 6e-4 and abs(ev["walk_forward"]["sharpe"] - 1.394) < 6e-4)
    print("BASELINE REPRODUCED" if ok else "BASELINE MISMATCH")
    return {"final_equity": round(float(res.equity.iloc[-1]), 2), "orders": res.n_orders,
            "walk_forward": ev["walk_forward"], "after_tax": t, "ok": ok}


def run(variants=VARIANTS, out_path=OUT) -> None:
    params = fixed_params()
    hp, hours_end = hour_panels(h.cfg())
    # control: h = 0 rebuilt from 4h bars equals the 1d panel on the same window
    base_cfg = h.cfg()
    d1 = {k: v.loc[:hours_end] for k, v in h.panel(base_cfg).items()}
    c_1d = h.backtest.run_backtest(d1, params, base_cfg, record=False)
    c_4h = h.backtest.run_backtest(hp[0], params, base_cfg, record=False)
    hours_control = {"end": hours_end, "final_1d": round(float(c_1d.equity.iloc[-1]), 2), "orders_1d": c_1d.n_orders,
                     "final_h0_from_4h": round(float(c_4h.equity.iloc[-1]), 2), "orders_h0_from_4h": c_4h.n_orders,
                     "cagr_1d": r4(h.metrics.compute_metrics(c_1d.equity)["cagr"])}
    print("hours control:", hours_control, flush=True)
    assert c_1d.n_orders == c_4h.n_orders and abs(c_1d.equity.iloc[-1] - c_4h.equity.iloc[-1]) < 0.01, \
        "h = 0 rebuilt from 4h bars does not match the daily panel: hour rows not valid"

    results = {"declared_in": "research/experiments/target-vol.md", "fixed_params": params,
               "hours_control": hours_control, "variants": []}
    base_dates = None
    for key, tv, brk in variants:
        t0 = time.time()
        cfg = variant_cfg(tv, brk)
        panel = h.panel(cfg)
        print(f"\n=== {key}: target_vol {tv}, breaker {brk} ===", flush=True)
        ev = h.evaluate(cfg, key)                                   # walk-forward (halt not enforced), fitted-param stress
        ev_halt = wf_enforced(panel, cfg)
        wf_eq_r = None
        # walk-forward daily returns for the Monte Carlo (the analyze path: fit's WF, halt not enforced)
        fit_free = h.optimize.fit(panel, copy.deepcopy(cfg), verbose=False, save=False, use_cache=False)
        fit_eq = fit_free["wf"]["oos_equity"]
        wf_eq_r = fit_eq.pct_change().fillna(0.0).to_numpy()
        eq_enf = ev_halt.pop("oos_equity")
        ev_halt["identical_to_not_enforced"] = bool(np.allclose(eq_enf.to_numpy(), fit_eq.to_numpy(), rtol=1e-12))
        ev["folds"] = folds(fit_free)
        mc = analysis.monte_carlo(wf_eq_r, cfg["risk"]["halt_drawdown"])
        full_free, diag_free = run_probe(panel, params, cfg, enforce_halt=False)
        full_halt, diag_halt = run_probe(panel, params, cfg, enforce_halt=True)
        stress = {}
        for name, kw in (("2x_costs", {"cost_mult": 2.0}), ("delay_1d", {"exec_delay": 1})):
            for enf in (False, True):
                r = h.backtest.run_backtest(panel, params, cfg, record=False, enforce_halt=enf, **kw)
                stress[f"{name}{'_halt' if enf else ''}"] = summ_plain(r)
        crash = crashes(panel, params, cfg, full_free.weights, base_dates)
        if base_dates is None:
            base_dates = crash["dates"]
        taxed = {"halt_enforced": after_tax(panel, params, cfg, True), "halt_not_enforced": after_tax(panel, params, cfg, False)}
        hours = hours_rows(hp, params, cfg)
        out = {"key": key, "target_vol": tv, "breaker_drawdown": brk, "harness": ev, "wf_halt_enforced": ev_halt,
               "monte_carlo": {k: r4(v) for k, v in mc.items()},
               "fixed_full_halt_not_enforced": risk_summary(full_free, diag_free),
               "fixed_full_halt_enforced": risk_summary(full_halt, diag_halt),
               "fixed_stress": stress, "crash": crash, "after_tax": taxed, "hours": hours,
               "seconds": round(time.time() - t0, 1)}
        results["variants"].append(out)
        f = out["fixed_full_halt_enforced"]
        print(f"[{key}] fixed: cagr {f['cagr']:.1%} dd {f['max_drawdown']:.1%} sharpe {f['sharpe']:.2f} "
              f"avg inv {f['avg_invested_when_invested']:.0%} peak {f['peak_invested']:.0%} "
              f"w-bind {f['max_weight_binds_share']:.0%} x-bind {f['max_exposure_binds_share']:.0%} "
              f"trips {f['breaker_trips']} halt {f['halted']} | gap {[g['loss_from_day'] for g in crash['gap_detail']]} "
              f"| P(halt 1y) {mc['p_halt_1y']:.1%} | tax37 {taxed['halt_enforced']['usdt_as_crypto']} "
              f"{taxed['halt_enforced']['usdt_as_money']} ({out['seconds']}s)", flush=True)
        out_path.write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")

    # paired differences by hour, variant - baseline
    base = results["variants"][0]["hours"]
    for v in results["variants"][1:]:
        d = {hr: {m: r4(v["hours"][hr][m] - base[hr][m]) for m in ("cagr", "max_drawdown", "breaker_trips", "sharpe")}
             for hr in base}
        v["hours_vs_baseline"] = {
            "by_hour": d,
            "cagr_higher": sum(x["cagr"] > 0 for x in d.values()),
            "max_dd_higher": sum(x["max_drawdown"] > 0 for x in d.values()),
            "trips_more": sum(x["breaker_trips"] > 0 for x in d.values()),
            "sharpe_higher": sum(x["sharpe"] > 0 for x in d.values()),
        }
    out_path.write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")
    print(f"\nwrote {out_path}")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "check"
    if mode == "check":
        print(json.dumps(check(), indent=2, default=str))
    elif mode == "run":
        run()
    elif mode == "smoke":       # baseline only, full pipeline (no variant), to a scratch file
        run(VARIANTS[:1], Path(sys.argv[2]))
    elif mode == "wf1202":      # walk-forward with the panel cut at 2026-12-02 (the README's end)
        cfg = h.cfg()
        p = {k: v.loc[:"2026-12-02"] for k, v in h.panel(cfg).items()}
        print(h.evaluate(cfg, "baseline to 2026-12-02", panel=p, stress=False)["walk_forward"])

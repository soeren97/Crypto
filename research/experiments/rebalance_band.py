"""Rebalance band experiment: fewer resize orders, judged after Danish tax at 37%.

Reproduces research/experiments/rebalance-band.json.

    python research/experiments/rebalance_band.py repro   # baseline only (reproduction check), no file written
    python research/experiments/rebalance_band.py all     # baseline + the 4 declared variants -> rebalance-band.json

Config-only experiment: each variant sets cfg["risk"]["rebalance_band"]; nothing in cryptobot/ changes
except cryptobot/tranches.py, copied unchanged from branch experiment/tranches for the six-hour runs.
Harness imported from the MAIN checkout; market data and cached ECB rates from the main checkout's data/.
Never writes model.json, trials.jsonl, freeze.json, state/ or reports/.
"""
from __future__ import annotations

import copy
import importlib
import json
import sys
import time
from pathlib import Path

MAIN = Path(r"C:\Code\Misc\Crypto")
sys.path.insert(0, str(MAIN / "research" / "experiments"))
import harness  # noqa: E402

assert Path(harness.__file__).resolve().parent == (MAIN / "research" / "experiments").resolve(), harness.__file__

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]          # the worktree this script lives in
OUT = Path(__file__).resolve().parent / "rebalance-band.json"

FIXED = {"top_k": 5, "trail_stop": 0.2}             # live parameters (model.json)
HUGE = 1e9                                          # band for "entry/exit only" (finite: inf * 0 would be NaN)
VARIANTS = [                                        # (label, rebalance_band, counted trial?)
    ("baseline 0.25", 0.25, False),
    ("band 0.35", 0.35, True),
    ("band 0.50", 0.50, True),
    ("band 0.75", 0.75, True),
    ("entry/exit only", HUGE, True),
]
GAIN_RATE = 0.37
HOURS = [0, 4, 8, 12, 16, 20]
HOURS_END = "2026-12-01"                            # last day label complete at all six hours (4h data ends 2026-12-03 12:00)
BAR_CUTOFF = pd.Timestamp("2026-12-04 00:00")      # no 4-hour bar opening at or after this enters a shifted panel

h = harness.setup(ROOT)
tax = importlib.import_module("cryptobot.tax")
tax.DATA_DIR = harness.MAIN_DATA                     # tax.py binds DATA_DIR at import; point it at the cached ECB rates
bt = h.backtest


def r4(x):
    return None if x is None or not np.isfinite(x) else round(float(x), 4)


def variant_cfg(band: float) -> dict:
    cfg = h.cfg()
    cfg["risk"]["rebalance_band"] = band
    return cfg


def fixed_params(cfg: dict) -> dict:
    return dict(cfg["params"], **FIXED)


def classify(fills: pd.DataFrame) -> dict:
    """Orders by kind, from running units per coin: entries (buy from zero), top-ups, trims (sell leaving
    a holding), full exits (sell to zero)."""
    units: dict[str, float] = {}
    n = {"entries": 0, "top_ups": 0, "trims": 0, "full_exits": 0}
    for row in fills.itertuples(index=False):
        prior = units.get(row.coin, 0.0)
        after = prior + row.qty
        if row.qty > 0:
            n["entries" if prior <= 1e-12 * max(row.qty, 1.0) else "top_ups"] += 1
        else:
            if abs(after) <= 1e-9 * max(prior, 1e-300):
                n["full_exits"] += 1
                after = 0.0
            else:
                n["trims"] += 1
        units[row.coin] = after
    n["buys"] = n["entries"] + n["top_ups"]
    n["sells"] = n["trims"] + n["full_exits"]
    return n


def tax_view(eq: pd.Series, fills: pd.DataFrame, panel: dict, cfg: dict, detail: bool = True) -> dict:
    """After-tax growth at 37%, private person, both USDT readings; netting 'runs' plus a 'none' diagnostic."""
    rules0 = tax.effective_rules(dict(copy.deepcopy(cfg["tax"]), entity="private", gain_rate=GAIN_RATE))
    assert rules0["loss_rate"] == 0.26 and rules0["netting"] == "runs", rules0
    fx = tax.load_fx(rules0["currency"], start=str((eq.index[0] - pd.Timedelta(days=10)).date()), end=eq.index[-1],
                     update=False)
    last = panel["close"].ffill().iloc[-1].to_dict()
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    quote = cfg["data_quote"]
    out = {}
    for qa in (True, False):
        key = "usdt_as_crypto" if qa else "usdt_as_money"
        res = {}
        for netting in ("runs", "none"):
            rules = dict(rules0, quote_is_asset=qa, netting=netting)
            x = tax.after_tax(eq, fills, fx, rules, quote=quote, final_prices=last)
            t = x["table"]
            r = {
                "cagr_kept": r4(tax.cagr(x["start"], x["end_kept"], years)),
                "cagr_sold_at_end": r4(tax.cagr(x["start"], x["end_liquidated"], years)),
                "end_kept_dkk": round(x["end_kept"], 2), "end_sold_dkk": round(x["end_liquidated"], 2),
                "tax_total_dkk": round(float(t["tax"].sum()) + x["liquidation_tax"], 2),
                "disposals_after_netting": int(t["disposals"].sum()),
            }
            if netting == "runs":
                r["cagr_pre_tax_dkk"] = r4(tax.cagr(x["start"], x["end_pre_tax"], years))
                d = x["ledger"].disposals()
                coin = d[d["asset"] != quote]
                usdt = d[d["asset"] == quote]
                r["ledger_rows"] = int(len(d))
                r["coin_sales"] = int(len(coin))
                r["usdt_sales"] = int(len(usdt))
                r["coin_sales_flagged_nettable"] = int(coin["nettable"].astype(bool).sum())
                r["rows_merged_by_runs"] = int(len(d) - t["disposals"].sum())
                r["gross_gains_dkk"] = {"coin": round(float(coin["gain"].clip(lower=0).sum()), 0),
                                        "usdt": round(float(usdt["gain"].clip(lower=0).sum()), 0)}
                r["gross_losses_dkk"] = {"coin": round(float(-coin["gain"].clip(upper=0).sum()), 0),
                                         "usdt": round(float(-usdt["gain"].clip(upper=0).sum()), 0)}
                if detail:
                    r["per_year"] = {int(y): {"disposals": int(v["disposals"]), "gains": round(float(v["gains"]), 0),
                                              "losses": round(float(v["losses"]), 0), "tax": round(float(v["tax"]), 0)}
                                     for y, v in t.iterrows()}
                    r["after_tax_curve_years"] = {int(k): r4(v) for k, v in h.metrics.yearly_returns(x["curve"]).items()}
            res[netting] = r
        res["runs_minus_none_cagr_sold"] = r4(res["runs"]["cagr_sold_at_end"] - res["none"]["cagr_sold_at_end"])
        out[key] = res
    return out


def exposure(res) -> dict:
    w = res.weights
    return {"max_single_weight": r4(w.max(axis=1).max()), "max_total_exposure": r4(w.sum(axis=1).max()),
            "avg_invested": r4(w.sum(axis=1).mean())}


def full_run(panel: dict, params: dict, cfg: dict, stress: bool = True, detail: bool = True) -> dict:
    res, fills = tax.backtest_with_fills(panel, params, cfg)
    d = {"params": {k: params[k] for k in ("top_k", "trail_stop")}, "metrics": h._summ(res.equity, res)}
    d["final_equity"] = round(float(res.equity.iloc[-1]), 2)
    d["breaker_trips"] = int(res.breaker_trips)
    d["holding_periods"] = int(len(res.trades))
    d["exposure"] = exposure(res)
    d["orders_by_kind"] = classify(fills)
    d["tax_37"] = tax_view(res.equity, fills, panel, cfg, detail=detail)
    if stress:
        c2 = bt.run_backtest(panel, params, cfg, record=False, cost_mult=2.0)
        d1 = bt.run_backtest(panel, params, cfg, record=False, exec_delay=1)
        d["full_2x_costs"] = h._summ(c2.equity, c2)
        d["full_delay_1d"] = h._summ(d1.equity, d1)
    return d


def brief(label: str, d: dict) -> None:
    m, k, t = d["metrics"], d["orders_by_kind"], d["tax_37"]
    print(f"  [{label}] final {d['final_equity']:,.2f} orders {m['orders']} cagr {m['cagr']:.2%} sharpe {m['sharpe']:.3f} "
          f"dd {m['max_drawdown']:.2%} | {k} | after-tax 37% sold-at-end crypto "
          f"{t['usdt_as_crypto']['runs']['cagr_sold_at_end']:.2%} (kept {t['usdt_as_crypto']['runs']['cagr_kept']:.2%}) "
          f"money {t['usdt_as_money']['runs']['cagr_sold_at_end']:.2%} (kept {t['usdt_as_money']['runs']['cagr_kept']:.2%})",
          flush=True)


def load_bars(daily: dict) -> dict:
    tr = importlib.import_module("cryptobot.tranches")
    bars, latest = {}, pd.Timestamp("1970-01-01")
    for coin in daily["close"].columns:
        base = coin.split("~")[0]
        if base in bars:
            continue
        b = tr.load_bars(harness.MAIN_DATA / "intraday_4h", base)
        if b is None:
            continue
        b = b[b.index < BAR_CUTOFF]                  # cut by timestamp, before any resampling
        assert (b.index < BAR_CUTOFF).all()
        bars[base] = b
        latest = max(latest, b.index[-1])
    print(f"[hours] 4h bars for {len(bars)} coins, newest bar opens {latest}", flush=True)
    return bars, str(latest)


def hours_runs(stage_variants) -> dict:
    tr = importlib.import_module("cryptobot.tranches")
    cfg0 = h.cfg()
    daily = h.panel(cfg0)
    bars, latest = load_bars(daily)
    out = {"end_day_label": HOURS_END, "bar_cutoff": str(BAR_CUTOFF), "newest_bar_open": latest, "hours": {}}
    # control: h = 0 rebuilt from 4h bars vs the exchange's daily candles cut to the same end
    daily_end = {k: v.loc[:HOURS_END] for k, v in daily.items()}
    p = fixed_params(cfg0)
    ctl_d = bt.run_backtest(daily_end, p, cfg0, record=False)
    for hour in HOURS:
        t0 = time.time()
        panel = tr.shifted_panel(daily, bars, hour, cfg0, end=HOURS_END)
        assert panel["close"].index[-1] == pd.Timestamp(HOURS_END)
        row = {}
        for label, band, _ in stage_variants:
            cfg = variant_cfg(band)
            res, fills = tax.backtest_with_fills(panel, fixed_params(cfg), cfg)
            if band == HUGE:
                k = classify(fills)
                assert k["top_ups"] == 0 and k["trims"] == 0 and k["entries"] > 0 and k["full_exits"] > 0, (hour, k)
            m = h.metrics.compute_metrics(res.equity)
            tv = tax_view(res.equity, fills, panel, cfg, detail=False)
            row[label] = {"cagr": r4(m["cagr"]), "sharpe": r4(m["sharpe"]), "max_drawdown": r4(m["max_drawdown"]),
                          "orders": int(res.n_orders), "final_equity": round(float(res.equity.iloc[-1]), 2),
                          "orders_by_kind": classify(fills),
                          "after_tax_37_sold": {"usdt_as_crypto": tv["usdt_as_crypto"]["runs"]["cagr_sold_at_end"],
                                                "usdt_as_money": tv["usdt_as_money"]["runs"]["cagr_sold_at_end"]}}
        if hour == 0:
            out["control_h0"] = {"daily_1d_final": round(float(ctl_d.equity.iloc[-1]), 2), "daily_1d_orders": int(ctl_d.n_orders),
                                 "shifted_h0_final": row[stage_variants[0][0]]["final_equity"],
                                 "shifted_h0_orders": row[stage_variants[0][0]]["orders"]}
            print(f"[hours] control h=0: {out['control_h0']}", flush=True)
        out["hours"][hour] = row
        b = row[stage_variants[0][0]]
        print(f"[hours] {hour:02d}:00 baseline cagr {b['cagr']:.2%} sharpe {b['sharpe']:.3f} dd {b['max_drawdown']:.2%} "
              f"orders {b['orders']}  ({time.time() - t0:.0f}s)", flush=True)
        for label, _, _ in stage_variants[1:]:
            v = row[label]
            print(f"         {label:<16} dCAGR {v['cagr'] - b['cagr']:+.2%} dSharpe {v['sharpe'] - b['sharpe']:+.3f} "
                  f"dDD {v['max_drawdown'] - b['max_drawdown']:+.2%} orders {v['orders']} "
                  f"dAfterTax(crypto) {v['after_tax_37_sold']['usdt_as_crypto'] - b['after_tax_37_sold']['usdt_as_crypto']:+.2%}",
                  flush=True)
    return out


def main(stage: str) -> None:
    if stage not in ("repro", "all"):
        raise SystemExit("stage must be 'repro' or 'all'")
    stage_variants = VARIANTS[:1] if stage == "repro" else VARIANTS
    results = {"experiment": "rebalance-band", "stage": stage, "fixed_params": FIXED, "gain_rate": GAIN_RATE,
               "holdout_start": str(harness.holdout_start().date()), "variants": []}
    for label, band, counted in stage_variants:
        cfg = variant_cfg(band)
        panel = h.panel(cfg)
        print(f"\n=== {label} (rebalance_band={band:g}) ===", flush=True)
        ev = h.evaluate(cfg, label)
        v = {"label": label, "rebalance_band": band, "counted_trial": counted, "harness": ev}
        v["fixed"] = full_run(panel, fixed_params(cfg), cfg)
        brief("fixed live params", v["fixed"])
        fitted = {k: ev["params"][k] for k in ("top_k", "trail_stop")}
        if fitted != FIXED:
            v["fitted"] = full_run(panel, dict(ev["params"]), cfg, stress=False)
            brief(f"fitted params {fitted}", v["fitted"])
        if band == HUGE:   # the variant must never resize a held position
            k = v["fixed"]["orders_by_kind"]
            assert k["top_ups"] == 0 and k["trims"] == 0 and k["entries"] > 0 and k["full_exits"] > 0, k
        results["variants"].append(v)
    if stage == "all":
        results["hours"] = hours_runs(stage_variants)
        h.save([results], OUT)
        print(f"\nwrote {OUT}", flush=True)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "repro")

"""Trading-time tranches after Danish tax (re-measurement of tranches.md; see tranches-tax.md).

Runs, from the main checkout's data (1d candles cut at the freeze's holdout_start, 4h bars cut at
2026-12-04 00:00 UTC):

* controls: the baseline (final equity, orders, harness walk-forward, after tax) and h = 0 rebuilt from
  4-hour bars against the daily panel on the common window;
* K = 1 at 00:00, K = 3 (00/08/16), K = 6 (00/04/.../20): walk-forward (fit_tranches, before tax), full
  history at the fixed live parameters, 2x costs, 1 day late, orders and fees;
* after tax (private person, gains 37 %, losses 26 %, netting "runs", USDT as crypto and as money), all
  copies' fills booked in ONE FIFO ledger, dated at the moment they execute (day label + h hours);
* every single hour at full capital (the hour lottery after tax);
* tax-rule scenarios on identical fills: per-copy ledgers, netting "none", losses at the gain rate.

    python research/experiments/tranches_tax.py            # writes tranches-tax.json next to this file

Writes nothing else (no model.json, trials, freeze, state or report files).
"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
MAIN = Path(r"C:\Code\Misc\Crypto")
sys.path.insert(0, str(MAIN / "research" / "experiments"))
import harness  # noqa: E402  (the main checkout's harness, as the brief requires)

h = harness.setup(ROOT)
from cryptobot import backtest as bt  # noqa: E402
from cryptobot import research, tax  # noqa: E402
from cryptobot import tranches as tr  # noqa: E402
from cryptobot.config import active_params  # noqa: E402

tax.DATA_DIR = harness.MAIN_DATA          # cached ECB rates of the main checkout; never downloaded
BAR_DIR = harness.MAIN_DATA / "intraday_4h"
HOLDOUT = harness.holdout_start()                         # 2026-12-03: last design day label
BAR_CUTOFF = HOLDOUT + pd.Timedelta(days=1)               # no 4h bar opening at or after 2026-12-04 00:00
END = pd.Timestamp("2026-12-01")                          # common last day label (as in tranches.md)
HOURS = [0, 4, 8, 12, 16, 20]
PORTFOLIOS = {"K=1 (00)": [0], "K=3 (00/08/16)": [0, 8, 16], "K=6 (00/04/08/12/16/20)": HOURS}
OUT = Path(__file__).with_name("tranches-tax.json")
T0 = time.time()


def log(msg: str) -> None:
    print(f"[{time.time() - T0:6.0f}s] {msg}", flush=True)


def rnd(x, n=4):
    return None if x is None or not np.isfinite(x) else round(float(x), n)


# --- capture of every order (as tax.backtest_with_fills, with backtest keyword arguments) ----------

def with_fills(panel, params, cfg, **kw):
    """run_backtest + every order, captured by spying on backtest.rebalance exactly as
    tax.backtest_with_fills does, but passing keyword arguments (cost_mult, exec_delay)."""
    real, rows = bt.rebalance, []

    def spy(*a, **k):
        out = real(*a, **k)
        caller = sys._getframe(1).f_locals          # run_backtest's loop: day index t, dates, coins
        day, coins = caller["dates"][caller["t"]], caller["coins"]
        rows.extend((day, coins[i], qty, px, paid) for i, qty, px, paid in out[2])
        return out

    with mock.patch.object(bt, "rebalance", spy):
        res = bt.run_backtest(panel, params, cfg, record=True, **kw)
    assert len(rows) == res.n_orders, f"captured {len(rows)} orders, backtest counted {res.n_orders}"
    return res, pd.DataFrame(rows, columns=["date", "coin", "qty", "price", "fee"])


def run_with_fills(panels: dict, hours: list, params: dict, cfg: dict, mark_px: pd.DataFrame, **kw):
    """K copies at capital / K, each one's orders captured and checked against run_tranches.
    Returns (TrancheResult, merged fills dated label + h hours, per-copy (equity marked at 00:00, fills))."""
    k = len(hours)
    sub = dict(cfg, initial_capital=float(cfg["initial_capital"]) / k)
    ref = tr.run_tranches({x: panels[x] for x in hours}, params, cfg, mark_px=mark_px, **kw)
    parts, per_copy = [], {}
    for x in hours:
        res, f = with_fills(panels[x], params, sub, **kw)
        c = ref.copies[x]
        assert res.n_orders == c.n_orders and len(f) == c.n_orders, (x, res.n_orders, c.n_orders, len(f))
        assert np.array_equal(res.equity.to_numpy(), c.equity.to_numpy()), f"copy {x}: equity differs"
        marked = tr.mark_at_common_time(res.equity, res.weights, panels[x]["close"], mark_px)
        assert np.allclose(marked.to_numpy(), ref.marked[x].to_numpy(), rtol=0, atol=1e-9)
        f = f.assign(date=pd.DatetimeIndex(f["date"]) + pd.Timedelta(hours=x), hour=x)
        parts.append(f)
        per_copy[x] = (marked, f)
    fills = pd.concat(parts, ignore_index=True).sort_values("date", kind="stable").reset_index(drop=True)
    assert len(fills) == ref.n_orders
    total = sum(per_copy[x][0] for x in hours)
    assert np.allclose(total.to_numpy(), ref.equity.to_numpy(), rtol=0, atol=1e-6)
    return ref, fills, per_copy


# --- tax ---------------------------------------------------------------------------------------------

def base_rules(cfg: dict, quote_is_asset: bool, **over) -> dict:
    t = copy.deepcopy(cfg["tax"])
    t.update(entity="private", regime="realisation", gain_rate=0.37, loss_rate=0.26, netting="runs",
             quote_is_asset=quote_is_asset)
    t.update(over)
    return tax.effective_rules(t)


FX = None


def fx_for(eq: pd.Series) -> pd.Series:
    global FX
    if FX is None:
        FX = tax.load_fx("DKK", start=str((eq.index[0] - pd.Timedelta(days=10)).date()),
                         end=pd.Timestamp("2026-12-31"), update=False)
    return FX


def tax_view(eq: pd.Series, fills: pd.DataFrame, final_prices: dict, rules: dict, quote: str) -> dict:
    fx = fx_for(eq)
    x = tax.after_tax(eq, fills, fx, rules, quote=quote, final_prices=final_prices)
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    raw = x["ledger"].disposals()
    net = x["disposals"]
    assert x["unmatched"] == 0.0 and float(raw["unmatched"].sum()) == 0.0, "sale without a purchase"
    g_raw = raw["gain"].to_numpy()
    g_net = net["gain"].to_numpy()
    coin = raw[raw["asset"] != quote]
    return {
        "start_dkk": round(x["start"], 2), "end_pre_tax_dkk": round(x["end_pre_tax"], 2),
        "end_kept_dkk": round(x["end_kept"], 2), "end_sold_dkk": round(x["end_liquidated"], 2),
        "pre_tax_cagr_dkk": rnd(tax.cagr(x["start"], x["end_pre_tax"], years)),
        "after_tax_kept": rnd(tax.cagr(x["start"], x["end_kept"], years)),
        "after_tax_sold": rnd(tax.cagr(x["start"], x["end_liquidated"], years)),
        "tax_total_dkk": round(float(x["table"]["tax"].sum()), 2),
        "liquidation_tax_dkk": round(float(x["liquidation_tax"]), 2),
        "taxable_sales": int(len(raw)),
        "coin_sales": int(len(coin)),
        "quote_sales": int(len(raw) - len(coin)),
        "sales_after_netting": int(len(net)),
        "nettable_sales": int(raw["nettable"].astype(bool).sum()),
        "gross_gains_dkk": round(float(g_net[g_net > 0].sum()), 2),
        "gross_losses_dkk": round(float(-g_net[g_net < 0].sum()), 2),
        "gross_gains_before_netting_dkk": round(float(g_raw[g_raw > 0].sum()), 2),
        "gross_losses_before_netting_dkk": round(float(-g_raw[g_raw < 0].sum()), 2),
        "median_coin_sale_dkk": round(float(coin["proceeds"].median()), 2) if len(coin) else None,
        "per_year": {int(y): {"sales": int(r["disposals"]), "gains": round(float(r["gains"]), 0),
                              "losses": round(float(r["losses"]), 0), "tax": round(float(r["tax"]), 0)}
                     for y, r in x["table"].iterrows()},
        "_x": x,
    }


def summ(eq: pd.Series, ref) -> dict:
    """h._summ for a tranche result (orders, fees and turnover summed over the copies)."""
    from types import SimpleNamespace
    return h._summ(eq, SimpleNamespace(n_orders=ref.n_orders, traded_value=ref.traded_value, fees=ref.fees, weights=None))


def strip(d: dict) -> dict:
    return {k: v for k, v in d.items() if not k.startswith("_")}


def reconcile(view: dict, final_prices: dict, eq_end: float, quote: str) -> float:
    """Ledger holdings at the final 00:00 prices plus USDT vs the combined equity (USDT as crypto)."""
    hold = view["_x"]["ledger"].holdings()
    val = sum(q * (1.0 if a == quote else final_prices[a]) for a, (q, _) in hold.items())
    return val / eq_end - 1.0


def after_tax_block(eq, fills, final_prices, cfg, quote, per_copy=None) -> dict:
    out = {}
    for name, qa in (("usdt_crypto", True), ("usdt_money", False)):
        v = tax_view(eq, fills, final_prices, base_rules(cfg, qa), quote)
        if qa:
            v["ledger_vs_equity"] = rnd(reconcile(v, final_prices, float(eq.iloc[-1]), quote), 9)
            assert abs(v["ledger_vs_equity"]) < 1e-6, v["ledger_vs_equity"]
        out[name] = v
    return out


def scenarios(eq, fills, final_prices, cfg, quote, per_copy) -> dict:
    """Tax-rule scenarios on the same fills (not method variants)."""
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    out = {}
    for name, qa in (("usdt_crypto", True), ("usdt_money", False)):
        s = {}
        for label, over in (("netting none", dict(netting="none")),
                            ("losses at 37% too", dict(loss_rate=0.37)),
                            ("netting none, losses at 37%", dict(netting="none", loss_rate=0.37))):
            v = tax_view(eq, fills, final_prices, base_rules(cfg, qa, **over), quote)
            s[label] = {"after_tax_kept": v["after_tax_kept"], "after_tax_sold": v["after_tax_sold"],
                        "sales_after_netting": v["sales_after_netting"]}
        if per_copy is not None and len(per_copy) > 1:
            start = kept = sold = 0.0
            for x, (m, f) in per_copy.items():
                v = tax_view(m, f, final_prices, base_rules(cfg, qa), quote)
                start += v["_x"]["start"]
                kept += v["_x"]["end_kept"]
                sold += v["_x"]["end_liquidated"]
            s["each copy its own ledger"] = {"after_tax_kept": rnd(tax.cagr(start, kept, years)),
                                             "after_tax_sold": rnd(tax.cagr(start, sold, years))}
        out[name] = s
    return out


# --- main --------------------------------------------------------------------------------------------

def main() -> None:
    cfg = h.cfg()
    quote = cfg["data_quote"]
    fp = research.method_fingerprint(cfg)
    frozen = json.loads(harness.FREEZE.read_text(encoding="utf-8"))
    assert fp == frozen["fingerprint"], (fp, frozen["fingerprint"])
    params, _ = active_params(cfg)
    assert params["top_k"] == 5 and params["trail_stop"] == 0.2, params
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    result = {"generated": time.strftime("%Y-%m-%d %H:%M:%S"), "worktree_commit": commit, "fingerprint": fp,
              "holdout_start": str(HOLDOUT.date()), "bar_cutoff": str(BAR_CUTOFF), "common_end_label": str(END.date()),
              "params": params,
              "rules": {"gain_rate": 0.37, "loss_rate": 0.26, "netting": "runs", "pay_month": cfg["tax"]["pay_month"]}}

    # ---- control 1: the baseline ----
    daily = h.panel(cfg)
    assert daily["close"].index[-1] <= HOLDOUT
    res, fills = tax.backtest_with_fills(daily, params, cfg)
    res2, fills2 = with_fills(daily, params, cfg)
    assert fills.equals(fills2) and np.array_equal(res.equity.to_numpy(), res2.equity.to_numpy())
    last = daily["close"].ffill().iloc[-1].to_dict()
    eq = res.equity
    base = after_tax_block(eq, fills, last, cfg, quote)
    m = h._summ(eq, res)
    result["baseline_control"] = {
        "end_label": str(eq.index[-1].date()), "final_equity": round(float(eq.iloc[-1]), 2),
        "orders": int(res.n_orders), "full": m,
        "after_tax": {k: strip(v) for k, v in base.items()},
    }
    log(f"baseline: final {eq.iloc[-1]:,.2f}, {res.n_orders} orders, after tax kept/sold "
        f"{base['usdt_crypto']['after_tax_kept']:.2%}/{base['usdt_crypto']['after_tax_sold']:.2%} (USDT crypto), "
        f"{base['usdt_money']['after_tax_kept']:.2%}/{base['usdt_money']['after_tax_sold']:.2%} (USDT money)")
    assert round(float(eq.iloc[-1]), 2) == 37574.29 and res.n_orders == 2136, "baseline not reproduced"
    wf = h.evaluate(cfg, "baseline (harness, to holdout_start)", stress=False)
    result["baseline_control"]["walk_forward"] = wf["walk_forward"]
    # 18.16% in the brief ended 2026-12-02; to 2026-12-03 (holdout_start) it rounds to 18.15%
    assert abs(wf["walk_forward"]["cagr"] - 0.1816) <= 0.0002 and round(wf["walk_forward"]["sharpe"], 3) == 1.394, wf["walk_forward"]

    # ---- 4h bars, cut by timestamp ----
    bases = sorted({c.split("~")[0] for c in daily["close"].columns})
    bars = {}
    for b in bases:
        df = tr.load_bars(BAR_DIR, b, quote)
        if df is None:
            continue
        df = df[df.index < BAR_CUTOFF]
        assert df.index.max() < BAR_CUTOFF
        bars[b] = df
    result["bar_files"] = len(bars)
    newest = max(b.index[-1] for b in bars.values())
    result["newest_bar_open"] = str(newest)
    P = {}
    for x in HOURS:
        P[x] = tr.shifted_panel(daily, bars, x, cfg, end=END)
        last_label = P[x]["close"].index[-1]
        assert last_label == END
        assert last_label + pd.Timedelta(days=1, hours=x) <= BAR_CUTOFF   # every day closed before the holdout
        assert P[x]["close"].loc[END].notna().sum() > 0
    mark = P[0]["close"]
    final_px = mark.ffill().iloc[-1].to_dict()
    log(f"shifted panels built: {len(bars)} bar files, newest bar opens {newest}, {P[0]['close'].shape[1]} columns")

    # ---- control 2: h = 0 from 4h bars == daily panel on the common window ----
    d_end = {k: v.loc[:END] for k, v in daily.items()}
    r_d, f_d = with_fills(d_end, params, cfg)
    r_0, f_0 = with_fills(P[0], params, cfg)
    diff = float(np.max(np.abs(r_d.equity.to_numpy() - r_0.equity.to_numpy())))
    # the two panels order their columns differently (186 vs 80 coins), so one day's fills come in another
    # order; compare them sorted by (date, side, coin)
    def canon(f):
        return f.assign(sell=f["qty"] < 0).sort_values(["date", "sell", "coin"], kind="stable").reset_index(drop=True)
    cd, c0 = canon(f_d), canon(f_0)
    same_fills = len(cd) == len(c0) and bool((cd["date"].to_numpy() == c0["date"].to_numpy()).all()) \
        and bool((cd["coin"].to_numpy() == c0["coin"].to_numpy()).all()) \
        and all(np.allclose(cd[c].to_numpy(), c0[c].to_numpy(), rtol=1e-9, atol=0) for c in ("qty", "price", "fee"))
    k1_daily = after_tax_block(r_d.equity, f_d, d_end["close"].ffill().iloc[-1].to_dict(), cfg, quote)
    result["h0_control_after_tax_daily_panel"] = {k: strip(v) for k, v in k1_daily.items()}
    result["h0_control"] = {"daily_final": round(float(r_d.equity.iloc[-1]), 2), "h0_4h_final": round(float(r_0.equity.iloc[-1]), 2),
                            "max_abs_equity_diff": diff, "orders_daily": r_d.n_orders, "orders_h0": r_0.n_orders,
                            "same_fills": same_fills}
    log(f"h0 control: daily {r_d.equity.iloc[-1]:,.2f} vs 4h {r_0.equity.iloc[-1]:,.2f}, max diff {diff:.2e}, "
        f"orders {r_d.n_orders}/{r_0.n_orders}, same fills {same_fills}")
    assert diff < 0.005 and r_d.n_orders == r_0.n_orders == 2136 and same_fills

    # ---- portfolios: full history at fixed params, stress, tax ----
    result["portfolios"] = {}
    for name, hours in PORTFOLIOS.items():
        row = {"hours": hours}
        ref, fl, per_copy = run_with_fills(P, hours, params, cfg, mark)
        eqK = ref.equity
        row["full"] = summ(eqK, ref)
        row["full"]["orders_per_copy"] = {str(x): int(ref.copies[x].n_orders) for x in hours}
        row["after_tax"] = after_tax_block(eqK, fl, final_px, cfg, quote)
        row["scenarios"] = scenarios(eqK, fl, final_px, cfg, quote, per_copy)
        for sname, kw in (("full_2x_costs", dict(cost_mult=2.0)), ("full_delay_1d", dict(exec_delay=1))):
            r2, f2, _ = run_with_fills(P, hours, params, cfg, mark, **kw)
            row[sname] = summ(r2.equity, r2)
            row[sname]["after_tax"] = {k: strip(v) for k, v in after_tax_block(r2.equity, f2, final_px, cfg, quote).items()}
        row["after_tax"] = {k: strip(v) for k, v in row["after_tax"].items()}
        result["portfolios"][name] = row
        a, b = row["after_tax"]["usdt_crypto"], row["after_tax"]["usdt_money"]
        log(f"{name}: full {row['full']['cagr']:.2%}, orders {row['full']['orders']}, sales {a['taxable_sales']}, "
            f"after tax kept {a['after_tax_kept']:.2%} / {b['after_tax_kept']:.2%}")

    # ---- single hours at full capital (the hour lottery after tax) ----
    result["single_hours"] = {}
    for x in HOURS:
        ref, fl, _ = run_with_fills(P, [x], params, cfg, mark)
        row = {"full": summ(ref.equity, ref)}
        row["after_tax"] = {k: strip(v) for k, v in after_tax_block(ref.equity, fl, final_px, cfg, quote).items()}
        result["single_hours"][str(x)] = row
        log(f"hour {x:02d}: full {row['full']['cagr']:.2%}, after tax kept {row['after_tax']['usdt_crypto']['after_tax_kept']:.2%}"
            f" / {row['after_tax']['usdt_money']['after_tax_kept']:.2%}")
    spread = {}
    for key in ("pre_tax_cagr_dkk", "after_tax_kept", "after_tax_sold"):
        for reading in ("usdt_crypto", "usdt_money"):
            v = np.array([result["single_hours"][str(x)]["after_tax"][reading][key] for x in HOURS])
            spread[f"{reading}.{key}"] = {"min": rnd(v.min()), "median": rnd(np.median(v)), "mean": rnd(v.mean()), "max": rnd(v.max())}
    v = np.array([result["single_hours"][str(x)]["full"]["cagr"] for x in HOURS])
    spread["full_cagr_usd"] = {"min": rnd(v.min()), "median": rnd(np.median(v)), "mean": rnd(v.mean()), "max": rnd(v.max())}
    result["single_hour_spread"] = spread

    # ---- extra tax drag vs K = 1 at 00:00 on the same window ----
    k1 = result["portfolios"]["K=1 (00)"]["after_tax"]
    for name, row in result["portfolios"].items():
        g = {}
        for reading in ("usdt_crypto", "usdt_money"):
            a, b = row["after_tax"][reading], k1[reading]
            for end in ("kept", "sold"):
                drag = a["pre_tax_cagr_dkk"] - a[f"after_tax_{end}"]
                drag1 = b["pre_tax_cagr_dkk"] - b[f"after_tax_{end}"]
                g[f"{reading}.{end}"] = {"after_tax_gap": rnd(a[f"after_tax_{end}"] - b[f"after_tax_{end}"]),
                                         "extra_tax_drag": rnd(drag - drag1)}
        row["vs_K1"] = g

    # ---- walk-forward before tax (as in tranches.md) ----
    w1 = h.evaluate(cfg, "K=1 h0 from 4h bars, to 2026-12-01", panel=P[0], stress=False)
    result["portfolios"]["K=1 (00)"]["walk_forward"] = w1["walk_forward"]
    result["portfolios"]["K=1 (00)"]["wf_params"] = w1["params"]
    log(f"WF K=1: {w1['walk_forward']['cagr']:.2%} / {w1['walk_forward']['sharpe']:.3f}")
    for name in ("K=3 (00/08/16)", "K=6 (00/04/08/12/16/20)"):
        hours = PORTFOLIOS[name]
        fit = tr.fit_tranches({x: P[x] for x in hours}, cfg, mark_px=mark)
        result["portfolios"][name]["walk_forward"] = h._summ(fit["oos_equity"])
        result["portfolios"][name]["wf_params"] = fit["params"]
        result["portfolios"][name]["wf_folds"] = [[f["test_start"], f.get("params", {}).get("top_k"),
                                                   f.get("params", {}).get("trail_stop")] for f in fit["folds"]] \
            if fit["folds"] and isinstance(fit["folds"][0], dict) else None
        w = result["portfolios"][name]["walk_forward"]
        log(f"WF {name}: {w['cagr']:.2%} / {w['sharpe']:.3f} / dd {w['max_drawdown']:.2%}")

    result["seconds"] = round(time.time() - T0, 1)
    OUT.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    log(f"wrote {OUT}")


if __name__ == "__main__":
    main()

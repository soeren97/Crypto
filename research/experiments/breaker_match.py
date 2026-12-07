"""Breaker-match experiment: one rule for the loss limits, live and backtest.

Write-up, declared rules and reading: breaker-match.md. Raw output: breaker-match.json.

Rules (risk.intraday_limits):
  A "off"  - loss limits on daily closes only (the current backtest)
  B "live" - also on every 4h close, exactly as trader.py checks between candles
  C "halt" - also on every 4h close, but only the hard halt and the capital floor

    python research/experiments/breaker_match.py                # every step
    python research/experiments/breaker_match.py probe replay   # some steps (results merged into the JSON)

Steps: baseline, probe, replay, main, hours, crash. The harness is imported from the MAIN checkout
(research/experiments/harness.py there); cryptobot is imported from this worktree. Nothing in data/,
state/, model.json or research/ (other than breaker-match.json) is written; candles are read with
update=False, FX rates with update=False. No 4h bar opening at or after 2026-12-04 00:00 UTC is read.
"""
from __future__ import annotations

import copy
import importlib
import json
import logging
import math
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]                      # this worktree
MAIN = Path(r"C:\Code\Misc\Crypto")         # main checkout: harness and market data
sys.path.insert(0, str(MAIN / "research" / "experiments"))
import harness  # noqa: E402  (the main checkout's copy: sys.path[0])

assert Path(harness.__file__).resolve().parent == (MAIN / "research" / "experiments").resolve(), harness.__file__
BAR_DIR = MAIN / "data" / "intraday_4h"
BEFORE = pd.Timestamp("2026-12-04")         # no 4h bar opening at or after this is read
HOURS_END = "2026-12-01"                    # last day complete at all six close hours (tranches.md)
OUT = HERE / "breaker-match.json"
RULES = {"A": "off", "B": "live", "C": "halt"}
TOL = 1e-6

h = harness.setup(ROOT)
CFG = h.cfg()
LIVE = dict(json.loads((ROOT / "model.json").read_text(encoding="utf-8"))["params"], top_k=5, trail_stop=0.2)
BASE = h.panel(CFG)                         # cut at the freeze's holdout_start
PANEL = dict(BASE)
PANEL["intraday"] = h.data.load_intraday(BASE, directory=BAR_DIR, before=BEFORE)
assert BASE["close"].index[-1] <= pd.Timestamp("2026-12-03")


def rcfg(rule: str, **risk) -> dict:
    c = copy.deepcopy(CFG)
    c["risk"]["intraday_limits"] = RULES[rule]
    c["risk"].update(risk)
    return c


def bar_time(when, hour: int = 0) -> str:
    """An event's time: the daily close, or the close of intraday bar j."""
    return f"close {hour:02d}:00" if when == "close" else f"{(hour + 4 * (int(when) + 1)) % 24:02d}:00"


def summ(res, hour: int = 0) -> dict:
    m = h.metrics.compute_metrics(res.equity)
    years = (res.equity.index[-1] - res.equity.index[0]).days / 365.25
    return {
        "final_equity": round(float(res.equity.iloc[-1]), 2), "cagr": round(float(m["cagr"]), 4),
        "sharpe": round(float(m["sharpe"]), 3), "max_drawdown": round(float(m["max_drawdown"]), 4),
        "orders": int(res.n_orders), "fees": round(float(res.fees), 2),
        "turnover_per_year": round(res.traded_value / float(res.equity.mean()) / years, 2),
        "breaker_trips": int(res.breaker_trips),
        "events": [[str(d.date()), bar_time(w, hour), k] for d, w, k in res.limit_events],
        "intraday_exit_orders": len(res.intraday_exits),
        "days_past_halt_on_close": len(res.halt_dates),
        "years": {int(k): round(float(v), 4) for k, v in h.metrics.yearly_returns(res.equity).items()},
        "start": str(res.equity.index[0].date()), "end": str(res.equity.index[-1].date()),
    }


def load_out() -> dict:
    return json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}


def save(key: str, value) -> None:
    out = load_out()
    out[key] = value
    OUT.write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")


def bt(panel, params, cfg, **kw):
    return h.backtest.run_backtest(panel, params, cfg, **kw)


# --------------------------------------------------------------------------- tax (as cmd_tax)
def after_tax(panel, params, cfg) -> dict:
    tax = importlib.import_module("cryptobot.tax")
    tax.DATA_DIR = MAIN / "data"
    res, fills = tax.backtest_with_fills(panel, params, cfg)  # raises unless captured == n_orders
    tax_cfg = copy.deepcopy(cfg["tax"])
    tax_cfg.update(entity="private", gain_rate=0.37, loss_rate=0.26, netting="runs")
    rules = tax.effective_rules(tax_cfg)
    eq = res.equity
    fx = tax.load_fx(rules["currency"], start=str((eq.index[0] - pd.Timedelta(days=10)).date()), end=eq.index[-1],
                     update=False)
    last = panel["close"].ffill().iloc[-1].to_dict()
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    out = {"orders": len(fills), "pre_tax_usd": round(tax.cagr(eq.iloc[0], eq.iloc[-1], years), 4)}
    for name, qa in (("usdt_as_crypto", True), ("usdt_as_money", False)):
        x = tax.after_tax(eq, fills, fx, dict(rules, quote_is_asset=qa), quote=cfg["data_quote"], final_prices=last)
        out[name] = {"pre_tax_dkk": round(tax.cagr(x["start"], x["end_pre_tax"], years), 4),
                     "kept": round(tax.cagr(x["start"], x["end_kept"], years), 4),
                     "sold_at_end": round(tax.cagr(x["start"], x["end_liquidated"], years), 4),
                     "end_liquidated_dkk": round(x["end_liquidated"], 0)}
    return out


# --------------------------------------------------------------------------- walk-forward
def walk_forward(panel, cfg, label) -> dict:
    t0 = time.time()
    f = h.optimize.fit(panel, copy.deepcopy(cfg), verbose=False, save=False, use_cache=False)
    wf = h._summ(f["wf"]["oos_equity"])
    m = h.metrics.compute_metrics(f["wf"]["oos_equity"])
    wf["cagr_unrounded"], wf["sharpe_unrounded"] = float(m["cagr"]), float(m["sharpe"])
    wf["fitted_params"] = {k: f["model"]["params"][k] for k in ("top_k", "trail_stop")}
    wf["fold_params"] = [(x["test_start"], x["params"]["top_k"], x["params"]["trail_stop"]) for x in f["wf"]["folds"]]
    print(f"  [{label}] WF {wf['cagr']:.2%} Sharpe {wf['sharpe']:.3f} DD {wf['max_drawdown']:.1%} "
          f"fitted {wf['fitted_params']} ({time.time() - t0:.0f}s)", flush=True)
    return wf


# --------------------------------------------------------------------------- step: baseline
def step_baseline():
    r = bt(BASE, LIVE, CFG)
    r2 = bt(PANEL, LIVE, rcfg("A"))
    out = {"full_fixed": summ(r), "full_fixed_with_4h_attached_rule_A": summ(r2)}
    assert round(float(r.equity.iloc[-1]), 2) == 37574.29 and r.n_orders == 2136, out
    assert r.equity.equals(r2.equity) and r.n_orders == r2.n_orders
    out["walk_forward"] = walk_forward(PANEL, rcfg("A"), "A baseline")
    assert abs(out["walk_forward"]["cagr"] - 0.1816) < 0.0005 and abs(out["walk_forward"]["sharpe"] - 1.394) < 0.0015, out
    out["after_tax"] = after_tax(BASE, LIVE, CFG)
    print("  baseline", out["full_fixed"]["final_equity"], out["full_fixed"]["orders"], out["after_tax"], flush=True)
    save("baseline", out)


# --------------------------------------------------------------------------- step: halt probe
def headroom(panel, res, cfg, lows) -> dict:
    """Deepest intraday drawdown from the (read-only) all-time high and lowest equity vs the capital floor,
    on rule A's holdings: units are fixed between the morning fill and the close."""
    eq = res.equity
    idx = panel["close"].index
    t0 = idx.get_loc(eq.index[0])
    C = panel["close"].ffill().to_numpy()[t0:]
    w = res.weights.to_numpy()
    E = eq.to_numpy()
    with np.errstate(invalid="ignore", divide="ignore"):
        units = np.nan_to_num(w * E[:, None] / C)
    cash = E * (1.0 - w.sum(axis=1))
    cap = float(cfg["initial_capital"])
    hwm = np.maximum.accumulate(np.concatenate([[cap], E[:-1]]))  # as read during day t
    hwm = np.maximum(hwm, cap)
    floor = float(cfg["risk"]["capital_floor"]) * cap
    out = {}
    for name, P, bars in (("4h_closes", panel["intraday"]["close"][t0:, :5], 5), ("4h_lows", lows[t0:], 6)):
        P = np.where(np.isfinite(P), P, C[:, None, :])  # no bar: the day's close (no held coin lacks bars)
        val = cash[:, None] + np.einsum("tn,tjn->tj", units, np.nan_to_num(P))
        dd = 1.0 - val / hwm[:, None]
        k = np.unravel_index(np.argmax(dd), dd.shape)
        m = np.unravel_index(np.argmin(val), val.shape)
        out[name] = {"max_dd_from_ath": round(float(dd[k]), 4), "on": f"{eq.index[k[0]].date()} bar {k[1]}",
                     "min_equity_vs_floor": round(float(val[m] / floor), 4), "min_on": str(eq.index[m[0]].date()),
                     "touches_halt": bool((dd >= cfg["risk"]["halt_drawdown"]).any()),
                     "touches_floor": bool((val <= floor).any())}
    dd_close = 1.0 - E / np.maximum.accumulate(np.maximum(E, cap))
    out["daily_close_max_dd_from_ath"] = round(float(dd_close.max()), 4)
    return out


def probe_panel(panel, lows, cfg, label, combos, rows):
    # signals depend only on the windows, which are the same for every (top_k, trail_stop) combination
    sig = importlib.import_module("cryptobot.strategy").compute_signals(panel, LIVE, CFG["risk"], CFG["regime_coin"])
    for top_k in combos[0]:
        for stop in combos[1]:
            p = dict(LIVE, top_k=top_k, trail_stop=stop)
            for stress, kw in (("1x", {}), ("2x_costs", {"cost_mult": 2.0}), ("delay_1d", {"exec_delay": 1})):
                kw = dict(kw, signals=sig)
                a = bt(panel, p, rcfg("A"), record=True, **kw)
                a_enf = bt(panel, p, rcfg("A"), record=False, enforce_halt=True, **kw)
                c = bt(panel, p, rcfg("C"), record=False, **kw)
                b = bt(panel, p, rcfg("B"), record=False, **kw)
                row = {"panel": label, "top_k": top_k, "trail_stop": stop, "stress": stress,
                       "A_halt_enforced_equals_harness": bool(a.equity.equals(a_enf.equity)),
                       "C_equals_A": bool(c.equity.equals(a.equity) and c.n_orders == a.n_orders),
                       "C_events": [[str(d.date()), str(w), k] for d, w, k in c.limit_events],
                       "B_halts": [[str(d.date()), str(w), k] for d, w, k in b.limit_events if k == "halt"],
                       "B_trips": len([e for e in b.limit_events if e[2] == "breaker"]),
                       "A_trips": a.breaker_trips}
                row.update(headroom(panel, a, CFG, lows))
                rows.append(row)
                print(f"  probe {label} k{top_k} s{stop} {stress}: C==A {row['C_equals_A']} "
                      f"dd4h {row['4h_closes']['max_dd_from_ath']:.3f} ddlow {row['4h_lows']['max_dd_from_ath']:.3f} "
                      f"floor {row['4h_lows']['min_equity_vs_floor']:.3f}", flush=True)


def step_probe():
    lows = h.data.load_intraday(BASE, directory=BAR_DIR, before=BEFORE, fields=("low",))["low"]
    rows: list = []
    probe_panel(PANEL, lows, CFG, "00:00 (186 coins)", (CFG["grid"]["top_k"], CFG["grid"]["trail_stop"]), rows)
    tr = importlib.import_module("cryptobot.tranches")
    bars = load_bars(tr)
    for hour in (0, 4, 8, 12, 16, 20):
        sp = shifted(tr, bars, hour)
        lw = h.data.load_intraday(sp, directory=BAR_DIR, hour=hour, before=BEFORE, fields=("low",))["low"]
        probe_panel(sp, lw, CFG, f"shifted {hour:02d}:00", ([5], [0.2]), rows)
    summary = {
        "runs": len(rows),
        "C_equals_A_everywhere": all(r["C_equals_A"] for r in rows),
        "A_enforced_equals_harness_everywhere": all(r["A_halt_enforced_equals_harness"] for r in rows),
        "halt_or_floor_touched_on_4h_closes": any(r["4h_closes"]["touches_halt"] or r["4h_closes"]["touches_floor"] for r in rows),
        "halt_or_floor_touched_on_4h_lows": any(r["4h_lows"]["touches_halt"] or r["4h_lows"]["touches_floor"] for r in rows),
        "max_dd_from_ath_4h_closes": max(r["4h_closes"]["max_dd_from_ath"] for r in rows),
        "max_dd_from_ath_4h_lows": max(r["4h_lows"]["max_dd_from_ath"] for r in rows),
        "min_equity_vs_floor_4h_lows": min(r["4h_lows"]["min_equity_vs_floor"] for r in rows),
        "B_halts_anywhere": [r for r in rows if r["B_halts"]],
    }
    print("  probe summary", {k: v for k, v in summary.items() if k != "B_halts_anywhere"}, flush=True)
    save("probe", {"summary": summary, "rows": rows})


# --------------------------------------------------------------------------- shifted panels
def load_bars(tr) -> dict:
    bars = {}
    for coin in BASE["close"].columns:
        base = coin.split("~")[0]
        if base in bars:
            continue
        b = tr.load_bars(BAR_DIR, base)
        bars[base] = None if b is None else b[b.index < BEFORE]
    return {k: v for k, v in bars.items() if v is not None and len(v)}


def shifted(tr, bars, hour) -> dict:
    sp = tr.shifted_panel(BASE, bars, hour, CFG, end=HOURS_END)
    sp["intraday"] = h.data.load_intraday(sp, directory=BAR_DIR, hour=hour, before=BEFORE)
    # the last 4h close of a shifted day is that day's close, the first 4h open its open
    c, o = sp["close"].to_numpy(), sp["open"].to_numpy()
    ic, io = sp["intraday"]["close"][:, -1, :], sp["intraday"]["open"][:, 0, :]
    both = np.isfinite(c) & np.isfinite(ic)
    assert np.allclose(ic[both], c[both], rtol=1e-12), hour
    both = np.isfinite(o) & np.isfinite(io)
    assert np.allclose(io[both], o[both], rtol=1e-12), hour
    return sp


# --------------------------------------------------------------------------- step: trader replay (rule B)
def gapless(panel: dict) -> dict:
    prev = panel["close"].shift(1)
    out = dict(panel)
    out["open"] = panel["open"].where(~(prev.notna() & panel["open"].notna()), prev)
    return out


def recording_engine(Engine, store: list):
    class RecEngine(Engine):
        def decide(self, close, score, eligible, vol, cur_w, equity, enforce_halt=True, ret_window=None):
            tw, mask = super().decide(close, score, eligible, vol, cur_w, equity, enforce_halt=enforce_halt,
                                      ret_window=ret_window)
            store.append(dict(equity=float(equity), tw=tw.copy(), mask=np.asarray(mask).copy(), cooldown=self.cooldown,
                              trips=self.breaker_trips, halted=self.halted, hwm=self.hwm,
                              breaker_peak=self.breaker_peak, stop_cd=self.stop_cd.copy()))
            return tw, mask
    return RecEngine


def replay(name, cfg, start, end) -> dict:
    """The real Trader (paper broker): one daily cycle per day, then one between-candles cycle at each of
    the five 4h closes of the next day, prices = those 4h closes. Compared with run_backtest, rule B."""
    trader_mod = importlib.import_module("cryptobot.trader")
    strategy = importlib.import_module("cryptobot.strategy")
    broker_mod = importlib.import_module("cryptobot.broker")
    cfg = copy.deepcopy(cfg)
    cfg["live"]["min_order_value"] = 0.0
    full = gapless(PANEL)
    dates = full["close"].index
    first = int(dates.searchsorted(pd.Timestamp(start)))
    first = max(first, int(cfg["warmup_days"]))
    last = min(int(dates.searchsorted(pd.Timestamp(end))), len(dates) - 1)
    daily = {k: v.iloc[: last + 1] for k, v in full.items() if k != "intraday"}
    IC = PANEL["intraday"]["close"]
    O = daily["open"].to_numpy()
    C = daily["close"].ffill().to_numpy()
    coins = list(daily["close"].columns)
    feed = {"t": first, "px": None}
    dec_l, fills_l, alerts, day_state = [], [], [], {}

    class ReplayBroker(broker_mod.PaperBroker):
        def prices(self, names):
            row = feed["px"]
            return {c: float(row[coins.index(c)]) for c in names if np.isfinite(row[coins.index(c)])}

        def execute(self, cash, units, px, tw, mask, coins_, **kw):
            cash, units, fills = super().execute(cash, units, px, tw, mask, coins_, **kw)
            fills_l.extend((feed["when"], f) for f in fills)
            return cash, units, fills

    def send(level, title, detail="", **_):
        alerts.append((feed["when"], title))

    log = logging.getLogger("cryptobot")
    if not log.handlers:
        log.addHandler(logging.NullHandler())
    env = {k: v for k, v in os.environ.items() if k not in ("CRYPTOBOT_ALERT_URL", "CRYPTOBOT_HEARTBEAT_URL")}

    # Speed only: compute_signals takes ~10 s on this machine and the trader calls it every day. It is
    # causal (each row uses rows up to it), so the trader gets the full-panel signals cut to its panel.
    # Checked here at two cut points against a fresh computation on the cut panel.
    sig_full = strategy.compute_signals(daily, LIVE, cfg["risk"], cfg["regime_coin"])

    def cached_signals(panel, params, risk, regime_coin="BTC"):
        n = len(panel["close"])
        assert panel["close"].index[-1] == daily["close"].index[n - 1] and params == LIVE
        return {k: v.iloc[:n] for k, v in sig_full.items()}

    for cut in (first + (last - first) // 3, last - 1):
        sub = {k: v.iloc[: cut + 1] for k, v in daily.items()}
        fresh, cached = strategy.compute_signals(sub, LIVE, cfg["risk"], cfg["regime_coin"]), cached_signals(sub, LIVE, None)
        assert all(fresh[k].equals(cached[k]) for k in fresh), f"signals not causal at {dates[cut].date()}"
    t0 = time.time()
    with tempfile.TemporaryDirectory() as tmp, \
            mock.patch.dict(os.environ, env, clear=True), \
            mock.patch.object(trader_mod, "STATE_DIR", Path(tmp)), \
            mock.patch.object(trader_mod, "load_panel", lambda c, update=True: {k: v.iloc[: feed["t"] + 1] for k, v in daily.items()}), \
            mock.patch.object(trader_mod, "active_params", lambda c: (dict(LIVE), {"fitted_at": "replay"})), \
            mock.patch.object(trader_mod.Trader, "_maybe_refit", lambda self, p: None), \
            mock.patch.object(trader_mod, "make_broker", lambda c: ReplayBroker(c)), \
            mock.patch.object(trader_mod, "Engine", recording_engine(strategy.Engine, dec_l)), \
            mock.patch.object(trader_mod.alerts, "send", send),             mock.patch.object(trader_mod, "compute_signals", cached_signals):
        bot = trader_mod.Trader(cfg)
        for t in range(first, last):
            feed.update(t=t, px=O[t + 1], when=(str(dates[t].date()), "close"))
            bot.clock = lambda: dates[feed["t"]]
            out = bot.run_once()
            assert out["action"] != "wait", (dates[t], out)
            for j in range(5):  # the 4h closes of day t + 1 before its daily close
                feed.update(px=IC[t + 1, j], when=(str(dates[t + 1].date()), j))
                bot.clock = lambda j=j: dates[t + 1] + pd.Timedelta(hours=4 * (j + 1))
                out = bot.run_once()
                assert out["action"] in ("wait", "emergency_exit"), (dates[t + 1], j, out)
            st = bot.state
            units = np.array([float(st["units"].get(c, 0.0)) for c in coins])
            day_state[t + 1] = (float(st["cash"]), units)
    secs = time.time() - t0

    dec_s: list = []
    with mock.patch.object(h.backtest, "Engine", recording_engine(strategy.Engine, dec_s)):
        ref_panel = {k: v.iloc[: last + 1] for k, v in full.items() if k != "intraday"}
        ref_panel["intraday"] = {k: v[: last + 1] for k, v in PANEL["intraday"].items()}
        res = h.backtest.run_backtest(ref_panel, LIVE, cfg, signals=sig_full, record=True, enforce_halt=True,
                                      start_date=dates[first])
    assert len(dec_s) == last - first + 1 and len(dec_l) == last - first

    worst = {"equity": 0.0, "decide_equity": 0.0}
    mismatches = []
    for t in range(first + 1, last + 1):
        cash, units = day_state[t]
        eq_l = cash + float(np.sum(np.where(units > 0, units * np.nan_to_num(C[t]), 0.0)))
        eq_s = float(res.equity.loc[dates[t]])
        worst["equity"] = max(worst["equity"], abs(eq_l / eq_s - 1))
    for k in range(last - first):
        a, b = dec_l[k], dec_s[k]
        worst["decide_equity"] = max(worst["decide_equity"], abs(a["equity"] / b["equity"] - 1))
        diff = [x for x in ("cooldown", "trips", "halted") if a[x] != b[x]]
        if not np.array_equal(a["mask"], b["mask"]) or not np.array_equal(a["tw"] > 1e-12, b["tw"] > 1e-12):
            diff.append("targets")
        if not np.array_equal(a["stop_cd"], b["stop_cd"]):
            diff.append("stop_cd")
        for x in ("hwm", "breaker_peak"):
            if abs(a[x] / b[x] - 1) > TOL:
                diff.append(x)
        if diff:
            mismatches.append((str(dates[first + k].date()), diff))
    ev_l = [[d, bar_time(w), "breaker" if "breaker" in title.lower() else "halt"]
            for (d, w), title in alerts if title in ("Circuit breaker tripped", "Trading halted")]
    ev_s = [[str(d.date()), bar_time(w), k] for d, w, k in res.limit_events]
    emerg = sorted({(d, bar_time(w)) for (d, w), title in alerts if title == "Emergency exit"})
    out = {
        "window": [str(dates[first].date()), str(dates[last].date())], "days": last - first,
        "trader_cycles": (last - first) * 6, "seconds": round(secs),
        "orders_trader": len(fills_l), "orders_backtest": int(res.n_orders),
        "final_equity_trader": round(day_state[last][0] + float(np.sum(day_state[last][1] * np.nan_to_num(C[last]))), 2),
        "final_equity_backtest": round(float(res.equity.iloc[-1]), 2),
        "max_abs_equity_gap": worst["equity"], "max_abs_decide_equity_gap": worst["decide_equity"],
        "decision_mismatch_days": mismatches[:20], "n_decision_mismatch_days": len(mismatches),
        "limit_events_trader": ev_l, "limit_events_backtest": ev_s,
        "trader_emergency_exits": [list(e) for e in emerg],
        "intraday_events": len([e for e in ev_s if not e[1].startswith("close")]),
    }
    out["identical"] = (out["orders_trader"] == out["orders_backtest"] and worst["equity"] <= TOL
                        and worst["decide_equity"] <= TOL and not mismatches and ev_l == ev_s)
    print(f"  replay {name}: identical {out['identical']} | orders {out['orders_trader']}/{out['orders_backtest']} "
          f"| max gap {worst['equity']:.2e} | events {ev_s} | {secs:.0f}s", flush=True)
    return out


REPLAYS = {
    # forced: lowered thresholds so that the window has intraday breaker trips / an intraday halt
    "forced_breaker_5pct": (dict(breaker_drawdown=0.05), "2021-01-01", "2022-12-31"),
    "forced_halt_10pct": (dict(breaker_drawdown=9.9, halt_drawdown=0.10), "2021-01-01", "2021-07-01"),
    "forced_floor_97pct": (dict(breaker_drawdown=9.9, capital_floor=0.97), "2021-01-01", "2021-07-01"),
    # the two windows above turned out to contain no halt at all (kept as run); windows that do, picked
    # from rule-B backtests with the same settings and start dates:
    "forced_halt_6pct": (dict(breaker_drawdown=9.9, halt_drawdown=0.06), "2021-04-01", "2022-04-20"),
    "forced_floor_95pct": (dict(breaker_drawdown=9.9, capital_floor=0.95), "2022-04-01", "2023-10-15"),
    # live settings over the whole history: contains both historical intraday trips
    "live_settings_full": ({}, "2018-01-01", "2026-12-03"),
}


def step_replay(names=None):
    for name, (risk, start, end) in REPLAYS.items():
        if names and name not in names:
            continue
        res = replay(name, rcfg("B", **risk), start, end)
        out = load_out().get("replay", {})  # re-read: other steps may have saved meanwhile
        out[name] = res
        save("replay", out)


# --------------------------------------------------------------------------- step: main comparison
def step_main():
    out = {}
    for rule in "ABC":
        cfg = rcfg(rule)
        row = {"walk_forward": walk_forward(PANEL, cfg, rule)}
        f = bt(PANEL, LIVE, cfg, record=True, enforce_halt=True)
        row["full_fixed"] = summ(f)
        row["full_fixed_2x_costs"] = summ(bt(PANEL, LIVE, cfg, record=True, enforce_halt=True, cost_mult=2.0))
        row["full_fixed_delay_1d"] = summ(bt(PANEL, LIVE, cfg, record=True, enforce_halt=True, exec_delay=1))
        fp = dict(LIVE, **row["walk_forward"]["fitted_params"])
        if fp != LIVE:
            row["full_fitted"] = summ(bt(PANEL, fp, cfg, record=True))
            row["full_fitted_2x_costs"] = summ(bt(PANEL, fp, cfg, record=True, cost_mult=2.0))
            row["full_fitted_delay_1d"] = summ(bt(PANEL, fp, cfg, record=True, exec_delay=1))
        row["after_tax_fixed"] = after_tax(PANEL, LIVE, cfg)
        if rule == "A":
            unenforced = bt(PANEL, LIVE, cfg)
            assert unenforced.equity.equals(f.equity)
            assert round(float(f.equity.iloc[-1]), 2) == 37574.29 and f.n_orders == 2136
        out[rule] = row
        x = row["full_fixed"]
        print(f"  [{rule}] fixed {x['final_equity']} {x['cagr']:.2%} Sharpe {x['sharpe']:.3f} DD {x['max_drawdown']:.1%} "
              f"orders {x['orders']} events {x['events']} | tax {row['after_tax_fixed']}", flush=True)
        save("main", out)


# --------------------------------------------------------------------------- step: six close hours
def step_hours(wf=True):
    tr = importlib.import_module("cryptobot.tranches")
    bars = load_bars(tr)
    out = load_out().get("hours", {})
    for hour in (0, 4, 8, 12, 16, 20):
        sp = shifted(tr, bars, hour)
        row = out.get(str(hour), {})
        for rule in "ABC":
            r = bt(sp, LIVE, rcfg(rule), record=True, enforce_halt=True)
            row.setdefault(rule, {})["full_fixed"] = summ(r, hour)
            if wf:
                row[rule]["walk_forward"] = walk_forward(sp, rcfg(rule), f"{hour:02d}:00 {rule}")
        if hour == 0:
            row["check_A_h0"] = {"cagr": row["A"]["full_fixed"]["cagr"], "orders": row["A"]["full_fixed"]["orders"],
                                 "expected": "16.4%, 2136 (tranches.md)"}
        print(f"  {hour:02d}:00 fixed " + " | ".join(
            f"{k} {row[k]['full_fixed']['cagr']:.2%}/{row[k]['full_fixed']['sharpe']:.3f} {row[k]['full_fixed']['events']}"
            for k in "ABC"), flush=True)
        out[str(hour)] = row
        save("hours", out)
    diff = {}
    for measure in ("full_fixed", "walk_forward") if wf else ("full_fixed",):
        for other in "BC":
            d = {hr: {m: round(out[hr][other][measure][m] - out[hr]["A"][measure][m], 4) for m in ("cagr", "sharpe", "max_drawdown")}
                 for hr in out}
            diff[f"{other}-A {measure}"] = {
                "per_hour": d,
                "cagr_negative_hours": sum(v["cagr"] < 0 for v in d.values()),
                "cagr_zero_hours": sum(v["cagr"] == 0 for v in d.values()),
                "sharpe_negative_hours": sum(v["sharpe"] < 0 for v in d.values()),
                "mean_cagr": round(float(np.mean([v["cagr"] for v in d.values()])), 4),
            }
    out["differences"] = diff
    save("hours", out)
    print("  differences", json.dumps({k: {x: v[x] for x in v if x != "per_hour"} for k, v in diff.items()}), flush=True)


# --------------------------------------------------------------------------- step: injected crashes
SHAPE = {"one_day": "at_once"}


def make_shock4h(orig):
    def shock4h(panel, day, factors, coins=None):
        out = orig(panel, day, factors, coins)
        if "intraday" not in panel:
            return out
        idx = panel["close"].index
        i0 = idx.get_loc(day)
        f_close = np.ones(len(idx))
        f_close[i0:i0 + len(factors)] = factors
        f_close[i0 + len(factors):] = factors[-1]
        f_open = np.ones(len(idx))
        f_open[1:] = f_close[:-1]
        bars = panel["intraday"]["close"].shape[1]
        if len(factors) == 1 and SHAPE["one_day"] == "at_once":
            fc = np.repeat(f_close[:, None], bars, axis=1)          # the whole drop in the first bar
        else:
            steps = np.arange(1, bars + 1)[None, :] / bars          # each bar falls by the same ratio
            fc = f_open[:, None] * (f_close / f_open)[:, None] ** steps
        fo = np.concatenate([f_open[:, None], fc[:, :-1]], axis=1)
        names = list(panel["close"].columns)
        cols = np.arange(len(names)) if coins is None else np.array([names.index(c) for c in coins])
        new = {k: v.copy() for k, v in panel["intraday"].items()}
        new["close"][:, :, cols] *= fc[:, :, None]
        new["open"][:, :, cols] *= fo[:, :, None]
        out["intraday"] = new
        # consistent with the shocked daily candles: first bar's open = open, last bar's close = close
        win = slice(max(i0 - 1, 0), min(i0 + len(factors) + 2, len(idx)))
        for a, b in ((new["close"][win, -1][:, cols], out["close"].to_numpy()[win][:, cols]),
                     (new["open"][win, 0][:, cols], out["open"].to_numpy()[win][:, cols])):
            both = np.isfinite(a) & np.isfinite(b)
            assert np.allclose(a[both], b[both], rtol=1e-9), "4h shock inconsistent with daily shock"
        return out
    return shock4h


def step_crash():
    an = importlib.import_module("cryptobot.analysis")
    strategy = importlib.import_module("cryptobot.strategy")
    weights = bt(PANEL, LIVE, rcfg("A"), record=True).weights
    out = {}
    with mock.patch.object(an, "_shock", make_shock4h(an._shock)):
        for mode in ("at_once", "spread"):
            SHAPE["one_day"] = mode
            for rule in "ABC":
                cfg = rcfg(rule)
                cs = an.crash_scenarios(PANEL, LIVE, cfg, weights)
                out.setdefault("dates", cs["dates"])
                out.setdefault("exposure", cs["exposure"])
                for r in cs["rows"]:
                    if r["shape"] == "gap":
                        key = f"gap_{mode}"
                    elif mode == "at_once":
                        key = r["shape"]
                    else:
                        continue
                    out.setdefault(key, {}).setdefault(rule, {})[r["label"]] = {
                        "avg_loss": round(r["avg_loss"], 4), "worst_loss": round(r["worst_loss"], 4)}
                # per date, all protections on, with the rule's limit events
                shapes = {"gap": [0.65]} if mode == "spread" else {"gap": [0.65], "slow": [0.92 ** (k + 1) for k in range(6)]}
                for shape, factors in shapes.items():
                    key = f"gap_{mode}" if shape == "gap" else "slow"
                    per = []
                    for d in cs["dates"]:
                        day = pd.Timestamp(d)
                        shocked = an._shock(PANEL, day + pd.Timedelta(days=1), factors, None)
                        sig = strategy.compute_signals(shocked, LIVE, cfg["risk"], cfg["regime_coin"])
                        res = bt(shocked, LIVE, cfg, signals=sig, record=False, enforce_halt=True)
                        win = res.equity.loc[day: day + pd.Timedelta(days=60)]
                        ev = [[str(x.date()), bar_time(w), k] for x, w, k in res.limit_events
                              if day <= x <= day + pd.Timedelta(days=60)]
                        per.append({"date": d, "loss": round(float(1 - win.min() / win.iloc[0]), 4), "events": ev})
                    avg = float(np.mean([p["loss"] for p in per]))
                    got = out[key][rule]["All protections on"]["avg_loss"]
                    assert abs(avg - got) < 1e-3, (key, rule, avg, got)
                    out[key][rule]["per_date"] = per
                print(f"  crash {mode} {rule}: " + ", ".join(
                    f"{k} {out[k][rule]['All protections on']['avg_loss']:.1%}" for k in out
                    if k not in ("dates", "exposure") and rule in out[k]), flush=True)
    save("crash", out)


if __name__ == "__main__":
    steps = sys.argv[1:] or ["baseline", "probe", "replay", "main", "hours", "crash"]
    for s in steps:
        name, _, arg = s.partition("=")
        print(f"== {s}", flush=True)
        t = time.time()
        if name == "replay":
            step_replay(arg.split(",") if arg else None)
        elif name == "hours":
            step_hours(wf=arg != "fixed")
        else:
            globals()[f"step_{name}"]()
        print(f"== {s} done in {time.time() - t:.0f}s", flush=True)

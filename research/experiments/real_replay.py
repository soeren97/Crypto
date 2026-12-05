"""Replay the paper trader on real candles, one day at a time, and compare it with the backtest.

Write-up and declared pass/fail bars: real-replay.md. Raw output: real-replay.json.

The trader (cryptobot/trader.py) is driven as in tests/test_core.py::test_trader_replay_equals_backtest:
state in a temporary directory, load_panel returns the real panel cut off at "today", active_params
returns the model.json parameters, _maybe_refit is disabled, and the paper broker's "current price" is
the next day's open. The reference is run_backtest(enforce_halt=True) on the same panel. Both sides'
Engine.decide and both sides' order execution are wrapped (recording only) so every day can be compared:
equity, cash, holdings, orders, fees, target weights, trade masks, breaker/halt/stop state.

Nothing in cryptobot/ is changed and no file in data/ is written (candles are read with update=False).

    python research/experiments/real_replay.py                    # every run, 2 worker processes
    python research/experiments/real_replay.py --only matched     # one run
    python research/experiments/real_replay.py --data <dir>       # market data elsewhere

Without --data the market data is looked for in <repo>/data and then in the data/ folder of any parent
directory (a git worktree under .claude/worktrees/ finds the main checkout's data that way).
"""
from __future__ import annotations

import argparse
import copy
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
ROOT = HERE.parents[1]
OUT = HERE / "real-replay.json"
TOL = 1e-6  # "the same": relative to equity

SHORT = ("2021-06-01", "2023-06-01")
FULL = ("2020-03-04", "2026-12-01")  # walk-forward period, stopping before the holdout (2026-12-02)

# name: (period, gapless opens, min order value, config overrides)
RUNS = {
    "full_as_configured": (FULL, False, 10.0, {}),
    "full_matched": (FULL, True, 0.0, {}),
    "as_configured": (SHORT, False, 10.0, {}),
    "real_open_min0": (SHORT, False, 0.0, {}),
    "gapless_min10": (SHORT, True, 10.0, {}),
    "matched": (SHORT, True, 0.0, {}),
    "matched_no_impact": (SHORT, True, 0.0, {"costs": {"impact": 0.0}}),
    "matched_cash_yield": (SHORT, True, 0.0, {"cash_yield": 0.04}),
    "breaker_as_configured": (SHORT, False, 10.0, {"risk": {"breaker_drawdown": 0.05}}),
    "breaker_matched": (SHORT, True, 0.0, {"risk": {"breaker_drawdown": 0.05}}),
    "halt_as_configured": (SHORT, False, 10.0, {"risk": {"halt_drawdown": 0.15}}),
    "halt_matched": (SHORT, True, 0.0, {"risk": {"halt_drawdown": 0.15}}),
    # Added after the declared runs, because no coin the bot held ever stopped trading in real history:
    # the largest holding on 2021-08-31 has its candles removed from 2021-09-01 on, for both sides.
    "delist_as_configured": (SHORT, False, 10.0, {"_delist": "2021-09-01"}),
}


# --------------------------------------------------------------------------- set-up
def find_data_dir(root: Path) -> Path | None:
    for d in [root, *root.parents]:
        if (d / "data" / "universe.json").exists():
            return d / "data"
    return None


def import_cryptobot(root: Path, data_dir: Path):
    sys.path.insert(0, str(root))
    import cryptobot.backtest
    import cryptobot.broker
    import cryptobot.config
    import cryptobot.data
    import cryptobot.strategy
    import cryptobot.trader
    import cryptobot.universe
    import cryptobot
    assert Path(cryptobot.__file__).resolve().parent.parent == root.resolve(), cryptobot.__file__
    # read market data from data_dir (as harness.py does); load_panel(update=False) never writes
    cryptobot.data.DATA_DIR = data_dir
    cryptobot.universe.UNIVERSE_PATH = data_dir / "universe.json"
    return cryptobot


def gapless(panel: dict) -> dict:
    """Copy of the panel where each open is the previous close wherever both exist."""
    prev = panel["close"].shift(1)
    out = dict(panel)
    out["open"] = panel["open"].where(~(prev.notna() & panel["open"].notna()), prev)
    return out


def delist(cb, panel: dict, cfg: dict, params: dict, date: str, start) -> tuple[dict, str]:
    """Copy of the panel where the backtest's largest holding on the day before `date` has no
    candles from `date` on, as if it had been delisted while held."""
    w = cb.backtest.run_backtest(panel, params, cfg, record=True, enforce_halt=True, start_date=start).weights
    coin = str(w.loc[pd.Timestamp(date) - pd.Timedelta(days=1)].idxmax())
    out = {k: v.copy() for k, v in panel.items()}
    for k, v in out.items():
        v.loc[pd.Timestamp(date):, coin] = False if k == "member" else np.nan
    return out, coin


def merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


# --------------------------------------------------------------------------- recording wrappers
def recording_engine(Engine, store: list):
    class RecEngine(Engine):
        def decide(self, close, score, eligible, vol, cur_w, equity, enforce_halt=True, ret_window=None):
            tw, mask = super().decide(close, score, eligible, vol, cur_w, equity, enforce_halt=enforce_halt,
                                      ret_window=ret_window)
            store.append(dict(equity=float(equity), tw=tw.copy(), mask=np.asarray(mask).copy(),
                              cooldown=self.cooldown, trips=self.breaker_trips, halted=self.halted,
                              halt_hit=self.halt_hit, stop_cd=self.stop_cd.copy(), hwm=self.hwm,
                              breaker_peak=self.breaker_peak))
            return tw, mask
    return RecEngine


def run_trader(cb, panel, cfg, params, first, last):
    """Trader, one run_once per day t in [first, last). Returns per-cycle records."""
    trader_mod = cb.trader
    O = panel["open"].to_numpy()
    coins = list(panel["close"].columns)
    dates = panel["close"].index
    today = {"t": first}
    decides, execs, alerts = [], {}, []

    class ReplayBroker(cb.broker.PaperBroker):
        def prices(self, names):  # "now" = the next day's open; a coin without one has no ticker
            row = O[today["t"] + 1]
            return {c: float(row[coins.index(c)]) for c in names if np.isfinite(row[coins.index(c)])}

        def execute(self, cash, units, px, tw, mask, coins_, **kw):
            cash, units, fills = super().execute(cash, units, px, tw, mask, coins_, **kw)
            execs[today["t"]] = dict(cash=float(cash), units=np.asarray(units, dtype=float).copy(), fills=list(fills))
            return cash, units, fills

    def send(level, title, detail="", **_):
        alerts.append({"date": str(dates[today["t"]].date()), "level": level, "title": title, "detail": detail})

    log = logging.getLogger("cryptobot")
    if not log.handlers:
        log.addHandler(logging.NullHandler())  # else setup_logging opens state/bot.log
    env = {k: v for k, v in os.environ.items() if k not in ("CRYPTOBOT_ALERT_URL", "CRYPTOBOT_HEARTBEAT_URL")}
    cycles = []
    with tempfile.TemporaryDirectory() as tmp, \
            mock.patch.dict(os.environ, env, clear=True), \
            mock.patch.object(trader_mod, "STATE_DIR", Path(tmp)), \
            mock.patch.object(trader_mod, "load_panel", lambda c, update=True: {k: v.iloc[: today["t"] + 1] for k, v in panel.items()}), \
            mock.patch.object(trader_mod, "active_params", lambda c: (dict(params), {"fitted_at": "replay"})), \
            mock.patch.object(trader_mod.Trader, "_maybe_refit", lambda self, p: None), \
            mock.patch.object(trader_mod, "make_broker", lambda c: ReplayBroker(c)), \
            mock.patch.object(trader_mod, "Engine", recording_engine(cb.strategy.Engine, decides)), \
            mock.patch.object(trader_mod.alerts, "send", send):
        bot = trader_mod.Trader(cfg)
        bot.clock = lambda: dates[today["t"]]
        t0 = time.time()
        for t in range(first, last):
            today["t"] = t
            n_dec = len(decides)
            out = bot.run_once()
            assert len(decides) == n_dec + 1 and t in execs, f"cycle {dates[t].date()}: {out}"
            cycles.append(dict(out=out, engine=copy.deepcopy(bot.state["engine"])))
            if (t - first) % 250 == 249:
                print(f"    {dates[t].date()}  {t - first + 1}/{last - first} cycles  {time.time() - t0:.0f}s", flush=True)
    return decides, execs, cycles, alerts


def run_reference(cb, panel, cfg, params, first, last):
    bt = cb.backtest
    decides, rebals = [], []
    real_rebalance = bt.rebalance

    def rebalance(cash, units, *a, **kw):
        cash, units, fills = real_rebalance(cash, units, *a, **kw)
        rebals.append(dict(day=first + len(decides), cash=float(cash), units=units.copy(), fills=list(fills)))
        return cash, units, fills

    with mock.patch.object(bt, "Engine", recording_engine(cb.strategy.Engine, decides)), \
            mock.patch.object(bt, "rebalance", rebalance):
        res = bt.run_backtest({k: v.iloc[: last + 1] for k, v in panel.items()}, params, cfg, record=False,
                              enforce_halt=True, start_date=panel["close"].index[first])
    assert len(decides) == last - first + 1
    return res, decides, {r["day"]: r for r in rebals}


# --------------------------------------------------------------------------- comparison
def compare(name, spec, panel, cfg, params, first, last, live, ref) -> dict:
    (start, end), is_gapless, min_order, over = spec
    decides_l, execs, cycles, alerts = live
    res, decides_s, rebals = ref
    coins = list(panel["close"].columns)
    dates = panel["close"].index
    Cff = panel["close"].ffill().to_numpy()
    r = float(cfg.get("cash_yield", 0.0)) / 365.0
    eq_s = res.equity
    capital = float(cfg["initial_capital"])

    def fill_set(fills):
        return sorted((coins[f[0]], "buy" if f[1] > 0 else "sell") for f in fills)

    rows = []
    first_numeric = first_decision = None
    decision_days = []
    for t in range(first, last):
        d = t + 1
        ex, rb = execs[t], rebals.get(d, dict(cash=None, units=None, fills=[]))
        dl, ds = decides_l[t - first], decides_s[t - first]
        eq_live = ex["cash"] * (1 + r) + float(np.sum(np.where(ex["units"] > 0, ex["units"] * np.nan_to_num(Cff[d]), 0.0)))
        eq_sim = float(eq_s.loc[dates[d]])
        hold_gap = float(np.sum(np.abs(ex["units"] - rb["units"]) * np.nan_to_num(Cff[d]))) / eq_sim
        fees_l = sum(f[3] for f in ex["fills"])
        fees_s = sum(f[3] for f in rb["fills"])
        row = dict(
            date=str(dates[d].date()), eq_live=eq_live, eq_sim=eq_sim, eq_gap=eq_live / eq_sim - 1,
            cash_gap=(ex["cash"] - rb["cash"]) / eq_sim, hold_gap=hold_gap,
            orders_live=len(ex["fills"]), orders_sim=len(rb["fills"]), fees_live=fees_l, fees_sim=fees_s,
            decide_eq_gap=dl["equity"] / ds["equity"] - 1,
            trips_live=dl["trips"], trips_sim=ds["trips"], halted_live=dl["halted"], halted_sim=ds["halted"],
            cooldown_live=dl["cooldown"], cooldown_sim=ds["cooldown"],
        )
        rows.append(row)
        numeric_off = (abs(row["eq_gap"]) > TOL or abs(row["cash_gap"]) > TOL or hold_gap > TOL
                       or abs(fees_l - fees_s) > TOL * eq_sim)
        reasons = []
        if not np.array_equal(dl["mask"], ds["mask"]):
            reasons.append("trade mask: " + ", ".join(f"{coins[i]} live={bool(dl['mask'][i])} bt={bool(ds['mask'][i])}"
                                                    for i in np.nonzero(dl["mask"] != ds["mask"])[0]))
        if not np.array_equal(dl["tw"] > 1e-12, ds["tw"] > 1e-12):
            reasons.append("coins targeted differ")
        if fill_set(ex["fills"]) != fill_set(rb["fills"]):
            only_l = sorted(set(fill_set(ex["fills"])) - set(fill_set(rb["fills"])))
            only_s = sorted(set(fill_set(rb["fills"])) - set(fill_set(ex["fills"])))
            reasons.append(f"orders differ: only trader {only_l}, only backtest {only_s}")
        for k in ("cooldown", "trips", "halted"):
            if dl[k] != ds[k]:
                reasons.append(f"{k} live={dl[k]} bt={ds[k]}")
        if not np.array_equal(dl["stop_cd"], ds["stop_cd"]):
            reasons.append("stop cool-downs differ: " + ", ".join(coins[i] for i in np.nonzero(dl["stop_cd"] != ds["stop_cd"])[0]))
        if numeric_off and first_numeric is None:
            first_numeric = dict(row, decision_reasons=reasons)
        if reasons:
            detail = dict(
                decision_day=str(dates[t].date()), fill_day=row["date"], reasons=reasons,
                equity_to_engine_live=dl["equity"], equity_to_engine_bt=ds["equity"],
                eq_gap_before=rows[-2]["eq_gap"] if len(rows) > 1 else 0.0,
                fills_live=[(coins[f[0]], f[1] * f[2]) for f in ex["fills"]],
                fills_bt=[(coins[f[0]], f[1] * f[2]) for f in rb["fills"]],
                tw_live={coins[i]: float(dl["tw"][i]) for i in np.nonzero((dl["tw"] > 0) | (ds["tw"] > 0))[0]},
                tw_bt={coins[i]: float(ds["tw"][i]) for i in np.nonzero((dl["tw"] > 0) | (ds["tw"] > 0))[0]},
            )
            decision_days.append(detail)
            if first_decision is None:
                first_decision = detail

    df = pd.DataFrame(rows).set_index("date")
    eq_l = pd.concat([pd.Series([capital], index=[str(dates[first].date())]), df["eq_live"]])
    eq_b = pd.concat([pd.Series([float(eq_s.iloc[0])], index=[str(dates[first].date())]), df["eq_sim"]])
    ret_gap = eq_l.pct_change().dropna() - eq_b.pct_change().dropna()
    years = (dates[last] - dates[first]).days / 365.25

    def event_days(dec, key):
        out, prev = [], 0
        for i, x in enumerate(dec[: last - first]):
            if int(x[key]) > prev:
                out.append(str(dates[first + i].date()))
            prev = int(x[key])
        return out

    def stop_events(dec):
        n = 0
        for a, b in zip(dec[: last - first - 1], dec[1: last - first]):
            n += int(np.sum(b["stop_cd"] > a["stop_cd"]))  # a stop sets the cool-down; it otherwise only falls
        return n

    trips_l, trips_s = event_days(decides_l, "trips"), event_days(decides_s, "trips")
    halt_l, halt_s = event_days(decides_l, "halted"), event_days(decides_s, "halted")
    summary = dict(
        final_equity_live=float(df["eq_live"].iloc[-1]), final_equity_bt=float(df["eq_sim"].iloc[-1]),
        final_gap=float(df["eq_live"].iloc[-1] / df["eq_sim"].iloc[-1] - 1),
        max_abs_daily_gap=float(df["eq_gap"].abs().max()),
        max_abs_daily_gap_date=str(df["eq_gap"].abs().idxmax()),
        tracking_error_per_year=float(ret_gap.std() * math.sqrt(365)),
        return_live=float(df["eq_live"].iloc[-1] / capital - 1), return_bt=float(df["eq_sim"].iloc[-1] / float(eq_s.iloc[0]) - 1),
        orders_live=int(df["orders_live"].sum()), orders_bt=int(df["orders_sim"].sum()),
        fees_live=float(df["fees_live"].sum()), fees_bt=float(df["fees_sim"].sum()),
        breaker_trip_days_live=trips_l, breaker_trip_days_bt=trips_s,
        halt_days_live=halt_l, halt_days_bt=halt_s,
        stop_events_live=stop_events(decides_l), stop_events_bt=stop_events(decides_s),
        decide_equity_max_abs_gap=float(df["decide_eq_gap"].abs().max()),
        days=len(df), days_with_decision_difference=len(decision_days),
        days_equity_beyond_tol=int((df["eq_gap"].abs() > TOL).sum()),
        identical_within_tol=first_numeric is None and not decision_days,
        backtest_n_orders_check=int(res.n_orders), backtest_fees_check=float(res.fees),
    )

    def near(a, b):
        return len(a) == len(b) and all(abs((pd.Timestamp(x) - pd.Timestamp(y)).days) <= 1 for x, y in zip(a, b))

    summary["bars"] = dict(
        final_gap_below_0_5pct=abs(summary["final_gap"]) < 0.005,
        tracking_error_below_0_5pct=summary["tracking_error_per_year"] < 0.005,
        no_day_beyond_1pct=summary["max_abs_daily_gap"] < 0.01,
        same_breaker_trips=near(trips_l, trips_s),
        same_halts=near(halt_l, halt_s),
        orders_within_5pct=abs(summary["orders_live"] / max(summary["orders_bt"], 1) - 1) <= 0.05,
        fees_within_2pct=abs(summary["fees_live"] / max(summary["fees_bt"], 1e-9) - 1) <= 0.02,
    )
    summary["bars_all_pass"] = all(summary["bars"].values())
    # coins whose data ends inside the period, and whether either side held them on their last day
    last_day = panel["close"].apply(lambda s: s.last_valid_index())
    ended = []
    for c, ld in last_day.items():
        if ld is not None and dates[first] <= ld < dates[last]:
            t = dates.get_loc(ld)
            i = coins.index(c)
            ended.append(dict(coin=c, last_candle=str(ld.date()),
                              held_live=bool(execs[t - 1]["units"][i] > 0) if t - 1 in execs else False,
                              held_bt=bool(rebals[t]["units"][i] > 0) if t in rebals else False))
    monthly = df.groupby(df.index.str[:7]).last()[["eq_live", "eq_sim", "eq_gap"]]
    return dict(
        run=name, period=[str(dates[first].date()), str(dates[last].date())], gapless_opens=is_gapless,
        min_order_value=min_order, overrides=over, costs=cfg["costs"], cash_yield=cfg.get("cash_yield", 0.0),
        risk={k: cfg["risk"][k] for k in ("breaker_drawdown", "breaker_cooldown_days", "halt_drawdown", "capital_floor")},
        params=params, summary=summary, alerts=alerts,
        first_numeric_divergence=first_numeric, first_decision_divergence=first_decision,
        decision_differences=decision_days[:40], coins_ending_in_period=ended,
        monthly={m: {k: round(float(v), 8) for k, v in row.items()} for m, row in monthly.iterrows()},
        gap_quantiles={q: float(df["eq_gap"].abs().quantile(q)) for q in (0.5, 0.9, 0.99)},
    )


# --------------------------------------------------------------------------- driver
_CACHE: dict = {}


def run_one(args) -> dict:
    name, root, data_dir, period = args
    t0 = time.time()
    if "cb" not in _CACHE:
        cb = import_cryptobot(Path(root), Path(data_dir))
        cfg = cb.config.load_config(Path(root) / "config.json")
        _CACHE.update(cb=cb, cfg=cfg, panel=cb.data.load_panel(cfg, update=False))
    cb, base_cfg, real_panel = _CACHE["cb"], _CACHE["cfg"], _CACHE["panel"]
    spec = RUNS[name]
    if period:
        spec = (tuple(period), *spec[1:])
    (start, end), is_gapless, min_order, over = spec
    over = dict(over)
    delist_date = over.pop("_delist", None)
    cfg = merge(base_cfg, over)
    cfg["live"]["min_order_value"] = min_order
    cfg["live"]["mode"] = "paper"
    params = json.loads((Path(root) / "model.json").read_text(encoding="utf-8"))["params"]
    panel = gapless(real_panel) if is_gapless else real_panel
    delisted = None
    if delist_date:
        panel, delisted = delist(cb, panel, cfg, params, delist_date, start)
        print(f"[{name}] {delisted} has no candles from {delist_date}", flush=True)
    dates = panel["close"].index
    first, last = int(dates.get_loc(pd.Timestamp(start))), int(dates.get_loc(pd.Timestamp(end)))
    print(f"[{name}] {start} -> {end}: {last - first} cycles", flush=True)
    live = run_trader(cb, panel, cfg, params, first, last)
    ref = run_reference(cb, panel, cfg, params, first, last)
    out = compare(name, spec, panel, cfg, params, first, last, live, ref)
    if delisted:
        out["delisted"] = dict(coin=delisted, first_missing_day=delist_date)
    out["seconds"] = round(time.time() - t0, 1)
    s = out["summary"]
    print(f"[{name}] done in {out['seconds']}s: final gap {s['final_gap']:+.2e}, max daily gap {s['max_abs_daily_gap']:.2e}, "
          f"decision-difference days {s['days_with_decision_difference']}, orders {s['orders_live']}/{s['orders_bt']}, "
          f"trips {len(s['breaker_trip_days_live'])}/{len(s['breaker_trip_days_bt'])}, "
          f"halts {len(s['halt_days_live'])}/{len(s['halt_days_bt'])}", flush=True)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--data", default=None)
    ap.add_argument("--only", default=None, help="comma-separated run names")
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--period", default=None, help="start,end: override the period (quick checks; use with --out)")
    a = ap.parse_args()
    root = Path(a.root).resolve()
    data_dir = Path(a.data) if a.data else find_data_dir(root)
    if data_dir is None or not (data_dir / "universe.json").exists():
        raise SystemExit("no market data found (data/universe.json); pass --data")
    names = a.only.split(",") if a.only else list(RUNS)
    out_path = Path(a.out)
    results = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() and a.only else {}
    period = a.period.split(",") if a.period else None
    tasks = [(n, str(root), str(data_dir), period) for n in names]

    def save(res):
        results[res["run"]] = res
        ordered = {k: results[k] for k in RUNS if k in results}
        out_path.write_text(json.dumps(ordered, indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o)),
                            encoding="utf-8")

    if a.jobs > 1 and len(tasks) > 1:
        import multiprocessing as mp
        with mp.get_context("spawn").Pool(min(a.jobs, len(tasks))) as pool:
            for res in pool.imap_unordered(run_one, tasks):
                save(res)
    else:
        for t in tasks:
            save(run_one(t))
    print(f"saved {out_path}")


if __name__ == "__main__":
    main()

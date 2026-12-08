"""Edge-case scenarios and invariants on synthetic price paths (no network, no market data).

Each scenario runs the backtest with spies on the Engine and on rebalance(); the ones
marked "replay" also feed the unattended trader one daily candle per cycle with the
paper broker, and require it to match the backtest (run with enforce_halt=True,
because the trader always enforces the hard halt).

Invariants checked wherever they apply:

* cash >= 0 and units >= 0 after every rebalance; no fill at a non-finite or
  non-positive price; a rebalance never adds value at the prices it trades at.
* equity is finite and positive every day.
* Engine targets are finite and >= 0; every coin it trades gets a target <= max_weight
  and the traded targets sum to <= max_exposure.
* Right after each rebalance (valued at the fill prices, against equity before the
  trades): a traded coin sits at or below its target. A coin the rebalance band left
  untouched keeps the weight it drifted to, so it may sit up to
  max(0.01, rebalance_band x max_weight) above max_weight (0.3125 with the defaults),
  and total exposure may exceed max_exposure by that allowance per untouched coin.
  In these panels a fill happens at the price the decision saw (open = previous
  close), so no further drift is allowed, except in the overnight-gap scenario.
* Hindsight: on no day does equity grow by more than the best single coin's move
  that day (overnight, then open to close), or 0 if every coin fell.
* A hard halt stays in force until `resume`; a breaker pause lasts exactly
  breaker_cooldown_days decisions after the trip day.
* A coin whose data ends is sold at its last close and never bought again.

Run with:  python -m unittest discover -s tests -v
"""
import contextlib
import copy
import io
import json
import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

from cryptobot import backtest as backtest_mod
from cryptobot import broker as broker_mod
from cryptobot import data as data_mod
from cryptobot import strategy
from cryptobot import trader as trader_mod
from cryptobot.backtest import run_backtest
from cryptobot.strategy import Engine, impact_factors
from cryptobot.universe import membership, split_at_gaps

from test_core import make_cfg

logging.getLogger("cryptobot").addHandler(logging.NullHandler())  # keeps setup_logging from creating state/

COINS = ("BTC", "AAA", "BBB", "CCC")
FIELDS = ("open", "high", "low", "close", "volume", "quote_volume")
EPS = 1e-9


# --------------------------------------------------------------------------- price paths
def trend_returns(days=420, n=4, seed=0, drift=0.003, vol=0.012):
    """Calm uptrend: the strategy is close to fully invested (about max_exposure)."""
    return np.random.default_rng(seed).normal(drift, vol, size=(days, n))


def close_from_returns(rets, coins=COINS):
    idx = pd.date_range("2020-01-01", periods=len(rets), freq="D")
    return pd.DataFrame(100.0 * np.cumprod(1.0 + rets, axis=0), index=idx, columns=list(coins))


def panel_from_close(close, turnover=1e9):
    """OHLCV panel in which each day opens at the previous close and a missing day
    is missing in every field (a gap, not a phantom candle)."""
    close = close.astype(float)
    open_ = close.shift(1)
    open_.iloc[0] = close.iloc[0]
    open_ = open_.where(close.notna())
    volume = pd.DataFrame(float(turnover), index=close.index, columns=close.columns).where(close.notna())
    return {"open": open_, "high": close.copy(), "low": close.copy(), "close": close,
            "volume": volume.copy(), "quote_volume": volume}


def blank(panel, coin, rows):
    """The coin has no candle at all on these rows, and the first candle after a hole has
    no known open either (so 'now' for the trader and the fill price for the backtest are
    both the last close, as when the price did not move during the hole)."""
    for f in FIELDS:
        panel[f].iloc[rows, panel[f].columns.get_loc(coin)] = np.nan
    c = panel["close"][coin]
    after_hole = c.shift(1).isna()
    after_hole.iloc[0] = False
    panel["open"].loc[after_hole, coin] = np.nan
    return panel


def base_panel(seed=0, days=420, **kw):
    return panel_from_close(close_from_returns(trend_returns(days, seed=seed, **kw)))


def pos(panel, date):
    return int(panel["close"].index.get_loc(date))


# --------------------------------------------------------------------------- spies
class Spy:
    def __init__(self):
        self.decisions: list = []
        self.rebalances: list = []


@contextlib.contextmanager
def spying():
    """Records every Engine.decide and every rebalance() call in the backtest and the paper broker."""
    spy = Spy()
    real_rebalance = strategy.rebalance

    def rebalance(cash, units, px, tw, mask, fee, slip, min_order=0.0, impact=None):
        out = real_rebalance(cash, units, px, tw, mask, fee, slip, min_order, impact=impact)
        spy.rebalances.append({"cash_in": float(cash), "units_in": np.array(units, dtype=float),
                               "px": np.array(px, dtype=float), "tw": np.array(tw, dtype=float),
                               "mask": np.array(mask, dtype=bool), "impact": impact,
                               "cash": float(out[0]), "units": np.array(out[1], dtype=float), "fills": list(out[2])})
        return out

    class SpyEngine(Engine):
        def decide(self, close, score, eligible, vol, cur_w, equity, enforce_halt=True, ret_window=None):
            before = (self.halted, self.cooldown, self.breaker_trips)
            tw, mask = super().decide(close, score, eligible, vol, cur_w, equity, enforce_halt, ret_window)
            spy.decisions.append({"equity": float(equity), "cur_w": np.array(cur_w, dtype=float),
                                  "tw": np.array(tw, dtype=float), "mask": np.array(mask, dtype=bool),
                                  "halted_before": before[0], "cooldown_before": before[1], "trips_before": before[2],
                                  "halted": self.halted, "cooldown": self.cooldown, "trips": self.breaker_trips,
                                  "halt_hit": self.halt_hit})
            return tw, mask

    with mock.patch.object(backtest_mod, "rebalance", rebalance), \
            mock.patch.object(broker_mod, "rebalance", rebalance), \
            mock.patch.object(backtest_mod, "Engine", SpyEngine), \
            mock.patch.object(trader_mod, "Engine", SpyEngine):
        yield spy


def run_bt(panel, cfg, **kw):
    """Backtest with spies. Decision j is made at the close of row start+j and filled at row start+j+1."""
    with spying() as spy:
        res = run_backtest(panel, cfg["params"], cfg, **kw)
    start = pos(panel, res.equity.index[0])
    for j, d in enumerate(spy.decisions):
        d["t"] = start + j
    for j, r in enumerate(spy.rebalances):
        r["t"] = start + j + 1 + int(kw.get("exec_delay", 0))
    return res, spy


# --------------------------------------------------------------------------- invariants
def check_decisions(tc, spy, cfg):
    risk = cfg["risk"]
    for d in spy.decisions:
        tw, mask = d["tw"], d["mask"]
        tc.assertTrue(np.isfinite(tw).all(), "non-finite target weight")
        tc.assertTrue((tw >= 0).all(), "negative target weight")
        tc.assertTrue((tw[mask] <= risk["max_weight"] + EPS).all(), f"target above max_weight: {tw}")
        tc.assertLessEqual(float(tw[mask].sum()), risk["max_exposure"] + EPS, f"targets above max_exposure: {tw}")


def check_rebalances(tc, spy, cfg, drift=0.0):
    """drift: extra weight allowed for coins left untouched, when prices moved between decision and fill."""
    risk = cfg["risk"]
    allowance = max(0.01, risk["rebalance_band"] * risk["max_weight"])
    for r in spy.rebalances:
        px, units_in, units = r["px"], r["units_in"], r["units"]
        tc.assertGreaterEqual(r["cash"], -EPS, "cash went negative")
        tc.assertTrue(np.isfinite(r["cash"]))
        tc.assertTrue((units >= 0).all() and np.isfinite(units).all(), f"bad units {units}")
        for i, qty, exec_px, fee in r["fills"]:
            tc.assertTrue(np.isfinite(px[i]) and px[i] > 0, f"order at price {px[i]}")
            tc.assertTrue(np.isfinite(exec_px) and exec_px > 0, f"fill at price {exec_px}")
            tc.assertTrue(np.isfinite(qty) and qty != 0)
            tc.assertTrue(np.isfinite(fee) and fee >= 0)
            tc.assertTrue(r["mask"][i], "traded a coin the Engine left untouched")
            tc.assertLessEqual(exec_px, 1.5 * px[i] + EPS)   # slippage incl. impact is capped at 50%
            tc.assertGreaterEqual(exec_px, 0.5 * px[i] - EPS)
        ok = np.isfinite(px) & (px > 0)
        before = r["cash_in"] + float(np.sum(np.where(ok, units_in * np.where(ok, px, 0), 0)))
        val = np.where(ok, units * np.where(ok, px, 0), 0.0)
        after = r["cash"] + float(val.sum())
        tc.assertLessEqual(after, before * (1 + EPS) + EPS, "a rebalance created value")
        if before <= 0:
            continue
        w = val / before
        mask, tw = r["mask"], r["tw"]
        tc.assertTrue((w[mask] <= tw[mask] + 1e-9).all(), f"traded coin above its target: {w} vs {tw}")
        untouched = ~mask & (units > 0)
        tc.assertTrue((w[untouched] <= risk["max_weight"] + allowance + drift + 1e-9).all(), f"untouched coin weight {w}")
        tc.assertLessEqual(float(w.sum()), min(1.0, risk["max_exposure"] + (allowance + drift) * int(untouched.sum())) + 1e-9,
                           f"exposure right after rebalance {w.sum():.4f}")


def check_equity(tc, equity):
    e = equity.to_numpy()
    tc.assertTrue(np.isfinite(e).all(), "NaN/inf in equity")
    tc.assertTrue((e > 0).all(), "equity not positive")


def check_hindsight(tc, panel, equity):
    """Daily growth never beats the best single coin (or cash) over that day: overnight from
    the last close to the open (the last close if no open), then from the open to the close."""
    C = panel["close"].ffill().to_numpy()
    O = panel["open"].to_numpy()
    rows = panel["close"].index.get_indexer(equity.index)
    prev, c = C[rows[:-1]], C[rows[1:]]
    o = np.where(np.isfinite(O[rows[1:]]), O[rows[1:]], prev)
    with np.errstate(all="ignore"):
        g1, g2 = o / prev, c / o
    g1, g2 = np.where(np.isfinite(g1), g1, 1.0), np.where(np.isfinite(g2), g2, 1.0)
    bound = np.maximum(1.0, g1.max(axis=1)) * np.maximum(1.0, g2.max(axis=1))
    e = equity.to_numpy()
    bad = np.nonzero(e[1:] / e[:-1] > bound * (1 + 1e-9))[0]
    tc.assertEqual(len(bad), 0, f"equity beat perfect hindsight on {[str(equity.index[k + 1].date()) for k in bad[:3]]}")


def check_all(tc, panel, cfg, res, spy, drift=0.0):
    tc.assertGreater(res.n_orders, 0, "scenario should trade, or the checks below are vacuous")
    check_decisions(tc, spy, cfg)
    check_rebalances(tc, spy, cfg, drift)
    check_equity(tc, res.equity)
    check_hindsight(tc, panel, res.equity)


def check_halt_holds(tc, spy):
    """Once halted (enforced), every later decision is all-cash and no later fill is a buy."""
    first = next((j for j, d in enumerate(spy.decisions) if d["halted"]), None)
    if first is None:
        return None
    for d in spy.decisions[first:]:
        tc.assertTrue(d["halted"])
        tc.assertEqual(float(d["tw"].sum()), 0.0)
    for r in spy.rebalances[first:]:
        tc.assertFalse(any(q > 0 for _, q, _, _ in r["fills"]), "bought while halted")
    return first


def check_breaker(tc, spy, cfg):
    """After a trip, targets are zero on the trip day and the next breaker_cooldown_days
    decisions (the cooldown counts down to 0), then the pause is over."""
    cd = int(cfg["risk"]["breaker_cooldown_days"])
    D = spy.decisions
    trips = [j for j, d in enumerate(D) if d["trips"] > d["trips_before"]]
    for j in trips:
        tc.assertEqual(D[j]["cooldown"], cd)
        tc.assertEqual(float(D[j]["tw"].sum()), 0.0)
        for m in range(1, cd + 1):
            if j + m >= len(D) or D[j + m]["halted"]:
                break
            tc.assertEqual(D[j + m]["cooldown"], cd - m)
            tc.assertEqual(float(D[j + m]["tw"].sum()), 0.0)
        for r in spy.rebalances[j: j + cd + 1]:
            tc.assertFalse(any(q > 0 for _, q, _, _ in r["fills"]), "bought during a breaker pause")
        nxt = j + cd + 1
        if nxt < len(D) and not D[nxt]["halted"]:
            tc.assertEqual(D[nxt]["cooldown_before"], 0, "pause longer than breaker_cooldown_days")
            tc.assertEqual(D[nxt]["trips"], D[nxt]["trips_before"], "re-tripped right after a pause spent in cash")
    return trips


def weights_after_fill(spy, coin_i):
    """{row: weight of coin i right after the fill on that row} for the backtest."""
    out = {}
    for r in spy.rebalances:
        ok = np.isfinite(r["px"])
        eq = r["cash"] + float(np.sum(np.where(ok, r["units"] * np.nan_to_num(r["px"]), 0)))
        out[r["t"]] = r["units"][coin_i] * r["px"][coin_i] / eq if eq > 0 else 0.0
    return out


# --------------------------------------------------------------------------- trader replay
class Replay:
    """Runs the real Trader (paper broker) one closed candle per cycle on a synthetic panel.

    "Now" prices are the next day's open, which in these panels equals the close the
    decision saw; a coin with no open is left out, so the trader falls back to its
    last close, as the backtest does."""

    def __init__(self, panel, cfg):
        self.panel, self.cfg = panel, cfg
        self.t = 0
        self.view = None  # optional override of what load_panel returns this cycle
        self.equity: dict = {}
        self.units: dict = {}  # holdings after the cycle that processed row t

    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        replay, panel = self, self.panel
        last = len(panel["close"]) - 1

        class ReplayBroker(broker_mod.PaperBroker):
            def prices(self, names):
                t = min(replay.t + 1, last)
                out = {c: float(panel["open"][c].iloc[t]) for c in names}
                return {c: p for c, p in out.items() if np.isfinite(p)}

        env = {k: v for k, v in os.environ.items() if k not in ("CRYPTOBOT_ALERT_URL", "CRYPTOBOT_HEARTBEAT_URL")}
        self.patches = [
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(trader_mod, "STATE_DIR", self.dir),
            mock.patch.object(trader_mod, "MODEL_PATH", self.dir / "model.json"),
            mock.patch.object(trader_mod, "load_panel", lambda c, update=True, **kw: replay._view()),
            mock.patch.object(trader_mod, "active_params", lambda c: (dict(c["params"]), {"fitted_at": "x", "params": c["params"]})),
            mock.patch.object(trader_mod.Trader, "_maybe_refit", lambda self, p, *a: None), mock.patch.object(trader_mod.Trader, "_refit_reason", lambda self: None),
            mock.patch.object(trader_mod, "make_broker", lambda c: ReplayBroker(c)),
        ]
        for p in self.patches:
            p.start()
        self.new_bot()
        return self

    def __exit__(self, *exc):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def _view(self):
        if self.view is not None:
            return self.view
        return {k: v.iloc[: self.t + 1] for k, v in self.panel.items()}

    def new_bot(self):
        """A fresh process: reads the state file (as after `resume`)."""
        self.bot = trader_mod.Trader(self.cfg)
        self.bot.clock = lambda: self.panel["close"].index[self.t]
        return self.bot

    def step(self, t):
        self.t = t
        out = self.bot.run_once()
        nxt = self.panel["close"].ffill().iloc[min(t + 1, len(self.panel["close"]) - 1)]
        st = self.bot.state
        self.equity[t + 1] = st["cash"] + sum(u * float(nxt[c]) for c, u in st["units"].items())
        self.units[t] = dict(st["units"])
        return out

    def state_file(self):
        return json.loads((self.dir / f"{self.cfg['live']['mode']}.json").read_text(encoding="utf-8"))

    def alerts(self):
        path = self.dir / "alerts.log"
        return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def replay_cfg(**risk):
    cfg = make_cfg()
    cfg["live"]["min_order_value"] = 0.0  # the backtest has no minimum order
    cfg["risk"].update(risk)
    return cfg


class ReplayCase(unittest.TestCase):
    def assert_replay_matches(self, panel, cfg, first, last):
        """Trader replay with spies; checks the invariants on its own orders and that its
        equity equals the backtest's (enforce_halt=True) on every day."""
        with spying() as spy, Replay(panel, cfg) as rp:
            for t in range(first, last):
                rp.step(t)
                for c, u in rp.bot.state["units"].items():
                    self.assertGreater(u, 0)
                self.assertGreaterEqual(rp.bot.state["cash"], 0.0)
        self.assertGreater(sum(len(r["fills"]) for r in spy.rebalances), 0, "the replay should trade")
        check_decisions(self, spy, cfg)
        check_rebalances(self, spy, cfg)
        sim = run_backtest(panel, cfg["params"], cfg, record=False, enforce_halt=True,
                           start_date=panel["close"].index[first]).equity
        self.assertGreater(len(rp.equity), 0)
        for t, eq in rp.equity.items():
            self.assertAlmostEqual(eq, float(sim.loc[panel["close"].index[t]]), delta=1e-6 * eq,
                                   msg=f"trader and backtest differ on {panel['close'].index[t].date()}")
        return rp, spy

    def assert_waits_for_regime_candle(self, panel, cfg, first, hole, last):
        """Replay across days with no regime-coin (BTC) candle. The trader must match the backtest up
        to the hole; on a hole day do nothing (no order, holdings untouched, the day not marked as
        done), since its candle may only be late; and handle the days once BTC's candle is in."""
        dates = panel["close"].index
        hole = list(hole)
        with spying() as spy, Replay(panel, cfg) as rp:
            for t in range(first, last):
                n, before = len(spy.rebalances), dict(rp.bot.state["units"])
                rp.step(t)
                done = rp.bot.state["last_candle"]
                if t in hole:
                    self.assertEqual(len(spy.rebalances), n, f"traded on {dates[t].date()} without a BTC candle")
                    self.assertEqual(rp.bot.state["units"], before)
                    self.assertEqual(done, str(dates[hole[0] - 1].date()), "a day without BTC was marked as done")
                else:
                    self.assertEqual(done, str(dates[t].date()))
        check_decisions(self, spy, cfg)
        check_rebalances(self, spy, cfg)
        sim = run_backtest(panel, cfg["params"], cfg, record=False, enforce_halt=True, start_date=dates[first]).equity
        for t in range(first, hole[0]):  # identical up to and including the first day of the hole
            self.assertAlmostEqual(rp.equity[t + 1], float(sim.loc[dates[t + 1]]), delta=1e-6 * rp.equity[t + 1],
                                   msg=f"trader and backtest differ on {dates[t + 1].date()}")
        return rp, spy


# =========================================================================== scenarios
class MissingData(ReplayCase):
    def test_missing_days_for_one_held_coin(self):
        cfg = make_cfg()
        panel = base_panel(seed=1)
        blank(panel, "AAA", slice(330, 335))  # five days without a candle
        res, spy = run_bt(panel, cfg)
        check_all(self, panel, cfg, res, spy)
        w = res.weights["AAA"].to_numpy()
        start = pos(panel, res.equity.index[0])
        self.assertGreater(w[329 - start], 0.05, "AAA should be held when its data stops")
        last = float(panel["close"]["AAA"].iloc[329])
        # while it has no candle it is valued, and any order is priced, at its last close
        for r in spy.rebalances:
            if 330 <= r["t"] <= 335:
                self.assertEqual(r["px"][1], last)
        self.assert_replay_matches(panel, replay_cfg(), 320, 345)

    def test_missing_days_for_btc_the_regime_coin(self):
        """Characterisation: one hole in BTC's history blanks every regime moving average
        (rolling windows need all their days), so the strategy sells everything and stays in
        cash for at least the shortest regime window (50 days). Fails safe; reported as a finding.
        Live, the trader cannot tell a hole from a late candle, so it waits out the hole days and
        acts once BTC's next candle is in (then it sells, as the backtest did three days earlier)."""
        cfg = make_cfg()
        panel = base_panel(seed=2)
        blank(panel, "BTC", slice(330, 333))
        res, spy = run_bt(panel, cfg)
        check_all(self, panel, cfg, res, spy)
        exposure = res.weights.sum(axis=1).to_numpy()
        start = pos(panel, res.equity.index[0])
        self.assertGreater(exposure[329 - start], 0.5, "should be invested before the hole")
        self.assertEqual(float(exposure[331 - start: 333 + 49 - start].max()), 0.0)
        rp, _ = self.assert_waits_for_regime_candle(panel, replay_cfg(), 320, range(330, 333), 345)
        self.assertTrue(rp.units[329], "should be invested before the hole")
        self.assertEqual(rp.units[332], rp.units[329], "holdings kept while waiting")
        for t in range(333, 345):
            self.assertEqual(rp.units[t], {}, "sold once the day is processed, then in cash like the backtest")

    def test_nan_closes_and_nan_or_zero_volume(self):
        cfg = make_cfg()
        panel = base_panel(seed=3)
        rng = np.random.default_rng(3)
        for c in range(1, 4):
            rows = rng.choice(np.arange(250, 410), size=4, replace=False)
            panel["close"].iloc[rows, c] = np.nan           # close missing, open and volume present
            panel["open"].iloc[rows + 1, c] = np.nan        # ...so the next open is unknown too
        panel["quote_volume"].iloc[300:303, 1] = np.nan
        panel["quote_volume"].iloc[340:345, 2] = 0.0
        panel["quote_volume"].iloc[350:400, 3] = 0.0           # a month and more of zero turnover: illiquid
        res, spy = run_bt(panel, cfg)
        check_all(self, panel, cfg, res, spy)
        w = weights_after_fill(spy, 3)
        self.assertGreater(w[349], 0.05, "CCC should be held when its turnover stops")
        self.assertEqual(max(w[t] for t in range(380, 400)), 0.0, "CCC with no turnover should not be held")
        self.assert_replay_matches(panel, replay_cfg(), 345, 385)

    def test_day_where_every_coin_is_nan(self):
        cfg = make_cfg()
        panel = base_panel(seed=4)
        for c in COINS:
            blank(panel, c, [340])
        res, spy = run_bt(panel, cfg)
        check_all(self, panel, cfg, res, spy)
        e = res.equity.to_numpy()
        start = pos(panel, res.equity.index[0])
        self.assertGreater(res.weights.iloc[339 - start].sum(), 0.5, "should be invested before the blank day")
        # no prices that day: equity moves only by the cost of that morning's orders
        cost = sum(abs(q) * abs(x - r["px"][i]) + fee for r in spy.rebalances if r["t"] == 340 for i, q, x, fee in r["fills"])
        self.assertAlmostEqual(e[340 - start], e[339 - start] - cost, delta=1e-9 * e[339 - start])
        last = panel["close"].iloc[339].to_numpy()
        for r in spy.rebalances:
            if r["t"] in (340, 341):  # nothing opened on 340 or 341: every order priced at the last close
                np.testing.assert_array_equal(r["px"], last)
        # Live, a day with no candles at all (BTC's included) is waited out, then handled with the next one.
        rp, _ = self.assert_waits_for_regime_candle(panel, replay_cfg(), 330, [340], 350)
        held = res.weights.loc[panel["close"].index[342]]
        self.assertEqual(set(rp.units[341]), set(held[held > 0].index), "after the wait it holds what the backtest holds")


class ListingAndDelisting(ReplayCase):
    def test_coin_delisted_while_held(self):
        cfg = make_cfg()
        panel = base_panel(seed=5)
        end = 340
        blank(panel, "BBB", slice(end + 1, None))
        res, spy = run_bt(panel, cfg)
        check_all(self, panel, cfg, res, spy)
        i = 2
        w = weights_after_fill(spy, i)
        self.assertGreater(w[end], 0.05, "BBB should be held when it stops trading")
        last = float(panel["close"]["BBB"].iloc[end])
        sells = [(r["t"], f) for r in spy.rebalances for f in r["fills"] if f[0] == i and r["t"] > end]
        self.assertEqual(len(sells), 1, "closed in one order")
        t_sell, (_, qty, exec_px, _) = sells[0]
        self.assertEqual(t_sell, end + 2, "sold at the first open after the first day without a candle")
        self.assertEqual([r["px"][i] for r in spy.rebalances if r["t"] == t_sell][0], last, "priced at its last close")
        self.assertLess(qty, 0)
        for r in spy.rebalances:
            if r["t"] >= t_sell:
                self.assertEqual(r["units"][i], 0.0, "position lingers")
        tr = res.trades[(res.trades.coin == "BBB") & (res.trades.exit > panel["close"].index[end])]
        self.assertTrue(len(tr) == 1 and not tr["open"].iloc[0])
        rp, _ = self.assert_replay_matches(panel, replay_cfg(), 330, 360)
        self.assertGreater(rp.units[end].get("BBB", 0), 0, "the trader should hold BBB when it stops trading")
        self.assertTrue(all("BBB" not in rp.units[t] for t in range(end + 1, 360)), "the trader keeps BBB")

    def test_coin_listed_mid_history(self):
        cfg = make_cfg()
        rets = trend_returns(460, n=5, seed=6)
        rets[:, 4] += 0.002  # the newcomer is the strongest coin
        close = close_from_returns(rets, COINS + ("NEW",))
        listed = 150
        close.iloc[:listed, 4] = np.nan
        panel = panel_from_close(close)
        res, spy = run_bt(panel, cfg)
        check_all(self, panel, cfg, res, spy)
        need = int(cfg["risk"]["min_history_days"])
        for d in spy.decisions:
            if d["t"] < listed + need - 1:
                self.assertEqual(d["tw"][4], 0.0, "bought before min_history_days of data")
        self.assertGreater(res.weights["NEW"].max(), 0.05, "NEW should be bought once it qualifies")
        self.assert_replay_matches(panel, replay_cfg(), listed + need - 5, listed + need + 30)

    def test_reused_ticker_is_split_into_two_coins(self):
        """A ticker delisted and relisted (LUNA) becomes two coins, built as data.py does it."""
        cfg = make_cfg()
        rets = trend_returns(700, n=5, seed=7)
        close = close_from_returns(rets, COINS + ("LUNA",))
        luna = pd.DataFrame({f: close["LUNA"] for f in ("open", "high", "low", "close")})
        luna["open"] = luna["close"].shift(1).fillna(100.0)
        luna["volume"] = luna["quote_volume"] = 2e9
        dead, back = 340, 360
        luna = pd.concat([luna.iloc[:dead + 1], luna.iloc[back:] * [0.01, 0.01, 0.01, 0.01, 1, 1]])  # new token, new price level
        parts = split_at_gaps(luna, "LUNA")
        self.assertEqual(set(parts), {"LUNA~2020", "LUNA"})
        frames = {c: panel_from_close(close[[c]]) for c in COINS}
        panel = {f: pd.concat([frames[c][f] for c in COINS] + [parts["LUNA~2020"][f].rename("LUNA~2020"),
                                                                parts["LUNA"][f].rename("LUNA")], axis=1)
                 for f in FIELDS}
        panel["member"] = membership(panel["quote_volume"], 5, 30)
        res, spy = run_bt(panel, cfg)
        check_all(self, panel, cfg, res, spy)
        old, new = 4, 5
        w_old = weights_after_fill(spy, old)
        self.assertGreater(w_old[dead], 0.05, "old LUNA should be held when it ends")
        self.assertTrue(all(w_old[t] == 0.0 for t in w_old if t >= dead + 2), "old LUNA lingers")
        sold = [r["px"][old] for r in spy.rebalances if r["t"] == dead + 2][0]
        self.assertEqual(sold, float(close["LUNA"].iloc[dead]))
        need = int(cfg["risk"]["min_history_days"])
        for d in spy.decisions:
            if d["t"] < back + need - 1:
                self.assertEqual(d["tw"][new], 0.0, "the new token inherited the old one's history")
        rp, _ = self.assert_replay_matches(panel, replay_cfg(), dead - 5, dead + 15)
        self.assertGreater(rp.units[dead].get("LUNA~2020", 0), 0, "the trader should hold old LUNA when it ends")
        self.assertTrue(all("LUNA~2020" not in rp.units[t] for t in range(dead + 1, dead + 15)))

    def test_held_coin_drops_out_of_dynamic_universe(self):
        cfg = make_cfg()
        panel = base_panel(seed=8)
        member = pd.DataFrame(True, index=panel["close"].index, columns=list(COINS))
        out, back = 330, 370
        member.iloc[out:back, 2] = False
        panel["member"] = member
        res, spy = run_bt(panel, cfg)
        check_all(self, panel, cfg, res, spy)
        w = weights_after_fill(spy, 2)
        self.assertGreater(w[out], 0.05, "BBB should be held when it leaves the universe")
        self.assertTrue(all(w[t] == 0.0 for t in range(out + 1, back + 1)), "held or bought while out of the universe")
        self.assertGreater(max(w[t] for t in w if t > back), 0.05, "may be bought again after rejoining")
        rp, _ = self.assert_replay_matches(panel, replay_cfg(), out - 5, out + 10)
        self.assertGreater(rp.units[out - 1].get("BBB", 0), 0, "the trader should hold BBB before it leaves")
        self.assertTrue(all("BBB" not in rp.units[t] for t in range(out, out + 10)), "the trader keeps BBB")


class Crashes(ReplayCase):
    def test_held_coin_collapses_over_days_and_in_one_day(self):
        cfg = make_cfg()
        rets = trend_returns(420, seed=9)
        rets[330:335, 1] = -0.6      # AAA: -99% over five days
        rets[380, 2] = -0.99         # BBB: -99% in one day
        panel = panel_from_close(close_from_returns(rets))
        res, spy = run_bt(panel, cfg)
        check_all(self, panel, cfg, res, spy)
        start = pos(panel, res.equity.index[0])
        self.assertGreater(res.weights["AAA"].iloc[329 - start], 0.05, "AAA should be held when it starts collapsing")
        w_before = res.weights["BBB"].iloc[379 - start]
        self.assertGreater(w_before, 0.05)
        e = res.equity.to_numpy()
        loss = 1 - e[380 - start] / e[379 - start]
        self.assertLessEqual(loss, w_before * 0.99 + 0.01, "lost more than the position")
        self.assert_replay_matches(panel, replay_cfg(), 325, 345)
        self.assert_replay_matches(panel, replay_cfg(), 375, 395)

    def test_35_percent_gap_down_across_all_coins(self):
        """Close-to-close (replayable) and as a true overnight gap (backtest only). No rule acts
        within a day, so the loss on the gap day is about exposure x 35%; the halt follows."""
        cfg = make_cfg()
        rets = trend_returns(420, seed=10)
        g = 360
        rets[g] = -0.35
        panel = panel_from_close(close_from_returns(rets))
        overnight = copy.deepcopy(panel)
        overnight["open"].iloc[g] = panel["close"].iloc[g - 1] * 0.65
        for name, p, drift in (("close-to-close", panel, 0.0), ("overnight", overnight, 0.1)):
            with self.subTest(name):
                res, spy = run_bt(p, cfg, enforce_halt=True)
                check_all(self, p, cfg, res, spy, drift=drift)
                start = pos(p, res.equity.index[0])
                e = res.equity.to_numpy()
                expo = res.weights.sum(axis=1).iloc[g - 1 - start]
                self.assertGreater(expo, 0.6)
                loss = 1 - e[g - start] / e[g - 1 - start]
                self.assertLessEqual(loss, expo * 0.35 + 0.01)
                self.assertGreater(loss, expo * 0.35 - 0.02)
                first = check_halt_holds(self, spy)
                self.assertEqual(spy.decisions[first]["t"], g, "halt on the gap day's close")
                self.assertEqual(float(res.weights.iloc[g + 1 - start:].to_numpy().max()), 0.0)
        self.assert_replay_matches(panel, replay_cfg(), g - 10, g + 15)

    def test_pump_then_crash_in_a_thin_coin(self):
        cfg = make_cfg()
        rets = trend_returns(420, seed=11)
        rets[350, 1] = 5.0    # +500% in a day
        rets[352, 1] = -0.85  # then gives it all back
        panel = panel_from_close(close_from_returns(rets), turnover=6e6)
        res, spy = run_bt(panel, cfg)
        check_all(self, panel, cfg, res, spy)
        start = pos(panel, res.equity.index[0])
        self.assertGreater(res.weights["AAA"].iloc[349 - start], 0.05)
        self.assertGreater(res.weights["AAA"].iloc[350 - start], cfg["risk"]["max_weight"],
                           "the pump should push AAA above max_weight before the next rebalance")
        self.assertLessEqual(weights_after_fill(spy, 1)[351], cfg["risk"]["max_weight"] + 1e-9, "trimmed at the next open")
        self.assert_replay_matches(panel, replay_cfg(), 340, 365)

    def test_extremely_thin_turnover_huge_impact(self):
        """Coins that trade 5.5M a day (just above min_quote_volume) and accounts of 1 billion
        (impact around 8%) and 100 billion (impact beyond 50%, where the cap binds)."""
        panel = panel_from_close(close_from_returns(trend_returns(420, seed=12)), turnover=5.5e6)
        for capital, lo, hi in ((1e9, 0.05, 0.5), (1e11, 0.5 - 1e-12, 0.5 + 1e-12)):
            with self.subTest(capital=capital):
                cfg = make_cfg()
                cfg["initial_capital"] = capital
                res, spy = run_bt(panel, cfg)
                check_all(self, panel, cfg, res, spy)
                slips = [abs(f[2] / r["px"][f[0]] - 1) for r in spy.rebalances for f in r["fills"]]
                self.assertGreater(max(slips), lo, "test needs huge impact")
                self.assertLessEqual(max(slips), hi)
        rp_cfg = replay_cfg()
        rp_cfg["initial_capital"] = 1e9
        self.assert_replay_matches(panel, rp_cfg, 300, 330)


class LossLimits(ReplayCase):
    def test_breaker_trip_then_cooldown(self):
        cfg = make_cfg()
        rets = trend_returns(460, seed=13)
        b = 340
        rets[b] = -0.15
        panel = panel_from_close(close_from_returns(rets))
        res, spy = run_bt(panel, cfg)
        check_all(self, panel, cfg, res, spy)
        trips = check_breaker(self, spy, cfg)
        self.assertEqual([spy.decisions[j]["t"] for j in trips], [b], "one trip, on the drop day")
        self.assertFalse(any(d["halt_hit"] for d in spy.decisions), "should be a breaker, not a halt")
        cd = int(cfg["risk"]["breaker_cooldown_days"])
        w = res.weights.sum(axis=1)
        start = pos(panel, w.index[0])
        self.assertEqual(float(w.iloc[b + 1 - start: b + cd + 2 - start].max()), 0.0)
        self.assertGreater(float(w.iloc[b + cd + 2 - start:].max()), 0.5, "buys again after the pause")
        self.assert_replay_matches(panel, replay_cfg(), b - 5, b + cd + 10)

    def test_hard_halt_holds_through_a_recovery(self):
        cfg = make_cfg()
        rets = trend_returns(460, seed=14)
        h = 340
        rets[h] = -0.33
        rets[h + 1:] = 0.01  # strong recovery: still no buying
        panel = panel_from_close(close_from_returns(rets))
        res, spy = run_bt(panel, cfg, enforce_halt=True)
        check_all(self, panel, cfg, res, spy)
        first = check_halt_holds(self, spy)
        self.assertIsNotNone(first)
        self.assertEqual(spy.decisions[first]["t"], h)
        self.assertGreater(panel["close"].iloc[-1].min() / panel["close"].iloc[h].max(), 2.0)
        # without enforcement (research default) the same path is recorded but trading continues
        free, _ = run_bt(panel, cfg)
        self.assertIn(panel["close"].index[h], free.halt_dates)
        self.assertGreater(float(free.weights.iloc[-1].sum()), 0.5)

    def test_halt_resume_and_rebase_in_the_trader(self):
        """README: `resume` restarts the drawdown limits from current equity but leaves the capital
        floor where it was, so repeated halts cannot wear it down; at or below the floor it refuses;
        `resume --rebase` moves the floor to 80% of current equity and keeps the original recorded."""
        cfg = replay_cfg()
        risk = cfg["risk"]
        rets = trend_returns(560, seed=16)
        h1, r1 = 330, 345            # one-day 30% fall and straight back: drawdown halt; resume 15 days later
        rets[h1] = -0.30
        rets[h1 + 1] = 1 / 0.70 - 1
        h2 = 400                     # after the resume: a 25% fall that ends just below the original floor
        rets[h2] = -0.25
        panel = panel_from_close(close_from_returns(rets))
        cap = cfg["initial_capital"]
        floor = risk["capital_floor"] * cap
        quiet = lambda: contextlib.redirect_stdout(io.StringIO())  # noqa: E731
        with spying() as spy, Replay(panel, cfg) as rp:
            for t in range(240, h1 + 1):
                rp.step(t)
            st = rp.state_file()
            self.assertTrue(st["engine"]["halted"], "drawdown halt expected")
            self.assertGreater(st["equity"], floor, "first halt should leave equity above the floor")
            n = len(spy.rebalances)
            for t in range(h1 + 1, r1):  # halted: sells what is left, never buys, although prices are back
                self.assertEqual(rp.step(t)["action"], "halted")
            self.assertEqual(rp.bot.state["units"], {})
            for r in spy.rebalances[n:]:
                self.assertFalse(any(f[1] > 0 for f in r["fills"]), "bought while halted")
            with quiet():
                self.assertEqual(trader_mod.resume(cfg), 0)
            st = rp.state_file()
            self.assertFalse(st["engine"]["halted"])
            self.assertEqual(st["initial_capital"], cap, "resume must not move the floor")
            self.assertAlmostEqual(st["engine"]["hwm"], st["equity"])
            rp.new_bot()  # the running bot must be restarted after a resume (README)
            bought = False
            for t in range(r1, h2 + 1):
                out = rp.step(t)
                bought |= out["fills"] > 0 and bool(rp.bot.state["units"])
                if out["halted"]:
                    break
            self.assertTrue(bought, "trading should restart after resume")
            self.assertEqual(t, h2, "second halt on the day of the fall")
            st = rp.state_file()
            self.assertTrue(st["engine"]["halted"])
            self.assertLessEqual(st["equity"], floor)
            # only ~10% below the post-resume high: neither the halt nor even the breaker limit would
            # fire, so this halt is the original floor, not worn down by the first resume
            self.assertLess(1 - st["equity"] / st["engine"]["hwm"], risk["breaker_drawdown"])
            self.assertIn("capital floor", st["engine"]["halt_reason"])
            with quiet():
                self.assertEqual(trader_mod.resume(cfg), 1, "resume at or below the floor must refuse")
            self.assertTrue(rp.state_file()["engine"]["halted"])
            path = rp.dir / "paper.json"
            saved = path.read_text(encoding="utf-8")
            path.write_text(json.dumps(dict(json.loads(saved), equity=floor)), encoding="utf-8")
            with quiet():
                self.assertEqual(trader_mod.resume(cfg), 1, "exactly at the floor: refused too")
            path.write_text(saved, encoding="utf-8")
            rp.new_bot()
            self.assertEqual(rp.step(h2 + 1)["action"], "halted", "a refused resume leaves the halt in force")
            eq = rp.state_file()["equity"]
            with quiet():
                self.assertEqual(trader_mod.resume(cfg, rebase=True), 0)
            st = rp.state_file()
            self.assertAlmostEqual(st["initial_capital"], eq)
            self.assertEqual(st["original_capital"], cap)
            self.assertEqual(len(st["rebases"]), 1)
            rp.new_bot()
            self.assertFalse(rp.step(h2 + 2)["halted"], "rebased floor (80% of current equity) is not breached")
            halts = [a for a in rp.alerts() if a["title"] == "Trading halted"]
            self.assertEqual(len(halts), 2)
        check_decisions(self, spy, cfg)
        check_rebalances(self, spy, cfg)


class LateCandle(unittest.TestCase):
    """The real data.load_panel() (cache in a temporary folder, fetch patched) builds the panel
    the trader sees when one coin's update fails and the other coins' updates succeed: the newest
    row then has every coin except that one. Subclasses pick the coin."""
    K = 340

    def late_coin(self, rp) -> str:
        raise NotImplementedError

    def setUp(self):  # a failure here is an error, never an "expected failure"
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.panel = panel = base_panel(seed=16)
        self.cfg = cfg = replay_cfg()
        cfg["universe"] = list(COINS)
        self.spy = stack.enter_context(spying())
        self.rp = rp = stack.enter_context(Replay(panel, cfg))
        for t in range(320, self.K):
            rp.step(t)
        self.assertGreater(len(rp.bot.state["units"]), 2, "should be invested")
        self.late = late = self.late_coin(rp)
        cache = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        frame = lambda c: pd.DataFrame({f: panel[f][c] for f in FIELDS}).rename_axis("date")  # noqa: E731
        for c in COINS:
            frame(c).iloc[: self.K].to_csv(cache / f"{c}USDT_1d.csv")

        def fetch(symbol, start_ms):
            if symbol == f"{late}USDT":
                raise data_mod.DataError("simulated: could not reach market data API")
            return frame(symbol[: -len("USDT")]).iloc[self.K: self.K + 1]

        with mock.patch.object(data_mod, "DATA_DIR", cache), mock.patch.object(data_mod, "_fetch_klines", fetch),                 contextlib.redirect_stdout(io.StringIO()):
            view = data_mod.load_panel(cfg, update=True)
        newest = view["close"].iloc[-1]
        self.assertEqual(view["close"].index[-1], panel["close"].index[self.K])
        self.assertTrue(np.isnan(newest[late]) and newest.drop(late).notna().all())
        rp.view = view
        self.n = len(self.spy.rebalances)
        self.before = dict(rp.bot.state["units"])

    def sold(self):
        return [f for r in self.spy.rebalances[self.n:] for f in r["fills"] if f[1] < 0]


class LateBtcCandle(LateCandle):
    """Fixed: the trader used to treat a newest row without BTC as a closed day. With BTC's close
    NaN every regime comparison is False, so it sold the whole book at the live price and marked the
    day as done: a round trip of costs and a day out of the market for no market reason. It now
    waits for BTC's candle (trader.without_unconfirmed_days)."""

    def late_coin(self, rp):
        return "BTC"

    def test_waits_without_trading(self):
        with self.assertLogs("cryptobot", "WARNING") as logs:
            self.rp.step(self.K)
        self.assertEqual(self.sold(), [], "sold because BTC's newest candle was not in yet")
        self.assertEqual(self.rp.bot.state["units"], self.before)
        self.assertEqual(self.rp.bot.state["last_candle"], str(self.panel["close"].index[self.K - 1].date()))
        self.assertTrue(any("no BTC candle yet" in m for m in logs.output))

    def test_handles_the_day_once_btc_is_in(self):
        self.rp.step(self.K)
        self.rp.view = None  # next cycle: BTC's candle has arrived
        self.rp.step(self.K)
        self.assertEqual(self.rp.bot.state["last_candle"], str(self.panel["close"].index[self.K].date()))
        dates = self.panel["close"].index
        sim = run_backtest(self.panel, self.cfg["params"], self.cfg, record=False, enforce_halt=True,
                           start_date=dates[320]).equity
        for t in range(320, self.K + 1):  # the same as if the candle had never been late
            self.assertAlmostEqual(self.rp.equity[t + 1], float(sim.loc[dates[t + 1]]), delta=1e-6 * self.rp.equity[t + 1],
                                   msg=f"trader and backtest differ on {dates[t + 1].date()}")


class LateHeldCoinCandle(LateCandle):
    def late_coin(self, rp):
        return max((c for c in rp.bot.state["units"] if c != "BTC"), key=lambda c: rp.bot.state["units"][c])

    @unittest.expectedFailure
    def test_late_candle_of_a_held_coin_does_not_sell(self):
        """OPEN (live trader). If a held coin's update fails while BTC's and the others' succeed,
        the newest row has no candle for that coin, its strength is 0 and it is sold at the live
        price; the day is marked as done. Not fixed: in paper mode a late candle cannot be told from
        a delisting (the bot must sell a delisted coin, as the backtest does), and any waiting rule
        would sell a delisted coin later than the backtest. A shared fetch cutoff
        (data.load_panel) already removes the 00:00 UTC race; a failed fetch remains."""
        self.rp.step(self.K)
        self.assertEqual(self.sold(), [], f"sold {self.late} because its newest candle was not in yet")


class FetchCutoff(unittest.TestCase):
    def test_one_cutoff_for_every_symbol(self):
        """A cycle that runs across 00:00 UTC: the first coin is looked at just before, the others
        just after. load_panel takes one cutoff when it starts, so a candle that closed after it is
        left out for every coin and the newest row is the same for all. (It used to ask the clock
        once per coin, so the coins fetched after midnight got a newest row the first one lacked.)"""
        panel = base_panel(seed=16)
        cfg = replay_cfg()
        cfg["universe"] = list(COINS)
        K = 340
        frame = lambda c: pd.DataFrame({f: panel[f][c] for f in FIELDS}).rename_axis("date")  # noqa: E731
        close_k = (panel["close"].index[K] + pd.Timedelta(days=1)).timestamp()  # row K's candle closes here
        calls = []

        def now():  # a minute before the close on the first look at the clock, a minute after from then on
            calls.append(1)
            return close_k - 60 if len(calls) == 1 else close_k + 60

        with tempfile.TemporaryDirectory() as tmp:
            for c in COINS:
                frame(c).iloc[:K].to_csv(Path(tmp) / f"{c}USDT_1d.csv")
            with mock.patch.object(data_mod, "DATA_DIR", Path(tmp)),                     mock.patch.object(data_mod, "_fetch_klines", lambda sym, start: frame(sym[: -len("USDT")]).iloc[K: K + 1]),                     mock.patch.object(data_mod.time, "time", now), contextlib.redirect_stdout(io.StringIO()):
                view = data_mod.load_panel(cfg, update=True)
        self.assertEqual(view["close"].index[-1], panel["close"].index[K - 1], "a candle that closed after the cutoff")
        self.assertTrue(view["close"].iloc[-1].notna().all())


class ImpactFallback(unittest.TestCase):
    """Every coin's turnover drops to zero (an exchange-wide stop) while the book is invested."""

    def setUp(self):
        cfg = make_cfg()
        panel = base_panel(seed=17)
        panel["quote_volume"].iloc[330:] = 0.0
        panel["volume"].iloc[330:] = 0.0
        self.res, self.spy = run_bt(panel, cfg)
        start = pos(panel, self.res.equity.index[0])
        self.assertGreater(self.res.weights.iloc[329 - start].sum(), 0.5, "should be invested")
        self.assertEqual(float(self.res.weights.iloc[-1].sum()), 0.0, "illiquid coins are sold")
        # the rebalance that empties the book once the 30-day median turnover is 0 (row 346)
        exit_ = [r for r in self.spy.rebalances if r["t"] > 330 and (r["units_in"] > 0).any() and not (r["units"] > 0).any()]
        self.assertEqual(len(exit_), 1)
        self.sales = [(f, exit_[0]["px"][f[0]]) for f in exit_[0]["fills"]]
        self.assertTrue(self.sales and all(f[1] < 0 for f, _ in self.sales))
        self.flat = cfg["costs"]["slippage"]

    @unittest.expectedFailure
    def test_no_known_factor_is_not_zero_impact(self):
        """BUG (minor, strategy.impact_factors). Its docstring: an unknown factor gets 'the largest
        known factor of the day, the cautious choice'. When no coin's factor is finite (every coin's
        30-day median turnover is 0, so every factor is infinite; or no volatility is known), the
        fallback is 0.0: no market impact at all, the least cautious choice. The backtest then sells
        a market that does not trade at the flat slippage only. Needs every coin to be untraded at
        once, so it is rare; with impact coef = 0 the 0.0 is right."""
        least = max(f[2] / px - 1 for f, px in self.sales)  # the smallest price shortfall among the exit sales
        self.assertLess(least, -self.flat - 1e-12, "sold an untraded market at the flat slippage only")


class Fuzz(unittest.TestCase):
    SEEDS = (101, 104, 106, 108, 110, 114)  # all trade; 106, 110 and 114 trip the breaker, 106 halts

    @staticmethod
    def random_panel(seed):
        """Random walk with random awkward events; opens equal the previous close."""
        rng = np.random.default_rng(seed)
        days, n = 420, 5
        coins = COINS + ("EEE",)
        rets = rng.normal(rng.uniform(-0.001, 0.004), rng.uniform(0.008, 0.04), size=(days, n))
        for _ in range(rng.integers(1, 4)):             # pumps and crashes
            rets[rng.integers(220, days), rng.integers(0, n)] = rng.choice([4.0, -0.9, -0.5, 1.0])
        if rng.random() < 0.5:                          # market-wide one-day fall
            rets[rng.integers(250, days)] = -rng.uniform(0.1, 0.4)
        close = close_from_returns(rets, coins)
        close.iloc[: rng.integers(0, 120), 4] = np.nan  # EEE listed late
        panel = panel_from_close(close, turnover=float(rng.choice([1e9, 6e6])))
        for _ in range(rng.integers(0, 4)):             # holes
            c = rng.integers(0, n)
            a = rng.integers(210, days - 5)
            blank(panel, coins[c], slice(a, a + rng.integers(1, 6)))
        if rng.random() < 0.5:                          # a delisting
            blank(panel, coins[rng.integers(1, n)], slice(rng.integers(260, days), None))
        rows = rng.integers(210, days, size=6)
        panel["quote_volume"].iloc[rows, rng.integers(0, n)] = 0.0
        return panel

    def test_random_paths_keep_the_invariants(self):
        trips = halts = 0
        for seed in self.SEEDS:
            panel = self.random_panel(seed)
            for enforce in (False, True):
                with self.subTest(seed=seed, enforce_halt=enforce):
                    cfg = make_cfg()
                    res, spy = run_bt(panel, cfg, enforce_halt=enforce)
                    check_all(self, panel, cfg, res, spy)
                    trips += len(check_breaker(self, spy, cfg))
                    if enforce:
                        halts += check_halt_holds(self, spy) is not None
        self.assertGreater(trips, 0, "the seeds should exercise the breaker")
        self.assertGreater(halts, 0, "the seeds should exercise the hard halt")

    def test_random_paths_trader_matches_backtest(self):
        for seed in (110, 104):
            with self.subTest(seed=seed):
                ReplayCase.assert_replay_matches(self, self.random_panel(seed), replay_cfg(), 300, 340)


if __name__ == "__main__":
    unittest.main()

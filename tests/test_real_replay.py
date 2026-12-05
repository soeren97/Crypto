"""The paper trader replayed on REAL candles (dynamic universe, config.json + model.json) must track the backtest.

tests/test_core.py checks the same on synthetic prices with 4 coins. This runs a few months of real
history through Trader.run_once one day at a time and compares day by day with run_backtest. The full
study (two years and the whole walk-forward period) is research/experiments/real_replay.py and
real-replay.md.

Needs the cached market data (data/universe.json and the daily candles). Looked for in the project's
data/ folder, then $CRYPTOBOT_DATA_DIR, then the data/ folder of any parent directory (a git worktree
finds the main checkout's). Skipped when none is found. Takes about a minute. Never writes to data/.
"""
import copy
import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

from cryptobot import broker as broker_mod
from cryptobot import config as config_mod
from cryptobot import data as data_mod
from cryptobot import trader as trader_mod
from cryptobot import universe as universe_mod
from cryptobot.backtest import run_backtest


def find_data_dir() -> Path | None:
    candidates = [config_mod.DATA_DIR]
    if os.environ.get("CRYPTOBOT_DATA_DIR"):
        candidates.append(Path(os.environ["CRYPTOBOT_DATA_DIR"]))
    candidates += [p / "data" for p in config_mod.ROOT.parents]
    return next((d for d in candidates if (d / "universe.json").exists()), None)


DATA = find_data_dir()
START, END = "2021-08-15", "2021-11-20"   # a rally with stop-outs, then the November 2021 top
LOOKBACK = 500                            # days of history before START given to both sides


def replay(panel, cfg, params, first, last):
    """Trader.run_once for each day in [first, last); returns {fill day index: (equity, orders, fees)} and alerts."""
    coins = list(panel["close"].columns)
    O, Cff = panel["open"].to_numpy(), panel["close"].ffill().to_numpy()
    today = {"t": first}
    fills_by_day, alerts = {}, []

    class ReplayBroker(broker_mod.PaperBroker):
        def prices(self, names):  # "now" = next day's open; a coin without one (delisted) has no ticker
            row = O[today["t"] + 1]
            return {c: float(row[coins.index(c)]) for c in names if np.isfinite(row[coins.index(c)])}

        def execute(self, *a, **kw):
            out = super().execute(*a, **kw)
            fills_by_day[today["t"] + 1] = out[2]
            return out

    logging.getLogger("cryptobot").addHandler(logging.NullHandler())
    env = {k: v for k, v in os.environ.items() if k not in ("CRYPTOBOT_ALERT_URL", "CRYPTOBOT_HEARTBEAT_URL")}
    out = {}
    with tempfile.TemporaryDirectory() as tmp, \
            mock.patch.dict(os.environ, env, clear=True), \
            mock.patch.object(trader_mod, "STATE_DIR", Path(tmp)), \
            mock.patch.object(trader_mod, "load_panel", lambda c, update=True: {k: v.iloc[: today["t"] + 1] for k, v in panel.items()}), \
            mock.patch.object(trader_mod, "active_params", lambda c: (dict(params), {"fitted_at": "x"})), \
            mock.patch.object(trader_mod.Trader, "_maybe_refit", lambda self, p: None), \
            mock.patch.object(trader_mod, "make_broker", lambda c: ReplayBroker(c)), \
            mock.patch.object(trader_mod.alerts, "send", lambda level, title, *a, **k: alerts.append((today["t"], title))):
        bot = trader_mod.Trader(cfg)
        bot.clock = lambda: panel["close"].index[today["t"]]
        r = float(cfg.get("cash_yield", 0.0)) / 365
        for t in range(first, last):
            today["t"] = t
            bot.run_once()
            units = np.array([bot.state["units"].get(c, 0.0) for c in coins])
            eq = bot.state["cash"] * (1 + r) + float(np.sum(units * np.nan_to_num(Cff[t + 1])))
            f = fills_by_day.get(t + 1, [])
            out[t + 1] = (eq, len(f), sum(x[3] for x in f))
    return out, alerts


def reference(panel, cfg, params, first, last):
    """run_backtest with per-day order counts and fees (the fills are only observed, nothing changes)."""
    from cryptobot import backtest as bt
    days, real = {}, bt.rebalance
    eq_index = panel["close"].index

    def rebalance(*a, **kw):
        out = real(*a, **kw)
        rebalance.day += 1
        days[rebalance.day] = (len(out[2]), sum(x[3] for x in out[2]))
        return out
    rebalance.day = first
    with mock.patch.object(bt, "rebalance", rebalance):
        res = bt.run_backtest({k: v.iloc[: last + 1] for k, v in panel.items()}, params, cfg, record=False,
                              enforce_halt=True, start_date=eq_index[first])
    return res, days


@unittest.skipIf(DATA is None, "no cached market data (data/universe.json) in the project, $CRYPTOBOT_DATA_DIR "
                               "or a parent folder: run `python -m cryptobot universe` first")
class RealDataReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cfg = config_mod.load_config()
        cfg["universe_mode"] = "dynamic"
        cfg["live"]["mode"] = "paper"
        with mock.patch.object(data_mod, "DATA_DIR", DATA), \
                mock.patch.object(universe_mod, "UNIVERSE_PATH", DATA / "universe.json"):
            full = data_mod.load_panel(cfg, update=False)
        dates = full["close"].index
        if dates[-1] < pd.Timestamp(END):
            raise unittest.SkipTest(f"cached data ends {dates[-1].date()}, before {END}")
        # Smaller panel for speed, the same for both sides: LOOKBACK days before START, coins with data in it.
        lo = max(0, dates.get_loc(pd.Timestamp(START)) - LOOKBACK)
        hi = dates.get_loc(pd.Timestamp(END)) + 1
        cols = full["close"].columns[full["close"].iloc[lo:hi].notna().any()]
        cls.panel = {k: v.iloc[lo:hi][cols] for k, v in full.items()}
        cls.cfg = cfg
        model = config_mod.load_model()
        cls.params = dict(model["params"]) if model else dict(cfg["params"])
        idx = cls.panel["close"].index
        cls.first, cls.last = idx.get_loc(pd.Timestamp(START)), idx.get_loc(pd.Timestamp(END))

    def _run(self, panel, cfg):
        live, alerts = replay(panel, cfg, self.params, self.first, self.last)
        res, days = reference(panel, cfg, self.params, self.first, self.last)
        idx = panel["close"].index
        sim = {t: float(res.equity.loc[idx[t]]) for t in live}
        return live, sim, days, res, alerts

    def test_same_inputs_give_the_same_result_every_day(self):
        """With the next open set to the previous close and no minimum order (the two things that
        legitimately differ), the trader must match the backtest to 1e-6 every day: equity, orders,
        fees, breaker trips. A tight breaker (5%) makes the pause logic run as well."""
        cfg = copy.deepcopy(self.cfg)
        cfg["live"]["min_order_value"] = 0.0
        cfg["risk"]["breaker_drawdown"] = 0.05
        panel = dict(self.panel)
        prev = panel["close"].shift(1)
        panel["open"] = panel["open"].where(~(prev.notna() & panel["open"].notna()), prev)
        live, sim, days, res, alerts = self._run(panel, cfg)
        self.assertGreater(res.n_orders, 20, "the period should contain trading")
        self.assertGreaterEqual(res.breaker_trips, 1, "the 5% breaker should fire in this period")
        for t, (eq, n, fees) in live.items():
            date = panel["close"].index[t].date()
            self.assertAlmostEqual(eq, sim[t], delta=1e-6 * sim[t], msg=f"equity on {date}")
            self.assertEqual(n, days[t][0], f"orders on {date}")
            self.assertAlmostEqual(fees, days[t][1], delta=1e-6 * sim[t], msg=f"fees on {date}")
        self.assertEqual(sum(1 for _, title in alerts if title == "Circuit breaker tripped"), res.breaker_trips)

    def test_as_configured_tracks_the_backtest(self):
        """config.json as the bot trades it: real next-day opens (the trader sizes and checks limits at
        that price, the backtest at the close) and the 10 USDT minimum order. Bars declared in
        real-replay.md: final equity within 0.5%, no day beyond 1%, orders within 5%, fees within 2%."""
        live, sim, days, res, _ = self._run(self.panel, copy.deepcopy(self.cfg))
        self.assertGreater(res.n_orders, 20)
        gaps = [eq / sim[t] - 1 for t, (eq, _, _) in live.items()]
        self.assertLess(abs(gaps[-1]), 0.005)
        self.assertLess(max(abs(g) for g in gaps), 0.01)
        orders = sum(n for _, n, _ in live.values())
        fees = sum(f for _, _, f in live.values())
        self.assertLessEqual(abs(orders / res.n_orders - 1), 0.05)
        self.assertLessEqual(abs(fees / res.fees - 1), 0.02)


if __name__ == "__main__":
    unittest.main()

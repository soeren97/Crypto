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


def since_on(panel, since):
    """What the loader returns with live.history_days: only the rows from `since` on."""
    return panel if since is None else {k: v.loc[v.index >= since] for k, v in panel.items()}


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
            mock.patch.object(trader_mod, "load_panel", lambda c, update=True, since=None: since_on({k: v.iloc[: today["t"] + 1] for k, v in panel.items()}, since)), \
            mock.patch.object(trader_mod, "active_params", lambda c: (dict(params), {"fitted_at": "x"})), \
            mock.patch.object(trader_mod.Trader, "_maybe_refit", lambda self, p, *a: None), mock.patch.object(trader_mod.Trader, "_refit_reason", lambda self: None), \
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
        cfg["tranches"] = {"count": 1, "bar_hours": 4}  # one copy; three: TrancheReplay below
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


def replay_tranches(books, cfg, params, first, last):
    """Trader.run_once at 00:00, 08:00 and 16:00 UTC of every day in [first, last): at hour h the
    books deciding at or before h have that day's candle, the others still the day before.
    Returns {hour: {fill day index: (book equity at its next close, orders, fees)}} and the history."""
    hours = sorted(books)
    O = {h: b["open"].to_numpy() for h, b in books.items()}
    Cff = {h: b["close"].ffill().to_numpy() for h, b in books.items()}
    coins = {h: list(b["close"].columns) for h, b in books.items()}
    now = {"t": first, "h": 0}
    fills: dict = {h: {} for h in hours}

    class ReplayBroker(broker_mod.PaperBroker):
        def prices(self, names):  # "now" = the next day's open of the book deciding at this hour
            cols, row = coins[now["h"]], O[now["h"]][now["t"] + 1]
            return {c: float(row[cols.index(c)]) for c in names if c in cols and np.isfinite(row[cols.index(c)])}

        def execute(self, *a, **kw):
            out = super().execute(*a, **kw)
            fills[now["h"]][now["t"] + 1] = out[2]
            return out

    def view(c, update=True, common_end=False, since=None):
        t, h = now["t"], now["h"]
        return {k: since_on({f: v.iloc[: (t + 1 if k <= h else t)] for f, v in b.items()}, since) for k, b in books.items()}

    logging.getLogger("cryptobot").addHandler(logging.NullHandler())
    r = float(cfg.get("cash_yield", 0.0)) / 365
    out = {h: {} for h in hours}
    env = {k: v for k, v in os.environ.items() if k not in ("CRYPTOBOT_ALERT_URL", "CRYPTOBOT_HEARTBEAT_URL")}
    with tempfile.TemporaryDirectory() as tmp, \
            mock.patch.dict(os.environ, env, clear=True), \
            mock.patch.object(trader_mod, "STATE_DIR", Path(tmp)), \
            mock.patch.object(trader_mod, "load_method_panels", view), \
            mock.patch.object(trader_mod, "active_params", lambda c: (dict(params), {"fitted_at": "x"})), \
            mock.patch.object(trader_mod.Trader, "_maybe_refit", lambda self, p, *a: None), mock.patch.object(trader_mod.Trader, "_refit_reason", lambda self: None), \
            mock.patch.object(trader_mod, "make_broker", lambda c: ReplayBroker(c)), \
            mock.patch.object(trader_mod.alerts, "send", lambda *a, **k: None):
        bot = trader_mod.Trader(cfg)
        idx = books[0]["close"].index
        bot.clock = lambda: idx[now["t"]]
        for b in bot.state["books"].values():  # every book's first decision is on day `first`
            b["last_candle"] = str(idx[first - 1].date())
        for t in range(first, last):
            for h in hours:
                now["t"], now["h"] = t, h
                bot.run_once()
                b = bot.state["books"][str(h)]
                units = np.array([b["units"].get(c, 0.0) for c in coins[h]])
                eq = b["cash"] * (1 + r) + float(np.sum(units * np.nan_to_num(Cff[h][t + 1])))
                f = fills[h].get(t + 1, [])
                out[h][t + 1] = (eq, len(f), sum(x[3] for x in f))
        history = list(bot.state["history"])
    return out, history


@unittest.skipIf(DATA is None or not (DATA / "intraday_4h").exists(),
                 "no cached 4-hour bars (run `python -m cryptobot fetch` with tranches on)")
class TrancheReplay(unittest.TestCase):
    """Three tranches (00, 08, 16 UTC): every book traded by the real Trader must equal run_backtest
    on its own shifted candles at a third of the capital, day by day; the history is their sum."""

    @classmethod
    def setUpClass(cls):
        cfg = config_mod.load_config()
        cfg["universe_mode"] = "dynamic"
        cfg["live"]["mode"] = "paper"
        cfg["live"]["min_order_value"] = 0.0
        cfg["tranches"] = {"count": 3, "bar_hours": 4}
        with mock.patch.object(data_mod, "DATA_DIR", DATA), \
                mock.patch.object(universe_mod, "UNIVERSE_PATH", DATA / "universe.json"):
            full = data_mod.load_method_panels(cfg, update=False)
        dates = full[0]["close"].index
        if dates[-1] < pd.Timestamp(END):
            raise unittest.SkipTest(f"cached data ends {dates[-1].date()}, before {END}")
        lo = max(0, dates.get_loc(pd.Timestamp(START)) - LOOKBACK)
        hi = dates.get_loc(pd.Timestamp(END)) + 1
        cols = full[0]["close"].columns[full[0]["close"].iloc[lo:hi].notna().any()]
        books = {}
        for h, p in full.items():
            keep = [c for c in cols if c in p["close"].columns]
            b = {k: v.iloc[lo:hi][keep] for k, v in p.items()}
            prev = b["close"].shift(1)  # same inputs on both sides: the next open is the previous close
            b["open"] = b["open"].where(~(prev.notna() & b["open"].notna()), prev)
            books[h] = b
        cls.books, cls.cfg = books, cfg
        model = config_mod.load_model()
        cls.params = dict(model["params"]) if model else dict(cfg["params"])
        idx = books[0]["close"].index
        cls.first, cls.last = idx.get_loc(pd.Timestamp(START)), idx.get_loc(pd.Timestamp(END))

    def test_every_book_equals_its_backtest(self):
        self._check(copy.deepcopy(self.cfg))

    def test_with_a_tight_breaker(self):
        """A 5% breaker trips in the books, so pauses, polls during a pause and resuming run too."""
        cfg = copy.deepcopy(self.cfg)
        cfg["risk"]["breaker_drawdown"] = 0.05
        trips = self._check(cfg)
        self.assertGreaterEqual(trips, 2, "the 5% breaker should trip in more than one book")

    def _check(self, cfg):
        from cryptobot.tranches import run_tranches
        live, history = replay_tranches(self.books, copy.deepcopy(cfg), self.params, self.first, self.last)
        sub = dict(copy.deepcopy(cfg), initial_capital=float(cfg["initial_capital"]) / 3)
        total_orders = trips = 0
        for h, b in self.books.items():
            res, days = reference(b, sub, self.params, self.first, self.last)
            idx = b["close"].index
            total_orders += res.n_orders
            trips += res.breaker_trips
            for t, (eq, n, fees) in live[h].items():
                sim = float(res.equity.loc[idx[t]])
                date = idx[t].date()
                self.assertAlmostEqual(eq, sim, delta=1e-6 * sim, msg=f"book {h:02d}:00 equity on {date}")
                self.assertEqual(n, days[t][0], f"book {h:02d}:00 orders on {date}")
                self.assertAlmostEqual(fees, days[t][1], delta=1e-6 * sim, msg=f"book {h:02d}:00 fees on {date}")
        self.assertGreater(total_orders, 30, "the period should contain trading in the books")
        # one history entry per day: the books together, valued at 00:00 UTC as run_tranches marks them
        self.assertEqual(len(history), self.last - self.first)
        tr = run_tranches({h: {k: v.iloc[: self.last + 1] for k, v in b.items()} for h, b in self.books.items()},
                          self.params, cfg, record=False, enforce_halt=True,
                          start_date=self.books[0]["close"].index[self.first])
        # The backtest marks book 0 just before its fill at the 00:00 close, the trader writes the history
        # just after it: on a day book 0 trades, the history is lower by that trade's costs, else equal.
        idx = self.books[0]["close"].index
        traded = 0
        for x in history:
            d = pd.Timestamp(x["date"])
            gap = x["equity"] / float(tr.equity.loc[d]) - 1
            if live[0][idx.get_loc(d) + 1][1]:
                traded += 1
                self.assertTrue(-5e-4 < gap <= 1e-9, f"history on {d.date()}: {gap:+.2e} (book 0 traded)")
            else:
                self.assertAlmostEqual(gap, 0.0, delta=1e-9, msg=f"history on {d.date()}")
        self.assertGreater(traded, 5)
        return trips


if __name__ == "__main__":
    unittest.main()

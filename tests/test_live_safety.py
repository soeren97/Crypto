"""Live-execution safety checks against a fake exchange (no network, no ccxt, no keys).

These prove the bookkeeping logic only. The live path has still never been run
against a real exchange account.

Run with:  python -m unittest discover -s tests -v
"""
import copy
import json
import logging
import math
import os
import tempfile
import argparse
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import numpy as np

from cryptobot import alerts
from cryptobot import trader as trader_mod
from cryptobot.__main__ import cmd_run
from cryptobot.broker import LiveBroker
from cryptobot.runlock import AlreadyRunning, RunLock

from test_core import make_cfg, make_panel

logging.getLogger("cryptobot").addHandler(logging.NullHandler())  # keeps setup_logging from creating state/


class ExchangeError(Exception):
    """Same class names and nesting as ccxt's, which is how the broker recognises them."""


class InvalidOrder(ExchangeError):
    pass


class OrderNotFound(InvalidOrder):
    pass


class FakeExchange:
    """Fills IOC limit orders at a set market price. Like Binance, fetch_order omits fees."""

    has: dict = {}

    def __init__(self, prices, cash=10000.0, quote="USDT", fee_ccy=None, fee_rate=0.001, fill_ratio=1.0):
        self.prices, self.quote = dict(prices), quote
        self.balance = {quote: float(cash)}
        self.fee_ccy, self.fee_rate, self.fill_ratio = fee_ccy or quote, fee_rate, fill_ratio
        self.orders, self.created = {}, []
        self.fail_after_fill = False   # order fills, then the response is lost (timeout)
        self.lookups_fail = False      # exchange unreachable for order lookups
        self.reject: set = set()       # coins whose orders the exchange refuses
        self.leave_open = False        # orders stay open (not IOC-like) until cancelled
        self.step = 1e-8               # amount precision (lot size)

    def load_markets(self):
        return {f"{c}/{self.quote}": {"active": True, "limits": {"cost": {"min": 5.0}}} for c in self.prices}

    def fetch_balance(self):
        bal = {k: v for k, v in self.balance.items() if v > 0}
        return {"free": dict(bal), "total": dict(bal)}

    def fetch_tickers(self, symbols):
        return {s: {"last": self.prices[s.split("/")[0]]} for s in symbols}

    def fetch_ticker(self, symbol):
        return {"last": self.prices[symbol.split("/")[0]]}

    def amount_to_precision(self, symbol, amount):
        return f"{math.floor(amount / self.step + 1e-9) * self.step:.8f}"

    def price_to_precision(self, symbol, price):
        return f"{price:.8f}"

    def create_order(self, symbol, type, side, amount, price=None, params=None):
        params = params or {}
        coin = symbol.split("/")[0]
        mkt = self.prices[coin]
        if coin in self.reject:
            raise InvalidOrder("Filter failure: market closed")
        self.created.append({"symbol": symbol, "type": type, "side": side, "amount": amount, "price": price, "params": params})
        crosses = mkt <= price if side == "buy" else mkt >= price
        filled = amount * self.fill_ratio if crosses else 0.0
        cost = filled * mkt
        fee_quote = cost * self.fee_rate
        if side == "buy":
            self.balance[self.quote] -= cost
            self.balance[coin] = self.balance.get(coin, 0.0) + filled
        else:
            self.balance[coin] -= filled
            self.balance[self.quote] += cost
        fee = {"currency": self.fee_ccy, "cost": fee_quote if self.fee_ccy == self.quote else fee_quote / self.prices[self.fee_ccy]}
        if filled > 0:
            self.balance[self.fee_ccy] = self.balance.get(self.fee_ccy, 0.0) - fee["cost"]
        order = {"id": str(len(self.created)), "clientOrderId": params.get("clientOrderId"), "symbol": symbol,
                 "status": "open" if self.leave_open and filled < amount else "closed" if filled >= amount else "expired",
                 "filled": filled, "amount": amount,
                 "average": mkt if filled else None, "cost": cost, "fees": [fee] if filled else []}
        self.orders[order["id"]] = order
        if self.fail_after_fill:
            raise TimeoutError("read timed out")
        return dict(order)

    def fetch_order(self, id, symbol=None, params=None):
        if self.lookups_fail:
            raise ConnectionError("exchange unreachable")
        cid = (params or {}).get("clientOrderId")
        for o in self.orders.values():
            if (cid and o["clientOrderId"] == cid) or (not cid and o["id"] == id):
                return dict(o, fees=[])
        raise OrderNotFound("Order does not exist")

    def fetch_order_trades(self, id, symbol=None):
        return [{"fee": f} for f in self.orders[id]["fees"]]

    def cancel_order(self, id, symbol=None):
        self.orders[id]["status"] = "canceled"


def live_cfg():
    cfg = make_cfg()
    cfg["live"]["mode"] = "live"
    cfg["live"]["min_order_value"] = 10.0
    return cfg


class FeesAndPriceCap(unittest.TestCase):
    coins = ["BTC", "BNB"]
    px = np.array([100.0, 10.0])

    def _buy_btc(self, ex, units=(0.0, 0.0), cash=10000.0):
        broker = LiveBroker(live_cfg(), exchange=ex)
        return broker, broker.execute(cash, np.array(units), self.px, np.array([0.5, 0.0]), np.array([True, False]), self.coins)

    def test_orders_are_capped_ioc_limit_orders(self):
        ex = FakeExchange({"BTC": 100.0, "BNB": 10.0})
        self._buy_btc(ex)
        order = ex.created[0]
        self.assertEqual(order["type"], "limit")
        self.assertEqual(order["params"]["timeInForce"], "IOC")
        self.assertTrue(order["params"]["clientOrderId"])
        self.assertAlmostEqual(order["price"], 100.0 * (1 + live_cfg()["live"]["max_slippage"]))
        self.assertGreater(order["amount"] * 100.0, 4900.0)  # sized at the last price, not shrunk by the cap

    def test_buy_never_costs_more_than_the_cash_at_the_cap(self):
        ex = FakeExchange({"BTC": 100.0, "BNB": 10.0}, cash=1000.0)
        broker = LiveBroker(live_cfg(), exchange=ex)
        broker.execute(1000.0, np.zeros(2), self.px, np.array([1.0, 0.0]), np.array([True, False]), self.coins)
        order = ex.created[0]
        self.assertLessEqual(order["amount"] * order["price"], 1000.0)

    def test_refused_coin_does_not_block_the_others(self):
        ex = FakeExchange({"BTC": 100.0, "BNB": 10.0})
        ex.balance.update({"BTC": 10.0, "BNB": 100.0})
        ex.reject.add("BTC")  # e.g. market suspended
        broker = LiveBroker(live_cfg(), exchange=ex)
        pending = []
        cash, units, fills = broker.execute(0.0, np.array([10.0, 100.0]), self.px, np.zeros(2), np.ones(2, dtype=bool),
                                            self.coins, pending=pending, emergency=True)
        self.assertEqual(units[0], 10.0)  # refused: still held, ledger untouched
        self.assertEqual(units[1], 0.0)   # the other coin was still sold
        self.assertEqual(pending, [])     # a refusal is not an unknown outcome
        self.assertTrue(any("refused" in p for p in broker.problems))

    def test_open_order_rest_is_cancelled(self):
        ex = FakeExchange({"BTC": 100.0, "BNB": 10.0}, fill_ratio=0.5)
        ex.leave_open = True
        broker = LiveBroker(live_cfg(), exchange=ex)
        broker.sleep = lambda s: None
        cash, units, _ = broker.execute(10000.0, np.zeros(2), self.px, np.array([0.5, 0.0]), np.array([True, False]), self.coins)
        self.assertEqual(ex.orders["1"]["status"], "canceled")
        self.assertAlmostEqual(units[0], ex.balance["BTC"], places=9)
        self.assertAlmostEqual(cash, ex.balance["USDT"], places=6)

    def test_market_beyond_cap_does_not_fill(self):
        ex = FakeExchange({"BTC": 103.0, "BNB": 10.0})  # moved 3% since the decision; cap is 1%
        _, (cash, units, fills) = self._buy_btc(ex)
        self.assertEqual(fills, [])
        self.assertEqual(cash, 10000.0)
        self.assertEqual(units[0], 0.0)

    def test_partial_fill_books_only_what_filled(self):
        ex = FakeExchange({"BTC": 100.0, "BNB": 10.0}, fill_ratio=0.4)
        _, (cash, units, _) = self._buy_btc(ex)
        self.assertAlmostEqual(units[0], ex.balance["BTC"], places=9)
        self.assertAlmostEqual(cash, ex.balance["USDT"], places=6)

    def test_bnb_fee_charged_to_cash_when_bot_holds_no_bnb(self):
        ex = FakeExchange({"BTC": 100.0, "BNB": 10.0}, fee_ccy="BNB")
        ex.balance["BNB"] = 50.0  # the user's own fee-discount BNB, outside the bot's ledger
        _, (cash, units, fills) = self._buy_btc(ex)
        bought = units[0]
        fee_bnb = 50.0 - ex.balance["BNB"]
        self.assertGreater(fee_bnb, 0)
        self.assertAlmostEqual(cash, 10000.0 - bought * 100.0 - fee_bnb * 10.0, places=6)
        self.assertEqual(units[1], 0.0)
        self.assertAlmostEqual(fills[0][3], fee_bnb * 10.0, places=6)  # fee value logged in quote
        details = fills[0][4]                                          # for the trade log: a BNB fee is a sale of BNB
        self.assertTrue(details["fee_detail"].startswith("BNB:"))
        self.assertAlmostEqual(float(details["fee_detail"].split(":")[1]), fee_bnb, places=9)
        self.assertIsNotNone(details["order_id"])

    def test_bnb_fee_taken_from_bnb_the_bot_holds(self):
        ex = FakeExchange({"BTC": 100.0, "BNB": 10.0}, fee_ccy="BNB")
        ex.balance["BNB"] = 20.0  # all of it the bot's
        _, (cash, units, _) = self._buy_btc(ex, units=(0.0, 20.0), cash=10000.0)
        self.assertAlmostEqual(units[1], ex.balance["BNB"], places=9)
        self.assertAlmostEqual(cash, ex.balance["USDT"], places=6)

    def test_fees_recovered_when_lookup_omits_them(self):
        ex = FakeExchange({"BTC": 100.0, "BNB": 10.0})
        ex.fail_after_fill = True  # forces the lookup path, whose response has no fees
        broker = LiveBroker(live_cfg(), exchange=ex)
        cash, units, _ = broker.execute(10000.0, np.zeros(2), self.px, np.array([0.5, 0.0]), np.array([True, False]), self.coins)
        self.assertAlmostEqual(cash, ex.balance["USDT"], places=6)  # fee came from the order's trades


class CrashBetweenOrderAndSave(unittest.TestCase):
    coins = ["BTC", "BNB"]
    px = np.array([100.0, 10.0])

    def test_journal_is_saved_before_send_and_cleared_after_fill(self):
        ex = FakeExchange({"BTC": 100.0, "BNB": 10.0})
        broker = LiveBroker(live_cfg(), exchange=ex)
        snapshots = []
        pending = []
        orders_seen = lambda: len(ex.created)  # noqa: E731
        broker.execute(10000.0, np.zeros(2), self.px, np.array([0.5, 0.0]), np.array([True, False]), self.coins,
                       pending=pending, checkpoint=lambda c, u: snapshots.append((orders_seen(), len(pending), c, u.copy())))
        self.assertEqual(snapshots[0][:2], (0, 1))      # before the order left: journal entry on disk
        self.assertEqual(snapshots[-1][:2], (1, 0))     # after the fill: journal cleared, fill saved
        self.assertAlmostEqual(snapshots[-1][3][0], ex.balance["BTC"], places=9)

    def test_unknown_outcome_stops_and_next_cycle_books_it_once(self):
        ex = FakeExchange({"BTC": 100.0, "BNB": 10.0})
        ex.fail_after_fill = ex.lookups_fail = True
        broker = LiveBroker(live_cfg(), exchange=ex)
        st = {"cash": 10000.0, "units": {}, "pending_orders": []}
        cash, units, fills = broker.execute(st["cash"], np.zeros(2), self.px, np.array([0.4, 0.4]), np.array([True, True]),
                                            self.coins, pending=st["pending_orders"])
        self.assertEqual(len(ex.created), 1, "no further orders after an unknown outcome")
        self.assertEqual(len(st["pending_orders"]), 1)
        self.assertEqual(fills, [])
        self.assertTrue(broker.problems)
        # still unreachable at the next start: nothing booked, entry kept
        notes, _ = broker.resolve_pending(st)
        self.assertEqual(len(st["pending_orders"]), 1)
        # reachable again: the fill is booked exactly once
        ex.lookups_fail = False
        notes, fills = broker.resolve_pending(st)
        self.assertEqual(st["pending_orders"], [])
        self.assertAlmostEqual(st["units"]["BTC"], ex.balance["BTC"], places=9)
        self.assertAlmostEqual(st["cash"], ex.balance["USDT"], places=6)
        self.assertEqual(len(fills), 1)

    def test_order_that_never_arrived_is_dropped_only_when_old(self):
        ex = FakeExchange({"BTC": 100.0, "BNB": 10.0})
        broker = LiveBroker(live_cfg(), exchange=ex)
        rec = {"cid": "cbmissing", "coin": "BTC", "symbol": "BTC/USDT", "side": "buy", "amount": 1.0, "limit": 101.0,
               "ref_price": 100.0, "time": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        st = {"cash": 1000.0, "units": {}, "pending_orders": [dict(rec)]}
        broker.resolve_pending(st)
        self.assertEqual(len(st["pending_orders"]), 1)  # too recent to be sure
        st["pending_orders"][0]["time"] = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat(timespec="seconds")
        broker.resolve_pending(st)
        self.assertEqual(st["pending_orders"], [])
        self.assertEqual(st["cash"], 1000.0)

    def test_reconcile_caps_ledger_at_real_balance_only(self):
        ex = FakeExchange({"BTC": 100.0, "BNB": 10.0}, cash=500.0)
        ex.balance.update({"BTC": 2.0, "BNB": 100.0})
        broker = LiveBroker(live_cfg(), exchange=ex)
        st = {"cash": 800.0, "units": {"BTC": 3.0, "BNB": 5.0}, "pending_orders": []}
        notes = broker.reconcile(st)
        self.assertEqual(st["units"], {"BTC": 2.0, "BNB": 5.0})  # BNB: account holds more, which is not the bot's
        self.assertEqual(st["cash"], 500.0)
        self.assertEqual(len(notes), 2)


class TraderHarness(unittest.TestCase):
    """Runs the real Trader on synthetic candles with patched data, model and broker."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.panel = make_panel()
        self.t = 400
        env = {k: v for k, v in os.environ.items() if k not in ("CRYPTOBOT_ALERT_URL", "CRYPTOBOT_HEARTBEAT_URL")}
        self.patches = [
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(trader_mod, "STATE_DIR", self.dir),
            mock.patch.object(trader_mod, "MODEL_PATH", self.dir / "model.json"),
            mock.patch.object(trader_mod, "load_panel", lambda c, update=True, **kw: {k: v.iloc[: self.t + 1] for k, v in self.panel.items()}),
            mock.patch.object(trader_mod, "active_params", lambda c: (dict(c["params"]), {"fitted_at": "2999-01-01T00:00:00+00:00", "params": c["params"]})),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def alerts(self):
        path = self.dir / "alerts.log"
        return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def trader(self, cfg, broker):
        with mock.patch.object(trader_mod, "make_broker", lambda c: broker):
            bot = trader_mod.Trader(cfg)
        bot.clock = lambda: self.panel["close"].index[self.t]
        return bot


class TraderCrashRecovery(TraderHarness):
    def test_crash_after_orders_does_not_repeat_them(self):
        cfg = live_cfg()
        ex = FakeExchange({c: float(self.panel["close"][c].iloc[self.t]) for c in self.panel["close"].columns})
        bot = self.trader(cfg, LiveBroker(cfg, exchange=ex))
        with mock.patch.object(trader_mod.Trader, "_log_fills", side_effect=RuntimeError("process died")):
            self.assertIsNone(bot.run_cycle())
        placed = len(ex.created)
        self.assertGreater(placed, 0, "test needs the first cycle to trade")
        st = json.loads((self.dir / "live.json").read_text(encoding="utf-8"))
        self.assertEqual(st["failed_cycles"], 1)
        self.assertEqual(st["pending_orders"], [])
        for coin, u in st["units"].items():
            self.assertAlmostEqual(u, ex.balance[coin], places=9)
        # restart: same candle, decision re-made from the saved holdings -> nothing to do
        bot2 = self.trader(cfg, LiveBroker(cfg, exchange=ex))
        out = bot2.run_cycle()
        self.assertIsNotNone(out)
        self.assertEqual(len(ex.created), placed, "orders were placed a second time")
        self.assertEqual(bot2.state["failed_cycles"], 0)

    def test_unsellable_dust_does_not_repeat_emergency_exits(self):
        cfg = live_cfg()
        ex = FakeExchange({c: float(self.panel["close"][c].iloc[self.t]) for c in self.panel["close"].columns})
        bot = self.trader(cfg, LiveBroker(cfg, exchange=ex))
        bot.run_cycle()
        self.assertTrue(bot.state["units"])
        ex.step = 0.01  # coarse lot size from here on: a full sell leaves a remainder
        for c in ex.prices:
            ex.prices[c] *= 0.3
        # only the halt acts between candles (live.intraday_limits = "halt"); the account is
        # lightly invested, so put the halt within reach of this fall
        bot.cfg["risk"]["halt_drawdown"] = 0.05
        self.assertEqual(bot.run_cycle()["action"], "emergency_exit")
        self.assertTrue(bot.state["units"], "test needs dust left over")
        placed = len(ex.created)
        self.assertEqual(bot.run_cycle()["action"], "wait")
        self.assertEqual(len(ex.created), placed)
        self.assertEqual(sum(a["title"] == "Emergency exit" for a in self.alerts()), 1)

    def test_failures_are_counted_across_restarts_and_alerted(self):
        cfg = make_cfg()
        cfg["live"]["alert_after_failures"] = 3
        broker = trader_mod.make_broker(cfg)
        with mock.patch.object(trader_mod, "load_panel", side_effect=ConnectionError("no data")):
            for n in range(1, 4):
                bot = self.trader(cfg, broker)  # fresh process each time, like `run --once`
                self.assertIsNone(bot.run_cycle())
                self.assertEqual(bot.state["failed_cycles"], n)
        crit = [a for a in self.alerts() if a["level"] == "critical"]
        self.assertEqual(len(crit), 1)
        self.assertIn("3 cycles", crit[0]["title"])


class IntradayLimits(TraderHarness):
    def _paper_bot(self, price_factor):
        cfg = make_cfg()
        cfg["live"]["min_order_value"] = 0.0
        broker = trader_mod.make_broker(cfg)
        panel, t = self.panel, self.t
        broker.prices = lambda names: {c: float(panel["close"][c].iloc[t]) * price_factor["f"] for c in names}
        return self.trader(cfg, broker)

    def test_intraday_high_does_not_raise_the_peaks(self):
        f = {"f": 1.0}
        bot = self._paper_bot(f)
        bot.run_cycle()  # processes the candle and buys
        self.assertTrue(bot.state["units"])
        hwm = bot.state["engine"]["hwm"]
        f["f"] = 1.5  # big intraday rally, no new candle
        out = bot.run_cycle()
        self.assertEqual(out["action"], "wait")
        self.assertEqual(bot.state["engine"]["hwm"], hwm)
        self.assertEqual(bot.state["engine"]["breaker_peak"], hwm)

    def test_intraday_breach_still_sells_everything_and_alerts(self):
        f = {"f": 1.0}
        bot = self._paper_bot(f)
        bot.run_cycle()
        bot.cfg["risk"]["halt_drawdown"] = 0.05  # lightly invested account: put the halt within reach
        f["f"] = 0.3  # crash between candles
        out = bot.run_cycle()
        self.assertEqual(out["action"], "emergency_exit")
        self.assertEqual(bot.state["units"], {})
        titles = {a["title"] for a in self.alerts()}
        self.assertIn("Emergency exit", titles)
        self.assertIn("Trading halted", titles)
        self.assertTrue(bot.state["engine"]["halted"])

    def _equity_factor(self, bot, target_dd):
        """Price factor that puts equity `target_dd` below its peak (prices of held coins only move)."""
        st = bot.state
        invested = st["equity"] - st["cash"]
        self.assertGreater(invested, 0)
        return 1.0 - target_dd * st["equity"] / invested

    def test_breaker_sized_drop_between_candles_waits_for_the_close(self):
        # rule C (default): the 12% breaker acts on daily closes only, as in the backtest
        f = {"f": 1.0}
        bot = self._paper_bot(f)
        bot.run_cycle()
        f["f"] = self._equity_factor(bot, 0.15)  # past the breaker, short of the 25% halt
        out = bot.run_cycle()
        self.assertEqual(out["action"], "wait")
        self.assertTrue(bot.state["units"])
        self.assertEqual(bot.state["engine"]["breaker_trips"], 0)
        self.assertFalse(bot.state["engine"]["halted"])

    def test_intraday_rule_all_sells_on_a_breaker_sized_drop(self):
        f = {"f": 1.0}
        bot = self._paper_bot(f)
        bot.cfg["live"]["intraday_limits"] = "all"
        bot.run_cycle()
        f["f"] = self._equity_factor(bot, 0.15)
        out = bot.run_cycle()
        self.assertEqual(out["action"], "emergency_exit")
        self.assertEqual(bot.state["engine"]["breaker_trips"], 1)

    def test_intraday_rule_none_never_sells_between_candles(self):
        f = {"f": 1.0}
        bot = self._paper_bot(f)
        bot.cfg["live"]["intraday_limits"] = "none"
        bot.run_cycle()
        f["f"] = 0.3
        self.assertEqual(bot.run_cycle()["action"], "wait")
        self.assertTrue(bot.state["units"])


class GatedRecalibration(TraderHarness):
    def _model(self, sharpe, dd=0.1, cagr=0.1):
        return {"params": {"top_k": 8}, "fitted_at": datetime.now(timezone.utc).isoformat(),
                "walk_forward": {"oos_metrics": {"sharpe": sharpe, "max_drawdown": dd, "cagr": cagr}}}

    def test_gate(self):
        cfg = make_cfg()
        self.assertTrue(trader_mod.refit_gate(self._model(1.2), cfg)[0])
        self.assertFalse(trader_mod.refit_gate(self._model(0.3), cfg)[0])
        self.assertFalse(trader_mod.refit_gate(self._model(1.2, dd=0.4), cfg)[0])
        self.assertFalse(trader_mod.refit_gate(self._model(1.2, cagr=-0.02), cfg)[0])

    def _refit(self, candidate):
        cfg = make_cfg()
        old = {"params": {"top_k": 5}, "fitted_at": (datetime.now(timezone.utc) - timedelta(days=200)).isoformat()}
        (self.dir / "model.json").write_text(json.dumps(old), encoding="utf-8")
        calls = []
        with mock.patch.object(trader_mod, "active_params", lambda c: (old["params"], old)), \
             mock.patch.object(trader_mod, "fit", lambda p, c, verbose=False, save=True: calls.append(save) or {"model": candidate}):
            bot = self.trader(cfg, trader_mod.make_broker(cfg))
            bot._maybe_refit(None)
            bot._maybe_refit(None)  # second cycle right after: must not refit again
        self.assertEqual(calls, [False], "fit must not write model.json itself, and must run once")
        return json.loads((self.dir / "model.json").read_text(encoding="utf-8"))

    def test_rejected_candidate_keeps_old_model(self):
        model = self._refit(self._model(0.2))
        self.assertEqual(model["params"], {"top_k": 5})
        self.assertTrue((self.dir / "model_rejected.json").exists())
        self.assertIn("Recalibration rejected", {a["title"] for a in self.alerts()})

    def test_accepted_candidate_replaces_model(self):
        model = self._refit(self._model(1.5))
        self.assertEqual(model["params"], {"top_k": 8})

    def test_no_model_and_rejected_retries_daily_not_every_cycle(self):
        cfg = make_cfg()
        calls = []
        with mock.patch.object(trader_mod, "active_params", lambda c: (c["params"], None)), \
             mock.patch.object(trader_mod, "fit", lambda p, c, verbose=False, save=True: calls.append(1) or {"model": self._model(0.1)}):
            bot = self.trader(cfg, trader_mod.make_broker(cfg))
            bot._maybe_refit(None)
            bot._maybe_refit(None)
        self.assertEqual(len(calls), 1)
        self.assertFalse((self.dir / "model.json").exists())

    def test_crashed_fit_is_retried(self):
        cfg = make_cfg()
        old = {"params": {"top_k": 5}, "fitted_at": (datetime.now(timezone.utc) - timedelta(days=200)).isoformat()}
        with mock.patch.object(trader_mod, "active_params", lambda c: (old["params"], old)), \
             mock.patch.object(trader_mod, "fit", side_effect=MemoryError("boom")):
            bot = self.trader(cfg, trader_mod.make_broker(cfg))
            with self.assertRaises(MemoryError):
                bot._maybe_refit(None)
        self.assertNotIn("refit_attempted", bot.state)


class Resume(TraderHarness):
    def _halted_state(self, equity, initial=10000.0):
        st = trader_mod.load_state(make_cfg())
        st.update({"initial_capital": initial, "equity": equity,
                   "engine": {"halted": True, "halt_reason": "x", "hwm": 14000.0, "breaker_peak": 14000.0}})
        (self.dir / "paper.json").write_text(json.dumps(st), encoding="utf-8")

    def _state(self):
        return json.loads((self.dir / "paper.json").read_text(encoding="utf-8"))

    def test_resume_keeps_the_floor(self):
        self._halted_state(10200.0)  # 27% off the high, above the 8000 floor
        self.assertEqual(trader_mod.resume(make_cfg()), 0)
        st = self._state()
        self.assertFalse(st["engine"]["halted"])
        self.assertEqual(st["initial_capital"], 10000.0)
        self.assertEqual(st["engine"]["hwm"], 10200.0)

    def test_resume_below_floor_is_refused(self):
        self._halted_state(7900.0)
        self.assertEqual(trader_mod.resume(make_cfg()), 1)
        self.assertTrue(self._state()["engine"]["halted"])

    def test_rebase_is_explicit_and_keeps_the_original(self):
        self._halted_state(7900.0)
        self.assertEqual(trader_mod.resume(make_cfg(), rebase=True), 0)
        st = self._state()
        self.assertEqual(st["initial_capital"], 7900.0)
        self.assertEqual(st["original_capital"], 10000.0)
        self.assertEqual(len(st["rebases"]), 1)


class Tranches(TraderHarness):
    """Three books (tranches at 00, 08 and 16 UTC) in one state file and one exchange account."""

    def _cfg(self, base=make_cfg):
        cfg = base()
        cfg["tranches"] = {"count": 3, "bar_hours": 4}
        cfg["live"]["min_order_value"] = 0.0
        return cfg

    def _books_bot(self, cfg, broker=None):
        p = mock.patch.object(trader_mod, "load_method_panels", lambda c, update=True, common_end=False, **kw:
                              {h: {k: v.iloc[: self.t + 1] for k, v in self.panel.items()} for h in (0, 8, 16)})
        p.start()
        self.addCleanup(p.stop)
        return self.trader(cfg, broker or trader_mod.make_broker(cfg))

    def test_new_state_has_one_book_per_tranche_at_a_third_of_the_capital(self):
        st = trader_mod.load_state(self._cfg())
        self.assertEqual(sorted(st["books"]), ["0", "16", "8"])
        for _, b in trader_mod.state_books(st):
            self.assertAlmostEqual(b["initial_capital"], 10000.0 / 3)
            self.assertEqual(b["cash"], b["initial_capital"])
            self.assertEqual(b["pending_orders"], [])
        self.assertEqual(st["original_capital"], 10000.0)

    def test_live_start_needs_the_whole_capital_on_the_exchange(self):
        cfg = self._cfg(live_cfg)
        ex = FakeExchange({c: float(self.panel["close"][c].iloc[self.t]) for c in self.panel["close"].columns}, cash=400.0)
        with self.assertRaises(SystemExit) as ctx:
            self._books_bot(cfg, LiveBroker(cfg, exchange=ex))
        self.assertIn("initial_capital is 10000.00", str(ctx.exception))

    def test_state_for_other_hours_is_refused(self):
        st = trader_mod.load_state(make_cfg())  # a single-copy state file
        (self.dir / "paper.json").write_text(json.dumps(st), encoding="utf-8")
        with self.assertRaises(SystemExit) as ctx:
            trader_mod.load_state(self._cfg())
        self.assertIn("paper-old.json", str(ctx.exception))

    def test_every_book_trades_and_a_halted_one_stays_in_cash(self):
        cfg = self._cfg()
        bot = self._books_bot(cfg)
        bot.state["books"]["8"]["engine"] = {"halted": True, "halt_reason": "x"}
        out = bot.run_cycle()
        self.assertEqual(out["books"], {0: "rebalanced", 8: "halted", 16: "rebalanced"})
        books = bot.state["books"]
        self.assertTrue(books["0"]["units"])
        self.assertEqual(books["0"]["units"], books["16"]["units"])  # same candles here, same decision
        self.assertEqual(books["8"]["units"], {})
        self.assertAlmostEqual(out["equity"], sum(b["equity"] for b in books.values()))
        self.assertEqual(len(bot.state["history"]), 1)
        self.assertEqual(bot.run_cycle()["action"], "wait")  # nothing new: no orders, no second history entry
        self.assertEqual(len(bot.state["history"]), 1)

    def test_a_tranche_day_still_open_waits_quietly(self):
        """Before 16:00 UTC the 16:00 book's newest row is empty: it keeps the day before, without the
        missing-BTC warning that a real gap gets."""
        cfg = self._cfg()
        cut = {h: {k: v.iloc[: self.t + 1].copy() for k, v in self.panel.items()} for h in (0, 8, 16)}
        for v in cut[16].values():
            v.iloc[-1] = np.nan
        p = mock.patch.object(trader_mod, "load_method_panels", lambda c, update=True, common_end=False, **kw: cut)
        p.start()
        self.addCleanup(p.stop)
        broker = trader_mod.make_broker(cfg)
        broker.prices = lambda names: {c: float(self.panel["close"][c].iloc[self.t]) for c in names}
        bot = self.trader(cfg, broker)
        with self.assertNoLogs("cryptobot", level="WARNING"):
            bot.run_cycle()
        books = bot.state["books"]
        idx = self.panel["close"].index
        self.assertEqual(books["0"]["last_candle"], str(idx[self.t].date()))
        self.assertEqual(books["16"]["last_candle"], str(idx[self.t - 1].date()))

    def test_reconcile_lowers_every_book_in_proportion(self):
        cfg = self._cfg(live_cfg)
        ex = FakeExchange({c: float(self.panel["close"][c].iloc[self.t]) for c in self.panel["close"].columns})
        bot = self._books_bot(cfg, LiveBroker(cfg, exchange=ex))
        ex.balance.update({"USDT": 400.0, "BTC": 2.0})
        books = bot.state["books"]
        books["0"].update(cash=300.0, units={"BTC": 1.0})
        books["8"].update(cash=500.0, units={"BTC": 3.0, "AAA": 1.0})
        books["16"].update(cash=0.0, units={})
        bot._sync_with_exchange()
        self.assertAlmostEqual(books["0"]["units"]["BTC"], 0.5)
        self.assertAlmostEqual(books["8"]["units"]["BTC"], 1.5)
        self.assertNotIn("AAA", books["8"]["units"])  # the account holds none
        self.assertAlmostEqual(books["0"]["cash"], 150.0)
        self.assertAlmostEqual(books["8"]["cash"], 250.0)
        self.assertEqual(sum(a["title"] == "Ledger was above the exchange balance" for a in self.alerts()), 3)

    def test_status_shows_every_book(self):
        import contextlib
        import io
        cfg = self._cfg()
        bot = self._books_bot(cfg)
        bot.run_cycle()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            trader_mod.status(cfg)
        text = buf.getvalue()
        for h in ("00:00 UTC", "08:00 UTC", "16:00 UTC"):
            self.assertIn(h, text)

    def _halt(self, equities):
        cfg = self._cfg()
        st = trader_mod.load_state(cfg)
        for h, eq in equities.items():
            st["books"][h].update(equity=eq, engine={"halted": True, "halt_reason": "x", "hwm": 5000.0, "breaker_peak": 5000.0})
        (self.dir / "paper.json").write_text(json.dumps(st), encoding="utf-8")
        return cfg

    def test_resume_clears_only_the_halted_books(self):
        cfg = self._halt({"8": 3000.0})  # floor is 80% of 3333 = 2667
        self.assertEqual(trader_mod.resume(cfg), 0)
        st = json.loads((self.dir / "paper.json").read_text(encoding="utf-8"))
        self.assertFalse(st["books"]["8"]["engine"]["halted"])
        self.assertEqual(st["books"]["8"]["engine"]["hwm"], 3000.0)
        self.assertEqual(st["books"]["0"]["engine"], {})  # untouched

    def test_resume_is_all_or_nothing(self):
        cfg = self._halt({"8": 3000.0, "16": 2500.0})  # 16 is below its floor
        self.assertEqual(trader_mod.resume(cfg), 1)
        st = json.loads((self.dir / "paper.json").read_text(encoding="utf-8"))
        self.assertTrue(st["books"]["8"]["engine"]["halted"])
        self.assertTrue(st["books"]["16"]["engine"]["halted"])


class SingleInstance(TraderHarness):
    def test_second_lock_is_refused_until_released(self):
        first = RunLock(self.dir / "run.lock").acquire()
        with self.assertRaises(AlreadyRunning) as ctx:
            RunLock(self.dir / "run.lock").acquire()
        self.assertIn(f"pid {os.getpid()}", str(ctx.exception))
        first.release()
        RunLock(self.dir / "run.lock").acquire().release()

    def test_lock_held_by_another_process_and_freed_when_it_dies(self):
        path = self.dir / "run.lock"
        code = f"from cryptobot.runlock import RunLock; import time; lock = RunLock(r'{path}').acquire(); print('held', flush=True); time.sleep(30)"
        root = Path(__file__).resolve().parents[1]
        child = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, cwd=root)
        try:
            self.assertEqual(child.stdout.readline().strip(), "held")
            with self.assertRaises(AlreadyRunning):
                RunLock(path).acquire()
        finally:
            child.kill()  # dies without releasing, like a crash
            child.wait()
            child.stdout.close()
        RunLock(path).acquire().release()

    def test_run_refuses_while_another_run_holds_the_lock(self):
        with trader_mod.run_lock(), mock.patch.object(trader_mod, "Trader", side_effect=AssertionError("must not start")):
            self.assertEqual(cmd_run(make_cfg(), argparse.Namespace(once=True)), 3)

    def test_resume_refused_while_bot_runs(self):
        st = trader_mod.load_state(make_cfg())
        st.update({"equity": 10200.0, "engine": {"halted": True, "halt_reason": "x", "hwm": 14000.0, "breaker_peak": 14000.0}})
        (self.dir / "paper.json").write_text(json.dumps(st), encoding="utf-8")
        with trader_mod.run_lock():
            self.assertEqual(trader_mod.resume(make_cfg()), 1)
        self.assertTrue(json.loads((self.dir / "paper.json").read_text(encoding="utf-8"))["engine"]["halted"])
        self.assertEqual(trader_mod.resume(make_cfg()), 0)


class Heartbeat(TraderHarness):
    def _bot(self):
        cfg = make_cfg()
        return self.trader(cfg, trader_mod.make_broker(cfg))

    def _pings(self, run):
        pings = []
        with mock.patch.dict(os.environ, {"CRYPTOBOT_HEARTBEAT_URL": "https://example.invalid/ping"}),              mock.patch.object(alerts, "_get", lambda url: pings.append(url)):
            run()
        return pings

    def test_successful_cycle_pings(self):
        bot = self._bot()
        self.assertEqual(self._pings(bot.run_cycle), ["https://example.invalid/ping"])

    def test_failed_cycle_does_not_ping(self):
        bot = self._bot()
        with mock.patch.object(trader_mod, "load_panel", side_effect=ConnectionError("no data")):
            self.assertEqual(self._pings(bot.run_cycle), [])

    def test_stale_market_data_does_not_ping(self):
        bot = self._bot()
        bot.clock = lambda: self.panel["close"].index[self.t] + timedelta(days=5)
        out = {}
        self.assertEqual(self._pings(lambda: out.update(bot.run_cycle())), [])
        self.assertTrue(out["stale"])

    def test_unreachable_monitor_does_not_fail_the_cycle(self):
        def down(url):
            raise OSError("down")
        bot = self._bot()
        with mock.patch.dict(os.environ, {"CRYPTOBOT_HEARTBEAT_URL": "https://example.invalid/ping"}),              mock.patch.object(alerts, "_get", down):
            self.assertIsNotNone(bot.run_cycle())
        self.assertEqual(bot.state["failed_cycles"], 0)

    def test_nothing_sent_without_the_variable(self):
        self.assertFalse(alerts.heartbeat(get=lambda url: self.fail("sent without CRYPTOBOT_HEARTBEAT_URL")))


class Alerts(unittest.TestCase):
    def test_writes_file_and_posts_only_when_configured(self):
        sent = []
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {}, clear=True):
                alerts.send("critical", "Trading halted", "x", directory=Path(tmp), post=lambda u, p: sent.append(p))
            self.assertEqual(sent, [])
            with mock.patch.dict(os.environ, {"CRYPTOBOT_ALERT_URL": "https://example.invalid/hook"}):
                alerts.send("warning", "Order problem", "y", directory=Path(tmp), post=lambda u, p: sent.append((u, p)))
            lines = (Path(tmp) / "alerts.log").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(sent[0][0], "https://example.invalid/hook")
        self.assertIn("Order problem", sent[0][1]["text"])

    def test_failed_delivery_does_not_raise(self):
        def boom(url, payload):
            raise OSError("down")
        with mock.patch.dict(os.environ, {"CRYPTOBOT_ALERT_URL": "https://example.invalid/hook"}):
            alerts.send("critical", "t", post=boom)


if __name__ == "__main__":
    unittest.main()

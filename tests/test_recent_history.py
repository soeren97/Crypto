"""The candle cache (pickle, with the old CSVs read and kept in step) and the trader's recent-history
loading (live.history_days).

The synthetic tests need nothing. RecentEqualsFull needs the cached market data (data/universe.json,
the daily candles and the 4-hour bars) and is skipped without it: on real candles it checks that the
decisions made on `history_days` of candles equal those made on the whole history. It only looks at
dates before the holdout and compares decisions, never returns. Never writes to data/.
"""
import contextlib
import copy
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

from cryptobot import config as config_mod
from cryptobot import data as data_mod
from cryptobot import trader as trader_mod
from cryptobot import universe as universe_mod
from cryptobot.data import FIELDS

import test_live_safety as tls  # the trader test harness (fake exchange, patched state folder)

ROOT = Path(__file__).resolve().parents[1]


def candles(n: int, start="2024-01-01", seed=0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.03, n)))
    idx = pd.date_range(start, periods=n, freq="D", name="date")
    return pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close,
                         "volume": rng.uniform(1, 2, n), "quote_volume": rng.uniform(1e6, 2e6, n)}, index=idx)


class Cache(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.dir = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(mock.patch.object(data_mod, "DATA_DIR", self.dir))
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.df = candles(40)
        now = self.df.index[-1] + pd.Timedelta(days=1)  # every candle in df has closed
        self.now_ms = int(now.timestamp() * 1000)

    def fetch_from(self, i):
        return lambda symbol, start_ms: self.df.iloc[i:]

    def test_old_csv_cache_is_read_then_kept_in_step_with_the_pickle(self):
        self.df.iloc[:30].to_csv(self.dir / "BTCUSDT_1d.csv")
        got = data_mod.load_symbol("BTCUSDT", "2024-01-01", update=False)
        pd.testing.assert_frame_equal(got, self.df.iloc[:30], check_freq=False)
        self.assertFalse((self.dir / "BTCUSDT_1d.pkl").exists(), "reading alone writes nothing")
        with mock.patch.object(data_mod, "_fetch_klines", self.fetch_from(30)):
            data_mod.load_symbol("BTCUSDT", "2024-01-01", update=True, now_ms=self.now_ms)
        pd.testing.assert_frame_equal(pd.read_pickle(self.dir / "BTCUSDT_1d.pkl"), self.df, check_freq=False)
        csv = pd.read_csv(self.dir / "BTCUSDT_1d.csv", parse_dates=["date"]).set_index("date")
        pd.testing.assert_frame_equal(csv, self.df, check_freq=False)

    def test_a_pickle_only_cache_gets_no_csv(self):
        with mock.patch.object(data_mod, "_fetch_klines", self.fetch_from(0)):
            data_mod.load_symbol("BTCUSDT", "2024-01-01", update=True, now_ms=self.now_ms)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["BTCUSDT_1d.pkl"])

    def test_convert_cache_writes_identical_pickles_and_keeps_the_csvs(self):
        self.df.to_csv(self.dir / "ETHUSDT_1d.csv")
        bars = self.dir / "intraday_4h"
        bars.mkdir()
        b = self.df.rename_axis("time")
        b.to_csv(bars / "ETHUSDT_4h.csv")
        self.assertEqual(data_mod.convert_cache({"tranches": {"count": 3}}), 2)
        self.assertEqual(data_mod.convert_cache({"tranches": {"count": 3}}), 0, "already converted")
        pd.testing.assert_frame_equal(pd.read_pickle(self.dir / "ETHUSDT_1d.pkl"), self.df, check_freq=False)
        pd.testing.assert_frame_equal(pd.read_pickle(bars / "ETHUSDT_4h.pkl"), b, check_freq=False)
        self.assertTrue((self.dir / "ETHUSDT_1d.csv").exists())

    def test_an_unreadable_pickle_stops_the_run_unless_its_csv_exists(self):
        (self.dir / "BTCUSDT_1d.pkl").write_bytes(b"not a pickle")
        with self.assertRaises(data_mod.DataError):
            data_mod.load_symbol("BTCUSDT", "2024-01-01", update=False)
        self.df.to_csv(self.dir / "BTCUSDT_1d.csv")
        pd.testing.assert_frame_equal(data_mod.load_symbol("BTCUSDT", "2024-01-01", update=False), self.df, check_freq=False)

    def test_since_cuts_what_is_returned_but_never_what_is_saved(self):
        cfg = copy.deepcopy(config_mod.DEFAULTS)
        cfg.update(universe_mode="fixed", universe=["BTC"], regime_coin="BTC", data_quote="USDT", start_date="2024-01-01")
        with mock.patch.object(data_mod, "_fetch_klines", self.fetch_from(0)), \
                mock.patch.object(data_mod.time, "time", lambda: self.now_ms / 1000):
            panel = data_mod.load_panel(cfg, update=True, since="2024-02-01")
        self.assertEqual(panel["close"].index[0], pd.Timestamp("2024-02-01"))
        self.assertEqual(panel["close"].index[-1], self.df.index[-1])
        self.assertEqual(len(pd.read_pickle(self.dir / "BTCUSDT_1d.pkl")), len(self.df))


class HistoryStart(unittest.TestCase):
    def setUp(self):
        self.cfg = copy.deepcopy(config_mod.DEFAULTS)
        self.params = {"trend_window": [30, 50, 100, 150, 200], "mom_window": [20, 30, 60, 90, 120],
                       "regime_window": [50, 100, 150, 200]}
        self.now = pd.Timestamp("2026-06-30 13:00")

    def test_needed_days_follow_the_longest_window(self):
        self.assertEqual(trader_mod.history_needed(self.cfg, self.params), 200)
        self.assertEqual(trader_mod.history_needed(self.cfg, dict(self.params, trend_window=[300])), 300)
        self.assertEqual(trader_mod.history_needed(self.cfg, dict(self.params, mom_window=[250])), 280)

    def test_window_ends_at_the_oldest_day_a_book_still_has_to_process(self):
        books = [(0, {"last_candle": "2026-06-29"}), (8, {"last_candle": "2026-06-01"})]
        start = trader_mod.history_start(self.cfg, self.params, books, self.now)
        self.assertEqual(start, pd.Timestamp("2026-06-01") - pd.Timedelta(days=500))
        fresh = trader_mod.history_start(self.cfg, self.params, [(0, {"last_candle": None})], self.now)
        self.assertEqual(fresh, pd.Timestamp("2026-06-30") - pd.Timedelta(days=500))

    def test_zero_or_too_few_days_load_everything(self):
        self.cfg["live"]["history_days"] = 0
        self.assertIsNone(trader_mod.history_start(self.cfg, self.params, [], self.now))
        self.cfg["live"]["history_days"] = 220  # too few: everything, with a warning, rather than a failed cycle
        with self.assertLogs("cryptobot", "WARNING"):
            self.assertIsNone(trader_mod.history_start(self.cfg, self.params, [], self.now))

    def test_held_coins_without_candles_are_reported(self):
        idx = pd.date_range("2026-01-01", periods=3)
        close = pd.DataFrame({"BTC": [1.0, 2, 3], "OLD": np.nan}, index=idx)
        books = [(0, {"units": {"BTC": 1.0, "OLD": 2.0}, "pending_orders": [{"coin": "GONE"}]})]
        self.assertEqual(trader_mod.missing_holdings({0: {"close": close}}, books), ["GONE (00:00)", "OLD (00:00)"])


class SinceChoice(tls.TraderHarness):
    """What Trader.run_once asks the loader for: recent candles normally, the whole history when a
    recalibration is due (it must never fit on a cut panel) or when a held coin has no candle."""

    def cycle(self, reason=None, drop_held=False):
        calls, refits = [], []

        def loader(c, update=True, since=None):
            calls.append(since)
            panel = {k: v.iloc[: self.t + 1] for k, v in self.panel.items()}
            if since is not None and drop_held:
                gone = sorted(self.bot.state["units"])[:1]
                panel = {k: v.drop(columns=gone) for k, v in panel.items()}
            return panel

        with mock.patch.object(trader_mod, "load_panel", loader),                 mock.patch.object(trader_mod.Trader, "_refit_reason", lambda bot: reason),                 mock.patch.object(trader_mod.Trader, "_maybe_refit", lambda bot, p, r="ask": refits.append((r, len(p["close"])))):
            self.bot.run_once()
        return calls, refits

    def setUp(self):
        super().setUp()
        cfg = tls.live_cfg()  # a fake exchange, as in the other trader tests
        ex = tls.FakeExchange({c: float(self.panel["close"][c].iloc[self.t]) for c in self.panel["close"].columns})
        self.bot = self.trader(cfg, tls.LiveBroker(cfg, exchange=ex))
        self.days = int(cfg["live"]["history_days"])

    def test_recent_candles_on_an_ordinary_cycle(self):
        calls, refits = self.cycle()
        self.assertEqual(calls, [self.panel["close"].index[self.t].normalize() - pd.Timedelta(days=self.days)])
        self.assertEqual(refits, [(None, self.t + 1)])

    def test_the_whole_history_when_a_recalibration_is_due(self):
        calls, refits = self.cycle(reason="model is 91 days old")
        self.assertEqual(calls, [None])
        self.assertEqual(refits, [("model is 91 days old", self.t + 1)])

    def test_the_whole_history_when_a_held_coin_has_no_candle(self):
        self.cycle()
        self.assertTrue(self.bot.state["units"], "test needs the first cycle to buy")
        self.t += 1
        with self.assertLogs("cryptobot", "WARNING"):
            calls, _ = self.cycle(drop_held=True)
        self.assertEqual(len(calls), 2)
        self.assertIsNotNone(calls[0])
        self.assertIsNone(calls[1])


def real_data() -> Path | None:
    d = config_mod.DATA_DIR
    ok = (d / "universe.json").exists() and (d / "intraday_4h").exists()
    return d if ok else None


@unittest.skipIf(real_data() is None, "no cached market data with 4-hour bars in data/")
class RecentEqualsFull(unittest.TestCase):
    """Real candles, the configured method (three tranches, dynamic universe): at as-of dates spread
    over the history before the holdout, the target weights from `history_days` of candles equal
    those from the whole history, for each tranche and each of the last five days (a book that
    missed days replays them). About a minute."""

    def test_decisions_match(self):
        from cryptobot.research import load_freeze
        from cryptobot.strategy import Engine, compute_signals, return_window
        cfg = config_mod.load_config()
        params, _ = config_mod.active_params(cfg)
        days = int(cfg["live"]["history_days"])
        freeze = load_freeze()
        end = pd.Timestamp(freeze["holdout_start"]) if freeze else None
        with mock.patch.object(universe_mod, "UNIVERSE_PATH", real_data() / "universe.json"):
            full = data_mod.load_method_panels(cfg, update=False, common_end=False)
            idx = full[0]["close"].index
            end = idx[-1] if end is None else min(end, idx[-1])
            dates = pd.date_range(idx[0] + pd.Timedelta(days=days + 30), end - pd.Timedelta(days=2), periods=6).normalize()
            fsig = {h: compute_signals(p, params, cfg["risk"], cfg["regime_coin"]) for h, p in full.items()}
            worst, n = 0.0, 0
            for asof in dates:
                trim = data_mod.load_method_panels(cfg, update=False, common_end=False, since=asof - pd.Timedelta(days=days))
                for h, p in trim.items():
                    sig = compute_signals(p, params, cfg["risk"], cfg["regime_coin"])
                    ref = list(full[h]["close"].columns)
                    for d in full[h]["close"].loc[:asof].index[-5:]:
                        w = []
                        for panel, s in ((full[h], fsig[h]), (p, sig)):
                            close, coins = panel["close"], list(panel["close"].columns)
                            eng = Engine(coins, params, cfg["risk"], 10_000.0)
                            tw, _ = eng.decide(close.loc[d].to_numpy(), s["score"].loc[d].to_numpy(),
                                               s["strength"].loc[d].to_numpy(), s["vol"].loc[d].to_numpy(),
                                               np.zeros(len(coins)), 10_000.0, enforce_halt=True,
                                               ret_window=return_window(s["ret"], close.index.get_loc(d), cfg["risk"]))
                            w.append(pd.Series(tw, index=coins).reindex(ref).fillna(0.0))
                        worst = max(worst, float((w[0] - w[1]).abs().max()))
                        n += 1
        self.assertGreater(n, 50)
        # rolling means and standard deviations may differ in the last bits with another start
        self.assertLess(worst, 1e-9, f"largest target-weight difference over {n} decisions: {worst:.3g}")


if __name__ == "__main__":
    unittest.main()

"""Tranches: daily candles closing at other hours, built from 4-hour bars, and the K-copy backtest."""
import copy
import unittest

import numpy as np
import pandas as pd

from cryptobot.backtest import run_backtest
from cryptobot.config import DEFAULTS
from cryptobot.tranches import (as_books, is_books, mark_at_common_time, resample_daily, run_method, run_tranches,
                                shifted_panel, tranche_hours)
from cryptobot.universe import membership


def make_bars(days=40, start="2021-01-01", seed=0, freq_h=4, drift=0.0):
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, periods=days * 24 // freq_h, freq=f"{freq_h}h")
    # a slow up-and-down cycle when drift is set, so a trend method trades
    trend = drift * np.sin(np.arange(len(idx)) / (len(idx) / (4 * np.pi)))
    close = 100 * np.cumprod(1 + trend + rng.normal(0, 0.01, len(idx)))
    open_ = np.r_[100.0, close[:-1]]
    high = np.maximum(open_, close) * (1 + rng.uniform(0, 0.01, len(idx)))
    low = np.minimum(open_, close) * (1 - rng.uniform(0, 0.01, len(idx)))
    vol = rng.uniform(1, 10, len(idx))
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close, "volume": vol,
                         "quote_volume": vol * close}, index=idx).rename_axis("time")


class Resampling(unittest.TestCase):
    def test_hour_zero_is_the_ordinary_daily_candle(self):
        bars = make_bars()
        d = resample_daily(bars, 0)
        day = pd.Timestamp("2021-01-05")
        b = bars[(bars.index >= day) & (bars.index < day + pd.Timedelta(days=1))]
        self.assertEqual(len(b), 6)
        row = d.loc[day]
        self.assertEqual(row["open"], b["open"].iloc[0])
        self.assertEqual(row["close"], b["close"].iloc[-1])
        self.assertEqual(row["high"], b["high"].max())
        self.assertEqual(row["low"], b["low"].min())
        self.assertAlmostEqual(row["quote_volume"], b["quote_volume"].sum())
        self.assertEqual(len(d), 40)

    def test_shifted_day_uses_the_right_bars(self):
        bars = make_bars()
        d = resample_daily(bars, 8)
        day = pd.Timestamp("2021-01-05")
        lo, hi = day + pd.Timedelta(hours=8), day + pd.Timedelta(hours=32)
        b = bars[(bars.index >= lo) & (bars.index < hi)]
        self.assertEqual(list(b.index.hour), [8, 12, 16, 20, 0, 4])
        self.assertEqual(d.loc[day, "open"], b["open"].iloc[0])
        self.assertEqual(d.loc[day, "close"], b["close"].iloc[-1])
        # the first label only has the bars from 08:00 on; the last day (needs 2021-02-10 08:00) is not closed yet
        self.assertEqual(d.index[0], pd.Timestamp("2020-12-31"))
        self.assertEqual(d.index[-1], pd.Timestamp("2021-02-08"))

    def test_no_look_ahead(self):
        """A day only depends on bars that closed by its close time: changing or removing
        every later bar leaves it unchanged, and a day is not emitted before it has closed."""
        bars = make_bars()
        for hour in (0, 4, 8, 12, 16, 20):
            full = resample_daily(bars, hour)
            for cut in (pd.Timestamp("2021-01-10 00:00"), pd.Timestamp("2021-01-17 12:00"), pd.Timestamp("2021-01-23 20:00")):
                known = bars[bars.index + pd.Timedelta(hours=4) <= cut]
                part = resample_daily(known, hour)
                closes = part.index + pd.Timedelta(days=1) + pd.Timedelta(hours=hour)
                self.assertTrue((closes <= cut).all())
                pd.testing.assert_frame_equal(part, full.loc[part.index])
                # a day that has closed by the cut is emitted
                self.assertTrue(((full.index + pd.Timedelta(days=1, hours=hour)) <= cut).sum() == len(part))
                # garbage after the cut does not leak into earlier days
                noisy = bars.copy()
                later = noisy.index + pd.Timedelta(hours=4) > cut
                noisy.loc[later, ["open", "high", "low", "close", "volume", "quote_volume"]] = 1e9
                pd.testing.assert_frame_equal(resample_daily(noisy, hour).loc[part.index], part)

    def test_as_of_drops_unfinished_days(self):
        bars = make_bars()
        d = resample_daily(bars, 12, as_of="2021-01-20 11:00")
        self.assertEqual(d.index[-1], pd.Timestamp("2021-01-18"))  # closes 2021-01-19 12:00

    def test_rejects_hours_off_the_bar_grid(self):
        with self.assertRaises(ValueError):
            resample_daily(make_bars(), 6)

    def test_tranche_hours(self):
        cfg = copy.deepcopy(DEFAULTS)
        self.assertEqual(tranche_hours(cfg), [0])
        cfg["tranches"]["count"] = 6
        self.assertEqual(tranche_hours(cfg), [0, 4, 8, 12, 16, 20])
        cfg["tranches"]["count"] = 3
        self.assertEqual(tranche_hours(cfg), [0, 8, 16])
        cfg["tranches"]["count"] = 5
        with self.assertRaises(ValueError):
            tranche_hours(cfg)


def daily_from_bars(bars_by_base, coins):
    """A daily panel as load_panel would build it (h = 0 candles)."""
    frames = {}
    for coin, (base, lo, hi) in coins.items():
        frames[coin] = resample_daily(bars_by_base[base], 0).loc[lo:hi]
    index = pd.DatetimeIndex(sorted(set().union(*[f.index for f in frames.values()])))
    fields = ["open", "high", "low", "close", "volume", "quote_volume"]
    return {f: pd.DataFrame({c: d[f] for c, d in frames.items()}).reindex(index) for f in fields}


class ShiftedPanel(unittest.TestCase):
    def setUp(self):
        self.bars = {"BTC": make_bars(60, seed=1), "AAA": make_bars(60, seed=2)}
        # AAA is a reused ticker: an old coin until 01-20, a gap, a new coin from 02-05
        aaa = self.bars["AAA"]
        gap = (aaa.index > pd.Timestamp("2021-01-21")) & (aaa.index < pd.Timestamp("2021-02-05"))
        self.bars["AAA"] = aaa[~gap]
        self.coins = {"BTC": ("BTC", None, None), "AAA~2021": ("AAA", None, "2021-01-20"), "AAA": ("AAA", "2021-02-05", None)}
        self.daily = daily_from_bars(self.bars, self.coins)
        self.daily["member"] = membership(self.daily["quote_volume"], 2, 5)
        self.cfg = dict(copy.deepcopy(DEFAULTS), universe_size=2, universe_volume_days=5)

    def test_hour_zero_reproduces_the_daily_panel(self):
        p = shifted_panel(self.daily, self.bars, 0, self.cfg)
        for f in ("open", "high", "low", "close", "volume", "quote_volume", "member"):
            pd.testing.assert_frame_equal(p[f], self.daily[f][p[f].columns], check_freq=False)

    def test_reused_ticker_parts_stay_apart(self):
        p = shifted_panel(self.daily, self.bars, 8, self.cfg)
        old, new = p["close"]["AAA~2021"], p["close"]["AAA"]
        self.assertEqual(old.last_valid_index(), pd.Timestamp("2021-01-20"))
        self.assertEqual(new.first_valid_index(), pd.Timestamp("2021-02-05"))
        self.assertTrue(old.loc["2021-02-05":].isna().all())

    def test_end_cuts_unfinished_days(self):
        p = shifted_panel(self.daily, self.bars, 20, self.cfg, end="2021-02-20")
        self.assertEqual(p["close"].index[-1], pd.Timestamp("2021-02-20"))
        self.assertTrue(p["close"].loc["2021-02-20"].notna().any())
        full = shifted_panel(self.daily, self.bars, 20, self.cfg)
        self.assertTrue(full["close"]["BTC"].iloc[-1:].isna().all())  # the last label has not closed at 20:00


class CommonMark(unittest.TestCase):
    def test_marks_holdings_at_the_mark_price(self):
        idx = pd.date_range("2021-01-01", periods=3, freq="D")
        equity = pd.Series([100.0, 110.0, 120.0], index=idx)
        weights = pd.DataFrame({"X": [0.5, 0.0, 0.25]}, index=idx)
        own = pd.DataFrame({"X": [10.0, 11.0, 12.0]}, index=idx)
        mark = pd.DataFrame({"X": [12.0, 99.0, 6.0]}, index=idx)
        out = mark_at_common_time(equity, weights, own, mark)
        # day 1: 50 cash + 5 units at 12; day 2: all cash; day 3: 90 cash + 2.5 units at 6
        np.testing.assert_allclose(out.to_numpy(), [50 + 5 * 12, 110.0, 90 + 2.5 * 6])

    def test_identical_copies_add_up(self):
        from test_core import make_cfg, make_panel
        cfg = make_cfg()
        panel = make_panel()
        tr = run_tranches({0: panel, 12: panel}, cfg["params"], cfg)
        half = run_backtest(panel, cfg["params"], dict(cfg, initial_capital=cfg["initial_capital"] / 2))
        np.testing.assert_allclose(tr.equity.to_numpy(), 2 * half.equity.to_numpy())
        self.assertEqual(tr.n_orders, 2 * half.n_orders)
        self.assertEqual(tr.breaker_trips, 2 * half.breaker_trips)
        # combined weights are the copies' weights (same prices, same capital share)
        pd.testing.assert_frame_equal(tr.weights, half.weights, check_names=False)
        self.assertEqual(len(tr.trades), 2 * len(half.trades))

    def test_mark_equals_holdings_valued_at_midnight(self):
        """A copy deciding at 08:00 on 4-hour bars: its value marked at 00:00 must equal
        cash + units x the 00:00 price of the holdings it actually had at that moment."""
        from test_core import make_cfg
        cfg = make_cfg()
        bars = {c: make_bars(500, start="2020-01-01", seed=k, drift=0.004) for k, c in enumerate(("BTC", "AAA", "BBB"), 3)}
        coins = {c: (c, None, None) for c in bars}
        daily = daily_from_bars(bars, coins)
        shifted = shifted_panel(daily, bars, 8, cfg)
        end = shifted["close"]["BTC"].last_valid_index()
        daily = {k: v.loc[:end] for k, v in daily.items()}
        shifted = {k: v.loc[:end] for k, v in shifted.items()}
        cfg["risk"]["min_quote_volume"] = 0
        res = run_backtest(shifted, cfg["params"], cfg, record=True)
        marked = mark_at_common_time(res.equity, res.weights, shifted["close"], daily["close"])
        self.assertGreater(res.n_orders, 0, "test needs trades")
        # rebuild units from weights: units = w * equity / own close, cash = equity * (1 - sum w)
        w = res.weights
        own = shifted["close"].reindex(w.index)
        units = w.mul(res.equity, axis=0) / own
        cash = res.equity * (1 - w.sum(axis=1))
        midnight = daily["close"].reindex(w.index)   # label D = 00:00 of D + 1, inside [D + 08:00, D + 1 + 08:00)
        direct = cash + (units.fillna(0) * midnight.fillna(0)).sum(axis=1)
        np.testing.assert_allclose(marked.to_numpy(), direct.to_numpy(), rtol=1e-12)

    def test_run_method_dispatch(self):
        from test_core import make_cfg, make_panel
        cfg = make_cfg()
        panel = make_panel()
        one = run_backtest(panel, cfg["params"], cfg)
        self.assertFalse(is_books(panel))
        self.assertTrue(is_books(as_books(panel)))
        np.testing.assert_allclose(run_method(panel, cfg["params"], cfg).equity, one.equity)
        np.testing.assert_allclose(run_method({0: panel}, cfg["params"], cfg).equity, one.equity)


class LateCoin(unittest.TestCase):
    def test_a_coin_whose_bars_are_late_gets_no_partial_day(self):
        cfg = dict(copy.deepcopy(DEFAULTS), universe_size=2, universe_volume_days=5)
        bars = {"BTC": make_bars(30, seed=1), "AAA": make_bars(30, seed=2)}
        bars["AAA"] = bars["AAA"].iloc[:-5]   # AAA's last 20 hours have not arrived
        daily = daily_from_bars(bars, {"BTC": ("BTC", None, None), "AAA": ("AAA", None, None)})
        p = shifted_panel(daily, bars, 8, cfg)
        last_btc = p["close"]["BTC"].last_valid_index()
        self.assertTrue(p["close"]["AAA"].loc[:last_btc].iloc[:-1].notna().all())
        self.assertTrue(np.isnan(p["close"]["AAA"].loc[last_btc]))
        # a coin that no longer trades keeps its final partial day
        q = shifted_panel(daily, bars, 8, cfg, ended={"AAA"})
        self.assertFalse(np.isnan(q["close"]["AAA"].loc[last_btc]))


if __name__ == "__main__":
    unittest.main()

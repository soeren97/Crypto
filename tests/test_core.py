"""Safety and correctness checks on synthetic data (no network needed).

Run with:  python -m unittest discover -s tests -v
"""
import copy
import unittest

import numpy as np
import pandas as pd

from cryptobot.backtest import run_backtest
from cryptobot.config import DEFAULTS
from cryptobot.strategy import Engine, compute_signals, rebalance


def make_panel(days=700, coins=("BTC", "AAA", "BBB", "CCC"), drift=0.002, vol=0.03, seed=1, crash_from=None, crash=-0.06, turnover=1e9):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2020-01-01", periods=days, freq="D")
    rets = rng.normal(drift, vol, size=(days, len(coins)))
    if crash_from is not None:
        rets[crash_from:] = crash
    close = pd.DataFrame(100 * np.cumprod(1 + rets, axis=0), index=idx, columns=list(coins))
    open_ = close.shift(1).fillna(100.0)
    volume = pd.DataFrame(turnover, index=idx, columns=list(coins))
    return {"open": open_, "high": close, "low": close, "close": close, "volume": volume, "quote_volume": volume}


def make_cfg():
    cfg = copy.deepcopy(DEFAULTS)
    cfg["universe"] = ["BTC", "AAA", "BBB", "CCC"]
    return cfg


class RebalanceSafety(unittest.TestCase):
    def test_cash_and_holdings_never_negative(self):
        rng = np.random.default_rng(0)
        for _ in range(500):
            n = 6
            cash = float(rng.uniform(0, 5000))
            units = rng.uniform(0, 10, n) * (rng.random(n) > 0.4)
            px = rng.uniform(0.1, 500, n)
            tw = rng.uniform(0, 0.6, n) * (rng.random(n) > 0.3)  # deliberately asks for >100% sometimes
            mask = rng.random(n) > 0.2
            before = cash + (units * px).sum()
            new_cash, new_units, _ = rebalance(cash, units, px, tw, mask, fee=0.001, slip=0.0005)
            self.assertGreaterEqual(new_cash, -1e-9)
            self.assertTrue((new_units >= -1e-12).all())
            after = new_cash + (new_units * px).sum()
            self.assertLessEqual(after, before + 1e-6)  # trading can only cost money, never create it

    def test_untouched_coins_stay_untouched(self):
        units = np.array([1.0, 2.0, 3.0])
        px = np.array([10.0, 10.0, 10.0])
        mask = np.array([True, False, False])
        _, new_units, _ = rebalance(100.0, units, px, np.array([0.0, 0.9, 0.0]), mask, 0.001, 0.0005)
        self.assertEqual(new_units[0], 0.0)
        self.assertEqual(list(new_units[1:]), [2.0, 3.0])


class NoLookAhead(unittest.TestCase):
    def test_signals_do_not_change_when_future_is_removed(self):
        cfg = make_cfg()
        panel = make_panel()
        full = compute_signals(panel, cfg["params"], cfg["risk"])
        for cut in (400, 550, 699):
            part = compute_signals({k: v.iloc[: cut + 1] for k, v in panel.items()}, cfg["params"], cfg["risk"])
            for key in ("score", "vol"):
                np.testing.assert_allclose(part[key].iloc[-1].to_numpy(), full[key].iloc[cut].to_numpy(), equal_nan=True)
            self.assertTrue((part["eligible"].iloc[-1] == full["eligible"].iloc[cut]).all())

    def test_backtest_prefix_is_unchanged_by_later_data(self):
        cfg = make_cfg()
        panel = make_panel()
        long = run_backtest(panel, cfg["params"], cfg, record=False).equity
        short = run_backtest({k: v.iloc[:500] for k, v in panel.items()}, cfg["params"], cfg, record=False).equity
        np.testing.assert_allclose(short.to_numpy(), long.iloc[: len(short)].to_numpy())


class RiskLimits(unittest.TestCase):
    def test_exposure_limits_respected(self):
        cfg = make_cfg()
        res = run_backtest(make_panel(), cfg["params"], cfg)
        self.assertGreater(res.n_orders, 0, "test data should produce trades")
        # limits are set at decision time; allow modest drift from price moves between rebalances
        self.assertLessEqual(res.weights.sum(axis=1).max(), cfg["risk"]["max_exposure"] + 0.10)
        self.assertLessEqual(res.weights.to_numpy().max(), cfg["risk"]["max_weight"] + 0.10)
        self.assertTrue((res.equity > 0).all())

    def test_crash_loss_is_capped_and_bot_halts(self):
        cfg = make_cfg()
        panel = make_panel(crash_from=450)  # every coin falls 6% a day, forever
        res = run_backtest(panel, cfg["params"], cfg, enforce_halt=True)
        peak = res.equity.cummax()
        worst = float((1 - res.equity / peak).max())
        self.assertLess(worst, cfg["risk"]["halt_drawdown"] + 0.08)
        self.assertAlmostEqual(float(res.weights.iloc[-1].sum()), 0.0)  # ends fully in cash

    def test_halt_blocks_all_buying_until_resumed(self):
        cfg = make_cfg()
        eng = Engine(["BTC", "AAA"], cfg["params"], cfg["risk"], 1000.0)
        ok = np.array([True, True])
        args = (np.array([10.0, 10.0]), np.array([2.0, 1.0]), ok, np.array([0.5, 0.5]), np.zeros(2))
        tw, _ = eng.decide(*args, equity=1000.0)
        self.assertGreater(tw.sum(), 0)
        tw, _ = eng.decide(*args, equity=700.0)  # 30% loss: beyond floor and halt limit
        self.assertTrue(eng.halted)
        self.assertEqual(tw.sum(), 0)
        tw, _ = eng.decide(*args, equity=2000.0)  # stays halted even if equity recovers
        self.assertEqual(tw.sum(), 0)

    def test_breaker_pauses_then_resumes(self):
        cfg = make_cfg()
        eng = Engine(["BTC", "AAA"], cfg["params"], cfg["risk"], 1000.0)
        args = (np.array([10.0, 10.0]), np.array([2.0, 1.0]), np.array([True, True]), np.array([0.5, 0.5]), np.zeros(2))
        eng.decide(*args, equity=1000.0)
        tw, _ = eng.decide(*args, equity=870.0)  # 13% below peak -> breaker
        self.assertEqual(tw.sum(), 0)
        for _ in range(cfg["risk"]["breaker_cooldown_days"]):
            tw, _ = eng.decide(*args, equity=870.0)
            self.assertEqual(tw.sum(), 0)
        tw, _ = eng.decide(*args, equity=870.0)
        self.assertGreater(tw.sum(), 0)
        self.assertFalse(eng.halted)

    def test_engine_state_round_trip(self):
        cfg = make_cfg()
        a = Engine(["BTC", "AAA"], cfg["params"], cfg["risk"], 1000.0)
        a.decide(np.array([10.0, 10.0]), np.array([2.0, 1.0]), np.array([True, True]), np.array([0.5, 0.5]), np.array([0.2, 0.0]), 1100.0)
        b = Engine(["BTC", "AAA"], cfg["params"], cfg["risk"], 1000.0)
        b.load_dict(a.to_dict())
        self.assertEqual(a.to_dict(), b.to_dict())


class IdleCashInterest(unittest.TestCase):
    def test_all_cash_portfolio_grows_at_the_stated_rate(self):
        cfg = make_cfg()
        cfg["cash_yield"] = 0.0365  # 0.01% a day
        panel = make_panel(drift=-0.01)  # falling market: the strategy never buys
        res = run_backtest(panel, cfg["params"], cfg)
        self.assertEqual(res.n_orders, 0)
        days = len(res.equity)
        self.assertAlmostEqual(res.equity.iloc[-1], cfg["initial_capital"] * 1.0001 ** days, delta=1e-6)

    def test_zero_by_default_and_only_cash_earns(self):
        cfg = make_cfg()
        panel = make_panel()
        base = run_backtest(panel, cfg["params"], cfg)
        self.assertEqual(DEFAULTS["cash_yield"], 0.0)
        paid = run_backtest(panel, cfg["params"], cfg, cash_yield=0.05)
        gain = paid.equity.iloc[-1] / base.equity.iloc[-1] - 1
        years = len(base.equity) / 365
        self.assertGreater(gain, 0)
        self.assertLess(gain, 1.05 ** years - 1)  # less than if the whole account had earned it


class LiveLoopMatchesBacktest(unittest.TestCase):
    def test_trader_replay_equals_backtest(self):
        """Feed the unattended trader one day at a time; it must track the backtest exactly."""
        for cash_yield, turnover in ((0.0, 1e9), (0.05, 1e9), (0.0, 6e6)):  # 6e6: thin coins, large market impact
            with self.subTest(cash_yield=cash_yield, turnover=turnover):
                self._replay(cash_yield, turnover)

    def _replay(self, cash_yield, turnover=1e9):
        import logging
        import tempfile
        from pathlib import Path
        from unittest import mock

        from cryptobot import trader as trader_mod

        cfg = make_cfg()
        cfg["live"]["min_order_value"] = 0.0
        cfg["cash_yield"] = cash_yield
        panel = make_panel(turnover=turnover)
        coins = list(panel["close"].columns)
        first, last = 300, 699
        today = {"t": first}

        class ReplayBroker(trader_mod.make_broker(cfg).__class__):
            def prices(self, names):  # "now" = the open right after the candle that just closed
                t = min(today["t"] + 1, last)
                return {c: float(panel["open"][c].iloc[t]) for c in names}

        logging.getLogger("cryptobot").addHandler(logging.NullHandler())
        with tempfile.TemporaryDirectory() as tmp,                 mock.patch.object(trader_mod, "STATE_DIR", Path(tmp)),                 mock.patch.object(trader_mod, "load_panel", lambda c, update=True, **kw: {k: v.iloc[: today["t"] + 1] for k, v in panel.items()}),                 mock.patch.object(trader_mod, "active_params", lambda c: (dict(cfg["params"]), {"fitted_at": "x"})),                 mock.patch.object(trader_mod.Trader, "_maybe_refit", lambda self, p, *a: None), mock.patch.object(trader_mod.Trader, "_refit_reason", lambda self: None),                 mock.patch.object(trader_mod, "make_broker", lambda c: ReplayBroker(c)):
            bot = trader_mod.Trader(cfg)
            bot.clock = lambda: panel["close"].index[today["t"]]
            live_equity = {}
            for t in range(first, last):
                today["t"] = t
                bot.run_once()
                nxt = panel["close"].iloc[t + 1]
                cash = bot.state["cash"] * (1 + cash_yield / 365)  # the backtest credits the next day's interest before valuing
                live_equity[t + 1] = cash + sum(u * float(nxt[c]) for c, u in bot.state["units"].items())
        sim = run_backtest(panel, cfg["params"], cfg, record=False, start_date=panel["close"].index[first]).equity
        self.assertGreater(abs(sim.iloc[-1] / sim.iloc[0] - 1), 0.01, "replay period should contain trading")
        for t, eq in live_equity.items():
            self.assertAlmostEqual(eq, float(sim.loc[panel["close"].index[t]]), delta=1e-6 * eq)


class CorrelationSizing(unittest.TestCase):
    def _decide(self, rets, sizing="correlation"):
        cfg = make_cfg()
        risk = dict(cfg["risk"], sizing=sizing, max_weight=1.0, max_exposure=1.0)
        params = dict(cfg["params"], top_k=3)
        eng = Engine(["A", "B", "C"], params, risk, 1000.0)
        tw, _ = eng.decide(np.array([10.0, 10.0, 10.0]), np.array([3.0, 2.0, 1.0]), np.ones(3), np.full(3, 0.8),
                           np.zeros(3), 1000.0, ret_window=rets)
        return tw

    def test_lockstep_coins_get_the_old_sizes(self):
        rng = np.random.default_rng(3)
        common = rng.normal(0, 0.04, 90)
        same = np.column_stack([common, common, common])
        np.testing.assert_allclose(self._decide(same), self._decide(same, sizing="independent"))
        np.testing.assert_allclose(self._decide(None), self._decide(same, sizing="independent"))

    def test_independent_coins_hit_the_volatility_target(self):
        rng = np.random.default_rng(4)
        rets = rng.normal(0, 0.8 / np.sqrt(365), (5000, 3))
        tw = self._decide(rets)
        cov = np.cov(rets, rowvar=False) * 365
        port_vol = float(np.sqrt(tw @ cov @ tw))
        self.assertAlmostEqual(port_vol, make_cfg()["risk"]["target_vol"], delta=0.01)
        old = self._decide(rets, sizing="independent")
        self.assertAlmostEqual(float(tw.sum() / old.sum()), np.sqrt(3), delta=0.05)

    def test_exposure_cap_still_applies(self):
        cfg = make_cfg()
        res = run_backtest(make_panel(), cfg["params"], cfg)
        self.assertLessEqual(res.weights.sum(axis=1).max(), cfg["risk"]["max_exposure"] + 0.10)


class PointInTimeUniverse(unittest.TestCase):
    def test_membership_uses_only_past_volume(self):
        from cryptobot.universe import membership
        idx = pd.date_range("2021-01-01", periods=200, freq="D")
        vol = pd.DataFrame({"A": 100.0, "B": 50.0, "C": 10.0}, index=idx)
        vol.loc[idx[150]:, "C"] = 1000.0  # C becomes the most traded from day 150
        m = membership(vol, size=2, days=30)
        self.assertFalse(m["C"].iloc[149])
        self.assertTrue(m["C"].iloc[-1])
        part = membership(vol.iloc[:160], size=2, days=30)
        self.assertTrue((part == m.iloc[:160]).all().all())

    def test_long_gap_splits_old_and_new_coin(self):
        from cryptobot.universe import split_at_gaps
        a = pd.DataFrame({"close": 1.0}, index=pd.date_range("2021-01-01", periods=100, freq="D"))
        b = pd.DataFrame({"close": 2.0}, index=pd.date_range("2022-01-01", periods=50, freq="D"))
        parts = split_at_gaps(pd.concat([a, b]), "LUNA")
        self.assertEqual(set(parts), {"LUNA~2021", "LUNA"})
        self.assertEqual(len(parts["LUNA"]), 50)

    def test_delisted_coin_is_sold_at_its_last_price(self):
        cfg = make_cfg()
        panel = make_panel(drift=0.004, vol=0.02)
        for k in ("open", "high", "low", "close"):
            panel[k].loc[panel[k].index[500]:, "AAA"] = np.nan  # AAA stops trading after day 499
        end = panel["close"].index[499]
        res = run_backtest(panel, cfg["params"], cfg)
        w = res.weights["AAA"]
        self.assertGreater(w.loc[:end].max(), 0, "AAA should have been held before it ended")
        self.assertEqual(float(w.loc[end + pd.Timedelta(days=2):].max()), 0.0)  # sold the day after it stopped
        sold = res.trades[(res.trades.coin == "AAA") & (res.trades.exit > end)]
        self.assertTrue((~sold["open"]).all())


class SignalPower(unittest.TestCase):
    def test_measured_only_on_universe_members(self):
        from cryptobot.analysis import signal_power
        coins = ["M1", "M2", "M3", "M4", "X1", "X2", "X3", "X4"]
        close = make_panel(days=200, coins=coins, drift=0.0, seed=3)["close"]
        fwd = close.shift(-7) / close - 1.0
        members = ["M1", "M2", "M3", "M4"]
        # Score predicts perfectly on members and backwards on the other coins.
        score = fwd.copy()
        score[["X1", "X2", "X3", "X4"]] = -fwd[["X1", "X2", "X3", "X4"]] * 10
        signals = {"score": score, "eligible": pd.DataFrame(True, index=close.index, columns=coins)}
        member = pd.DataFrame(False, index=close.index, columns=coins)
        member[members] = True
        with_members = signal_power({"close": close, "member": member}, signals, warmup=10)
        all_coins = signal_power({"close": close}, signals, warmup=10)
        self.assertAlmostEqual(with_members["mean_ic"], 1.0, places=9)
        self.assertLess(all_coins["mean_ic"], 0.5)


class ResearchHygiene(unittest.TestCase):
    def test_deflated_sharpe_falls_with_more_trials(self):
        from cryptobot.metrics import deflated_sharpe
        r = np.random.default_rng(5).normal(0.0004, 0.01, 2000)
        values = [deflated_sharpe(r, n)["dsr"] for n in (1, 10, 100, 1000)]
        self.assertTrue(all(a > b for a, b in zip(values, values[1:])))
        self.assertLess(deflated_sharpe(np.random.default_rng(6).normal(0, 0.01, 2000), 50)["dsr"], 0.5)

    def test_fingerprint_tracks_settings_and_freeze_is_voided_by_changes(self):
        import tempfile
        from pathlib import Path
        from unittest import mock

        from cryptobot import analysis, research
        cfg = make_cfg()
        fp = research.method_fingerprint(cfg)
        self.assertEqual(fp, research.method_fingerprint(copy.deepcopy(cfg)))
        changed = copy.deepcopy(cfg)
        changed["risk"]["target_vol"] = 0.3
        self.assertNotEqual(fp, research.method_fingerprint(changed))
        eq = pd.Series(np.linspace(100, 130, 400), index=pd.date_range("2024-01-01", periods=400, freq="D"))
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(research, "FREEZE_PATH", Path(tmp) / "freeze.json"):
            self.assertFalse(analysis.holdout_check(eq, fp)["frozen"])
            research.freeze(cfg, "2024-12-01")
            ok = analysis.holdout_check(eq, fp)
            self.assertTrue(ok["valid"])
            self.assertEqual(ok["days"], 64)
            self.assertFalse(analysis.holdout_check(eq, research.method_fingerprint(changed))["valid"])


class SlippageModel(unittest.TestCase):
    def test_bigger_orders_and_thinner_coins_pay_more(self):
        from cryptobot.strategy import impact_factors
        k = impact_factors(np.array([0.5, 1.0, 0.5]), np.array([1e8, 1e8, 1e6]), 1.0)
        self.assertAlmostEqual(k[1] / k[0], 2.0)    # twice as volatile -> twice the impact
        self.assertAlmostEqual(k[2] / k[0], 10.0)   # 100x thinner -> 10x the impact
        px = np.array([10.0, 10.0, 10.0])
        def buy_price(spend, i=0):
            tw = np.zeros(3); tw[i] = spend / 1e6
            _, _, fills = rebalance(1e6, np.zeros(3), px, tw, tw > 0, 0.0, 0.0005, impact=k)
            return fills[0][2]
        self.assertGreater(buy_price(40000), buy_price(10000))
        self.assertAlmostEqual(buy_price(40000) / 10 - 1 - 0.0005, 2 * (buy_price(10000) / 10 - 1 - 0.0005))  # sqrt law
        self.assertGreater(buy_price(10000, i=2), buy_price(10000, i=0))

    def test_zero_coefficient_is_the_flat_model_and_unknowns_are_cautious(self):
        from cryptobot.strategy import impact_factors
        np.testing.assert_array_equal(impact_factors(np.array([0.5, np.nan]), np.array([1e6, 1e6]), 0.0), [0.0, 0.0])
        k = impact_factors(np.array([0.5, np.nan, 0.8]), np.array([1e6, 1e6, 1e6]), 1.0)
        self.assertEqual(k[1], k[2])  # unknown volatility gets the largest known factor
        units, px, tw, mask = np.array([1.0, 2.0]), np.array([10.0, 20.0]), np.array([0.0, 0.5]), np.array([True, True])
        a = rebalance(100.0, units, px, tw, mask, 0.001, 0.0005)
        b = rebalance(100.0, units, px, tw, mask, 0.001, 0.0005, impact=np.zeros(2))
        self.assertEqual(a[0], b[0])
        np.testing.assert_array_equal(a[1], b[1])

    def test_impact_costs_more_for_bigger_accounts(self):
        cfg = make_cfg()
        panel = make_panel(turnover=6e6)
        flat = run_backtest(panel, cfg["params"], dict(cfg, costs=dict(cfg["costs"], impact=0.0)), record=False)
        small = run_backtest(panel, cfg["params"], cfg, record=False)
        big = run_backtest(panel, cfg["params"], dict(cfg, initial_capital=1e6), record=False)
        r = lambda res: res.equity.iloc[-1] / res.equity.iloc[0]  # noqa: E731
        self.assertLess(r(small), r(flat))
        self.assertLess(r(big), r(small))
        self.assertLess(r(big) / r(flat), 0.99, "a 1M account in 6M/day coins should lose noticeably to impact")


if __name__ == "__main__":
    unittest.main()

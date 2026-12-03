"""Tax estimate: FIFO in the home currency, the Danish gross rule, and the trade log."""
from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

from cryptobot import trader as trader_mod
from cryptobot.config import DEFAULTS
from cryptobot.tax import (after_tax, apply_netting, backtest_with_fills, book_fills, dividend_tax, effective_rules,
                           read_trade_log, year_tax)

DK = DEFAULTS["tax"]


def fx_series(rates: dict, start="2024-01-01", end="2024-12-31") -> pd.Series:
    s = pd.Series(np.nan, index=pd.date_range(start, end, freq="D"))
    for d, r in rates.items():
        s[pd.Timestamp(d)] = r
    return s.ffill().bfill()


def fills(rows) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=["date", "coin", "qty", "price", "fee"]).assign(date=lambda d: pd.to_datetime(d["date"]))


class FifoTest(unittest.TestCase):
    def test_gain_in_home_currency_and_usdt_is_sold_on_a_buy(self):
        fx = fx_series({"2024-01-01": 7.0, "2024-02-01": 6.5})
        f = fills([("2024-01-01", "BTC", 1.0, 100.0, 0.0), ("2024-02-01", "BTC", -1.0, 150.0, 0.0)])
        d = book_fills(f, fx, opening_cash=100.0, opening_date=pd.Timestamp("2024-01-01")).disposals()
        btc = d[d.asset == "BTC"].iloc[0]
        self.assertAlmostEqual(btc.gain, 150 * 6.5 - 100 * 7.0)
        usdt = d[d.asset == "USDT"]
        self.assertEqual(len(usdt), 1)                    # spending USDT on the buy is a sale of USDT
        self.assertAlmostEqual(usdt.iloc[0].gain, 0.0)    # bought and spent at the same rate

    def test_fifo_order_and_fees_in_cost_and_proceeds(self):
        fx = fx_series({"2024-01-01": 1.0})
        f = fills([("2024-01-01", "ETH", 1.0, 10.0, 0.1), ("2024-01-02", "ETH", 1.0, 20.0, 0.1),
                   ("2024-01-03", "ETH", -1.0, 30.0, 0.1)])
        d = book_fills(f, fx, quote_is_asset=False).disposals()
        self.assertAlmostEqual(d.iloc[0].gain, (30 - 0.1) - (10 + 0.1))  # the oldest lot goes first

    def test_fee_paid_in_bnb_is_a_sale_of_bnb(self):
        fx = fx_series({"2024-01-01": 1.0})
        f = fills([("2024-01-01", "BNB", 1.0, 100.0, 0.0), ("2024-01-02", "BTC", 0.5, 200.0, 2.0)])
        f["fee_asset"], f["fee_qty"] = ["", "BNB"], [0.0, 0.01]
        led = book_fills(f, fx, opening_cash=1000.0)
        bnb = led.disposals().query("asset == 'BNB'")
        self.assertAlmostEqual(bnb.qty.sum(), 0.01)
        self.assertAlmostEqual(led.holdings()["BTC"][1], 0.5 * 200 + 2.0)        # fee is part of the cost
        usdt_spent = led.disposals().query("asset == 'USDT'").qty.sum()
        self.assertAlmostEqual(usdt_spent, 100.0 + 100.0)                        # the BNB fee did not use USDT


class RulesTest(unittest.TestCase):
    def test_netting_exception_only_for_one_purchase_from_zero_in_one_year(self):
        fx = fx_series({"2024-01-01": 1.0}, "2024-01-01", "2025-12-31")
        f = fills([("2024-01-01", "ETH", 3.0, 10.0, 0.0),     # bought in one go from zero
                   ("2024-02-01", "ETH", -1.0, 15.0, 0.0),    # +5
                   ("2024-03-01", "ETH", -1.0, 7.0, 0.0),     # -3  -> nets with the +5
                   ("2025-01-02", "ETH", -1.0, 4.0, 0.0),     # -6, next year: on its own
                   ("2024-01-01", "SOL", 1.0, 10.0, 0.0),
                   ("2024-02-01", "SOL", 1.0, 10.0, 0.0),     # topped up: no netting from here
                   ("2024-03-01", "SOL", -1.0, 12.0, 0.0),
                   ("2024-04-01", "SOL", -1.0, 8.0, 0.0)]).sort_values("date", kind="stable")
        d = apply_netting(book_fills(f, fx, quote_is_asset=False).disposals(), "runs")
        eth = sorted(d[d.asset == "ETH"].gain.round(6))
        self.assertEqual(eth, [-6.0, 2.0])
        self.assertEqual(sorted(d[d.asset == "SOL"].gain.round(6)), [-2.0, 2.0])

    def test_danish_rule_taxes_gains_and_deducts_losses_separately(self):
        tax, _ = year_tax(100.0, 100.0, DK)
        self.assertAlmostEqual(tax, 0.53 * 100 - 0.26 * 100)  # no netting: a flat year still costs tax

    def test_netting_with_carry_forward(self):
        r = dict(DK, netting="year", carry_forward=True)
        tax, bank = year_tax(10.0, 50.0, r)
        self.assertEqual((tax, bank), (0.0, 40.0))
        tax, bank = year_tax(100.0, 0.0, r, bank)
        self.assertAlmostEqual(tax, 0.53 * 60)
        self.assertEqual(bank, 0.0)

    def test_zero_rates_leave_the_curve_unchanged_and_gains_reconcile(self):
        idx = pd.date_range("2024-01-01", "2025-12-31", freq="D")
        px = pd.Series(np.linspace(100, 200, len(idx)), index=idx)
        f = fills([("2024-01-01", "BTC", 50.0, 100.0, 0.0), ("2025-06-01", "BTC", -50.0, float(px["2025-06-01"]), 0.0)])
        cash = 10000.0 - 5000.0 + np.where(idx >= "2025-06-01", 50.0 * px["2025-06-01"], 0.0)
        eq = pd.Series(cash + np.where(idx < "2025-06-01", 50.0 * px.to_numpy(), 0.0), index=idx)
        fx = fx_series({"2024-01-01": 7.0}, "2024-01-01", "2025-12-31")
        x = after_tax(eq, f, fx, dict(DK, gain_rate=0.0, loss_rate=0.0), final_prices={})
        self.assertAlmostEqual(x["end_kept"], x["end_pre_tax"])
        self.assertAlmostEqual(x["disposals"].gain.sum(), x["end_pre_tax"] - x["start"], places=6)
        taxed = after_tax(eq, f, fx, DK, final_prices={})
        self.assertLess(taxed["end_kept"], x["end_kept"])
        self.assertEqual(taxed["table"].loc[2025, "paid_on"], "not yet due")


class CompanyTest(unittest.TestCase):
    def setUp(self):
        self.tax = dict(DK, entity="company")

    def test_preset_nets_gains_and_losses_at_the_corporate_rate(self):
        r = effective_rules(self.tax)
        tax, bank = year_tax(100.0, 100.0, r)
        self.assertEqual((tax, bank), (0.0, 0.0))            # unlike a private person, a flat year costs nothing
        tax, bank = year_tax(10.0, 50.0, r)
        self.assertEqual((tax, bank), (0.0, 40.0))           # a net loss is carried forward
        tax, _ = year_tax(100.0, 0.0, r, bank)
        self.assertAlmostEqual(tax, 0.22 * 60)
        self.assertEqual(effective_rules(DK)["running_cost"], 0.0)

    def test_dividend_tax_bands_and_spreading(self):
        c = dict(DK["company"], dividend_threshold=79400, payout_years=1)
        self.assertAlmostEqual(dividend_tax(50000, c), 0.27 * 50000)
        self.assertAlmostEqual(dividend_tax(100000, c), 0.27 * 79400 + 0.42 * 20600)
        self.assertAlmostEqual(dividend_tax(100000, dict(c, payout_years=2)), 0.27 * 100000)
        self.assertEqual(dividend_tax(-5.0, c), 0.0)

    def test_running_costs_are_paid_and_deducted(self):
        idx = pd.date_range("2024-01-01", "2024-12-31", freq="D")
        eq = pd.Series(10000.0, index=idx)                   # all cash, no trades
        fx = fx_series({"2024-01-01": 1.0}, "2024-01-01", "2024-12-31")
        empty = fills([])
        x = after_tax(eq, empty, fx, effective_rules(dict(self.tax, company=dict(DK["company"], running_cost=365.0))),
                      final_prices={})
        self.assertAlmostEqual(x["running_costs"], 365.0 * (len(idx) - 1) / 365.0)
        self.assertAlmostEqual(x["end_kept"], 10000.0 - x["running_costs"], places=6)
        self.assertEqual(x["table"].loc[2024, "tax"], 0.0)   # a cost-only year: loss carried, no tax
        self.assertAlmostEqual(x["end_paid_out"], x["end_liquidated"])  # nothing above paid-in capital to pay out


class BacktestFillsTest(unittest.TestCase):
    def test_captured_orders_match_the_backtest(self):
        from test_core import make_cfg, make_panel
        cfg, panel = make_cfg(), make_panel()
        res, f = backtest_with_fills(panel, dict(cfg["params"]), cfg)
        self.assertGreater(len(f), 0)
        self.assertEqual(len(f), res.n_orders)
        self.assertAlmostEqual(float((f.qty.abs() * f.price).sum()), res.traded_value, places=6)
        self.assertAlmostEqual(float(f.fee.sum()), res.fees, places=6)


class TradeLogTest(unittest.TestCase):
    def _trader(self):
        t = trader_mod.Trader.__new__(trader_mod.Trader)
        t.mode, t.cfg = "live", {"live": {"trade_quote": "USDT"}}
        return t

    def test_log_keeps_fill_time_order_id_and_fee_coin_and_reads_back(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(trader_mod, "STATE_DIR", Path(tmp)):
            details = {"time": "2024-03-01T10:00:05+00:00", "quote": "USDT", "quote_amount": 50.0,
                       "fee_detail": "BNB:0.0001", "order_id": "123", "client_order_id": "cbabc"}
            self._trader()._log_trades([("BTC", 0.001, 50000.0, 0.05, details), ("ETH", -0.1, 3000.0, 0.3)])
            path = Path(tmp) / "trades.csv"
            with path.open(encoding="utf-8") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual(rows[0]["time_utc"], "2024-03-01T10:00:05+00:00")
            self.assertEqual((rows[0]["order_id"], rows[0]["fee_detail"]), ("123", "BNB:0.0001"))
            self.assertEqual(rows[1]["fee_detail"], "USDT:0.3")      # paper fills: fee in the quote
            back = read_trade_log(path, "USDT")
            self.assertEqual(list(back.qty), [0.001, -0.1])
            self.assertEqual(back.fee_asset.iloc[0], "BNB")
            self.assertAlmostEqual(back.fee_qty.iloc[0], 0.0001)

    def test_old_log_layout_is_kept_aside(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(trader_mod, "STATE_DIR", Path(tmp)):
            old = Path(tmp) / "trades.csv"
            old.write_text("time_utc,mode,coin,side,quantity,price,fee\n2024-01-01T00:00:00+00:00,paper,BTC,buy,1,10,0\n",
                           encoding="utf-8")
            self._trader()._log_trades([("BTC", -1.0, 12.0, 0.0)])
            kept = list(Path(tmp).glob("trades-old-*.csv"))
            self.assertEqual(len(kept), 1)
            self.assertIn("paper,BTC,buy", kept[0].read_text(encoding="utf-8"))
            self.assertEqual(len(read_trade_log(kept[0], "USDT")), 1)  # the old layout still reads


if __name__ == "__main__":
    unittest.main()

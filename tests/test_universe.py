"""Coin-universe filters: what may become a candidate, and where a ticker's history is split."""
import unittest

import numpy as np
import pandas as pd

from cryptobot.universe import (SHARE_WEEKEND_RATIO, exclusion_reason, split_at_gaps,
                                weekend_ratio)


def series(days=300, weekend_scale=1.0, vol=0.04, seed=0, start="2026-01-01"):
    """Daily closes; weekend moves scaled by `weekend_scale` (a share token: about 0.1-0.5)."""
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, periods=days, freq="D")
    r = rng.normal(0, vol, days)
    r[idx.dayofweek >= 5] *= weekend_scale
    return pd.DataFrame({"close": 100 * np.exp(np.cumsum(r))}, index=idx)


class Exclusions(unittest.TestCase):
    def test_bare_bull_and_bear_are_leveraged_tokens(self):
        crypto = series()
        for name in ("BULL", "BEAR"):
            self.assertEqual(exclusion_reason(name, {"BTC", "BULL", "BEAR"}, crypto), "leveraged token")
        self.assertEqual(exclusion_reason("ETHBULL", {"ETH", "ETHBULL"}, crypto), "leveraged token")

    def test_tokenized_share_is_excluded(self):
        share = series(weekend_scale=0.2, seed=1)
        self.assertLess(weekend_ratio(share["close"]), SHARE_WEEKEND_RATIO)
        self.assertEqual(exclusion_reason("NVDAB", {"NVDAB"}, share), "tokenized share or ETF")

    def test_crypto_ending_in_b_is_kept(self):
        for name in ("ARB", "BNB", "SHIB"):
            self.assertEqual(exclusion_reason(name, {name}, series(seed=2)), "")

    def test_quiet_weekends_alone_do_not_exclude(self):
        """Bitcoin's own weekend moves are about 0.58 of midweek ones: only a B-ticker is suspect."""
        self.assertEqual(exclusion_reason("BTC", {"BTC"}, series(weekend_scale=0.2, seed=3)), "")

    def test_too_few_weekends_to_judge(self):
        self.assertTrue(np.isnan(weekend_ratio(series(days=20, weekend_scale=0.1)["close"])))


class Splits(unittest.TestCase):
    def frame(self, closes, dates):
        return pd.DataFrame({"close": closes}, index=pd.DatetimeIndex(dates))

    def test_token_swap_across_short_gap_is_split(self):
        """COCOS: four days without a candle, then a price 1295x higher."""
        df = self.frame([1.0, 1.1, 1.0, 1295.0, 1300.0],
                        ["2021-01-17", "2021-01-18", "2021-01-19", "2021-01-23", "2021-01-24"])
        parts = split_at_gaps(df, "COCOS")
        self.assertEqual(sorted(parts), ["COCOS", "COCOS~2021"])
        self.assertEqual(len(parts["COCOS~2021"]), 3)
        self.assertEqual(float(parts["COCOS"]["close"].iloc[0]), 1295.0)

    def test_crash_without_missing_days_is_not_split(self):
        """LUNA, 12 May 2022: -99.97% in a day with no gap is a real market move."""
        df = self.frame([60.0, 1.0, 0.0003], ["2022-05-10", "2022-05-11", "2022-05-12"])
        self.assertEqual(list(split_at_gaps(df, "LUNA")), ["LUNA"])

    def test_short_gap_with_ordinary_move_is_not_split(self):
        df = self.frame([1.0, 1.0, 2.5], ["2023-01-01", "2023-01-02", "2023-01-06"])
        self.assertEqual(list(split_at_gaps(df, "X")), ["X"])

    def test_two_splits_in_one_year_keep_both_parts(self):
        df = self.frame([1.0, 1.0, 100.0, 100.0, 1.0, 1.0],
                        ["2023-01-01", "2023-01-02", "2023-01-06", "2023-01-07", "2023-03-01", "2023-03-02"])
        parts = split_at_gaps(df, "X")
        self.assertEqual(sorted(parts), ["X", "X~2023", "X~2023b"])
        self.assertEqual(sum(len(p) for p in parts.values()), len(df))


if __name__ == "__main__":
    unittest.main()

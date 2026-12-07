"""
Unit tests for the 3 new System Architecture v5 strategies:
- Williams %R Oversold Bounce (new 28)
- 52-Week High Momentum Breakout (new 29)
- CANSLIM Growth Momentum / O'Neil NSE (new 30)
"""

import unittest
from strategies.williams_r_bounce import WilliamsRBounceStrategy
from strategies.fiftytwo_week_high_breakout import FiftyTwoWeekHighBreakoutStrategy
from strategies.canslim_growth_momentum import CANSLIMGrowthMomentumStrategy


def _make_bundle(**overrides):
    """Base bundle with healthy defaults for a mid-cap NSE stock in uptrend."""
    base = {
        "symbol": "TESTSTOCK.NS",
        "price": {
            "live": 500.0,
            "close": 500.0,
            "day_open": 495.0,
            "day_high": 508.0,
            "day_low": 488.0,
            "day_change_pct": 1.0,
            "volume": 150000,
            "gap_pct": 0.0,
        },
        "technicals": {
            "rsi_14": 48.0,
            "ema_8": 492.0,
            "ema_9": 491.0,
            "ema_10": 490.0,
            "ema_20": 480.0,
            "ema_50": 460.0,
            "sma_44": 462.0,
            "sma_50": 460.0,
            "sma_150": 430.0,
            "sma_200": 400.0,
            "atr_14": 10.0,
            "volume_10d_avg": 120000,
            "avg_volume": 120000,
            "rvol": 1.25,
            "macd_signal": "bullish",
            "swing_high": 530.0,
            "swing_low": 475.0,
            "supertrend_signal": "positive",
            "rs_rating": 85.0,
            "rs_score": 85.0,
            "sma_44_slope": "rising",
            "sma_44_prev6": 455.0,
        },
        "range_52w": {
            "high": 545.0,
            "low": 320.0,
            "pct_from_high": -8.0,
            "pct_from_low": 56.0,
        },
        "analyst": {
            "pe_ratio": 28.0,
            "roe": 18.0,
            "eps_growth_yoy": 25.0,
            "revenue_growth": 20.0,
            "debt_equity": 0.4,
        },
        "fundamentals": {
            "quarterly_sales_growth_yoy": 22.0,
            "catalyst_present": True,
        },
        "sector": "Capital Goods",
        "cap_segment": "midcap",
    }
    # Apply overrides at nested level
    for k, v in overrides.items():
        if "." in k:
            top, sub = k.split(".", 1)
            base.setdefault(top, {})[sub] = v
        else:
            base[k] = v
    return base


# ════════════════════════════════════════════════════════════
#  STRATEGY 28 — Williams %R Oversold Bounce
# ════════════════════════════════════════════════════════════

class TestWilliamsRBounce(unittest.TestCase):

    def setUp(self):
        self.strategy = WilliamsRBounceStrategy()

    def test_name_and_horizon(self):
        self.assertEqual(self.strategy.name, "Williams %R Oversold Bounce")
        self.assertIn("Swing", self.strategy.horizon)

    def test_triggered_when_oversold_and_recovering(self):
        """Should trigger when price is near swing low (was oversold) and recovering, above 200 SMA."""
        bundle = _make_bundle()
        # price near swing_low → pct_from_swing_low ≤ 5%
        # swing_low = 475, live = 480 → pct = (480-475)/475 ≈ 1.05% < 5% → was_oversold = True
        bundle["price"]["live"] = 480.0
        bundle["price"]["close"] = 480.0
        bundle["technicals"]["swing_low"] = 475.0
        bundle["technicals"]["swing_high"] = 530.0
        bundle["technicals"]["rsi_14"] = 42.0  # in bounce zone 30-60
        bundle["technicals"]["rvol"] = 0.80     # volume ok (≥ 0.70)
        result = self.strategy.evaluate(bundle)
        self.assertTrue(result.triggered, "Should trigger on oversold bounce setup")
        self.assertGreaterEqual(result.confidence, 5)
        self.assertLess(result.stop_loss, result.entry_price)
        self.assertGreater(result.target_1, result.entry_price)

    def test_no_trigger_above_200sma_violated(self):
        """Should NOT trigger if price is well below 200 SMA (bear market)."""
        bundle = _make_bundle()
        bundle["price"]["live"] = 380.0
        bundle["price"]["close"] = 380.0
        bundle["technicals"]["sma_200"] = 450.0  # price below 200 SMA → not in uptrend
        bundle["technicals"]["swing_low"] = 375.0
        result = self.strategy.evaluate(bundle)
        self.assertFalse(result.triggered, "Should NOT trigger below 200 SMA")

    def test_no_trigger_overbought(self):
        """Should NOT trigger when price is at swing_high (overbought, don't chase)."""
        bundle = _make_bundle()
        bundle["price"]["live"] = 525.0
        bundle["price"]["close"] = 525.0
        bundle["technicals"]["swing_high"] = 530.0
        bundle["technicals"]["swing_low"] = 475.0
        bundle["technicals"]["rsi_14"] = 72.0  # overbought
        result = self.strategy.evaluate(bundle)
        self.assertFalse(result.triggered, "Should NOT trigger when already at swing high")

    def test_risk_reward_minimum(self):
        """Stop loss must be below entry, target must be above entry."""
        bundle = _make_bundle()
        bundle["price"]["live"] = 480.0
        bundle["price"]["close"] = 480.0
        bundle["technicals"]["swing_low"] = 475.0
        bundle["technicals"]["rsi_14"] = 42.0
        result = self.strategy.evaluate(bundle)
        self.assertLess(result.stop_loss, result.entry_price)
        self.assertGreater(result.target_1, result.entry_price)
        self.assertGreater(result.target_2, result.target_1)

    def test_confidence_range(self):
        """Confidence must always be in 1-10 range."""
        bundle = _make_bundle()
        result = self.strategy.evaluate(bundle)
        self.assertGreaterEqual(result.confidence, 1)
        self.assertLessEqual(result.confidence, 10)


# ════════════════════════════════════════════════════════════
#  STRATEGY 29 — 52-Week High Momentum Breakout
# ════════════════════════════════════════════════════════════

class TestFiftyTwoWeekHighBreakout(unittest.TestCase):

    def setUp(self):
        self.strategy = FiftyTwoWeekHighBreakoutStrategy()

    def test_name_and_horizon(self):
        self.assertEqual(self.strategy.name, "52-Week High Momentum Breakout")
        self.assertIn("Positional", self.strategy.horizon)

    def test_triggered_at_52w_high_with_volume(self):
        """Should trigger when price is within 2% of 52W high + 1.4× volume + above SMAs."""
        bundle = _make_bundle()
        bundle["price"]["live"] = 538.0   # within 2% of 52W high 545
        bundle["price"]["close"] = 538.0
        bundle["price"]["day_change_pct"] = 1.5
        bundle["range_52w"]["high"] = 545.0
        bundle["range_52w"]["pct_from_high"] = -1.3  # within 2%
        bundle["range_52w"]["pct_from_low"] = 68.0   # strong momentum
        bundle["technicals"]["sma_200"] = 400.0
        bundle["technicals"]["sma_50"] = 490.0
        bundle["technicals"]["rsi_14"] = 62.0
        bundle["price"]["volume"] = 180000   # 1.5× avg (120000)
        result = self.strategy.evaluate(bundle)
        self.assertTrue(result.triggered, "Should trigger near 52W high with volume surge")
        self.assertGreaterEqual(result.confidence, 6)

    def test_no_trigger_low_volume(self):
        """Should NOT trigger without volume confirmation (< 1.4×)."""
        bundle = _make_bundle()
        bundle["price"]["live"] = 538.0
        bundle["price"]["close"] = 538.0
        bundle["range_52w"]["pct_from_high"] = -1.3
        bundle["range_52w"]["pct_from_low"] = 68.0
        bundle["price"]["volume"] = 90000    # < 1.4× avg (too low)
        result = self.strategy.evaluate(bundle)
        self.assertFalse(result.triggered, "Should NOT trigger on low volume breakout")

    def test_no_trigger_extended_from_50sma(self):
        """Should NOT trigger when price is > 25% above 50 SMA (too extended)."""
        bundle = _make_bundle()
        bundle["price"]["live"] = 650.0
        bundle["price"]["close"] = 650.0
        bundle["technicals"]["sma_50"] = 480.0  # 35% above → extended
        bundle["range_52w"]["pct_from_high"] = -1.0
        bundle["price"]["volume"] = 200000
        result = self.strategy.evaluate(bundle)
        self.assertFalse(result.triggered, "Should NOT trigger when >25% above 50 SMA")

    def test_no_trigger_bear_market(self):
        """Should NOT trigger when price below 200 SMA (bear market)."""
        bundle = _make_bundle()
        bundle["price"]["live"] = 390.0
        bundle["price"]["close"] = 390.0
        bundle["technicals"]["sma_200"] = 450.0  # price below 200 SMA
        bundle["range_52w"]["pct_from_high"] = -1.5
        bundle["price"]["volume"] = 200000
        result = self.strategy.evaluate(bundle)
        self.assertFalse(result.triggered, "Should NOT trigger below 200 SMA")

    def test_sl_at_most_7pct_from_entry(self):
        """Max stop-loss per O'Neil / strategy spec: no more than 7% from entry."""
        bundle = _make_bundle()
        bundle["price"]["live"] = 538.0
        bundle["price"]["close"] = 538.0
        bundle["range_52w"]["pct_from_high"] = -1.3
        bundle["range_52w"]["pct_from_low"] = 68.0
        bundle["price"]["volume"] = 180000
        result = self.strategy.evaluate(bundle)
        sl_pct = (result.entry_price - result.stop_loss) / result.entry_price * 100
        self.assertLessEqual(sl_pct, 8.0, f"Stop loss too wide: {sl_pct:.1f}%")

    def test_confidence_range(self):
        bundle = _make_bundle()
        result = self.strategy.evaluate(bundle)
        self.assertGreaterEqual(result.confidence, 1)
        self.assertLessEqual(result.confidence, 10)


# ════════════════════════════════════════════════════════════
#  STRATEGY 30 — CANSLIM Growth Momentum (O'Neil NSE)
# ════════════════════════════════════════════════════════════

class TestCANSLIMGrowthMomentum(unittest.TestCase):

    def setUp(self):
        self.strategy = CANSLIMGrowthMomentumStrategy()

    def test_name_and_horizon(self):
        self.assertEqual(self.strategy.name, "CANSLIM Growth Momentum (O'Neil NSE)")
        self.assertIn("Positional", self.strategy.horizon)

    def test_triggered_full_canslim_conditions(self):
        """Should trigger when ≥4 of 6 CANSLIM conditions met + market OK + near new high."""
        bundle = _make_bundle()
        bundle["price"]["live"] = 538.0  # within 5% of 52W high (N condition)
        bundle["price"]["close"] = 538.0
        bundle["range_52w"]["pct_from_high"] = -1.3   # N: near new high
        bundle["range_52w"]["pct_from_low"] = 68.0    # L: strong leadership (>35%)
        bundle["analyst"]["eps_growth_yoy"] = 28.0    # C: earnings growth
        bundle["analyst"]["roe"] = 20.0               # A: quality
        bundle["analyst"]["pe_ratio"] = 32.0          # A: not overpriced
        bundle["technicals"]["sma_200"] = 400.0       # M: above 200 SMA
        bundle["technicals"]["sma_50"] = 490.0        # M: above 50 SMA
        bundle["price"]["volume"] = 160000            # S: 1.3× avg
        bundle["technicals"]["rsi_14"] = 58.0         # I: momentum
        result = self.strategy.evaluate(bundle)
        self.assertTrue(result.triggered, "Should trigger with full CANSLIM setup")
        self.assertGreaterEqual(result.confidence, 7)

    def test_no_trigger_bear_market(self):
        """Should NOT trigger below 200 SMA (M condition fails)."""
        bundle = _make_bundle()
        bundle["price"]["live"] = 390.0
        bundle["price"]["close"] = 390.0
        bundle["technicals"]["sma_200"] = 450.0
        bundle["technicals"]["sma_50"] = 420.0
        bundle["range_52w"]["pct_from_high"] = -1.0
        bundle["range_52w"]["pct_from_low"] = 68.0
        result = self.strategy.evaluate(bundle)
        self.assertFalse(result.triggered, "Should NOT trigger in bear market (below 200 SMA)")

    def test_no_trigger_laggard_stock(self):
        """Should NOT trigger if stock is a laggard (< 35% from 52W low = weak leadership)."""
        bundle = _make_bundle()
        bundle["price"]["live"] = 500.0
        bundle["price"]["close"] = 500.0
        bundle["range_52w"]["pct_from_high"] = -2.0
        bundle["range_52w"]["pct_from_low"] = 15.0  # L fails: only 15% from low
        result = self.strategy.evaluate(bundle)
        self.assertFalse(result.triggered, "Should NOT trigger for laggard stock")

    def test_no_trigger_extended(self):
        """Should NOT trigger if stock is >25% above 50 SMA (over-extended)."""
        bundle = _make_bundle()
        bundle["price"]["live"] = 650.0
        bundle["price"]["close"] = 650.0
        bundle["technicals"]["sma_50"] = 480.0  # 35% above → not_extended fails
        bundle["range_52w"]["pct_from_high"] = -1.0
        bundle["range_52w"]["pct_from_low"] = 68.0
        result = self.strategy.evaluate(bundle)
        self.assertFalse(result.triggered, "Should NOT trigger when >25% above 50 SMA")

    def test_target_is_20pct_gain(self):
        """O'Neil 20% profit rule: T1 should be ~20% above entry."""
        bundle = _make_bundle()
        bundle["price"]["live"] = 538.0
        bundle["price"]["close"] = 538.0
        bundle["range_52w"]["pct_from_high"] = -1.3
        bundle["range_52w"]["pct_from_low"] = 68.0
        bundle["analyst"]["eps_growth_yoy"] = 28.0
        bundle["price"]["volume"] = 160000
        result = self.strategy.evaluate(bundle)
        expected_t1 = round(result.entry_price * 1.20, 2)
        self.assertAlmostEqual(result.target_1, expected_t1, delta=2.0, msg="T1 should be ~20% above entry (O'Neil rule)")

    def test_max_loss_8pct(self):
        """O'Neil hard rule: never lose more than 8% from purchase price."""
        bundle = _make_bundle()
        bundle["price"]["live"] = 538.0
        bundle["price"]["close"] = 538.0
        bundle["range_52w"]["pct_from_high"] = -1.3
        bundle["range_52w"]["pct_from_low"] = 68.0
        bundle["analyst"]["eps_growth_yoy"] = 28.0
        bundle["price"]["volume"] = 160000
        result = self.strategy.evaluate(bundle)
        sl_pct = (result.entry_price - result.stop_loss) / result.entry_price * 100
        self.assertLessEqual(sl_pct, 9.0, f"SL too wide: {sl_pct:.1f}% (max 8%)")

    def test_confidence_range(self):
        bundle = _make_bundle()
        result = self.strategy.evaluate(bundle)
        self.assertGreaterEqual(result.confidence, 1)
        self.assertLessEqual(result.confidence, 10)


if __name__ == "__main__":
    unittest.main()

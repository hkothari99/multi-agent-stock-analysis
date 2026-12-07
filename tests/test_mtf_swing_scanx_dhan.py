"""
Unit Tests for Multi-Timeframe (MTF) Swing Trading Strategy (ScanX + Dhan)
========================================================================
Validates all 5 quantitative filters, bearish regime logic, risk management,
and lifecycle integration.
"""

import unittest
from strategies.mtf_swing_scanx_dhan import MTFSwingScanXDhanStrategy
from strategies.registry import StrategyRegistry
from trade_lifecycle import slugify_strategy


class TestMTFSwingScanXDhanStrategy(unittest.TestCase):
    def setUp(self):
        self.strat = MTFSwingScanXDhanStrategy()

    def _get_base_bundle(self):
        return {
            "price": {
                "live": 2500.0,
                "day_open": 2480.0,
                "day_high": 2510.0,
                "day_low": 2470.0,
            },
            "technicals": {
                "ema_20": 2420.0,
                "ema_50": 2350.0,
                "ema_200": 2100.0,
                "adx": 26.5,
                "crs_vs_nifty": 3.8,  # Outperforming Nifty 50 by 3.8%
                "swing_low": 2400.0,
                "swing_high": 2520.0,
            },
            "fundamentals": {
                "market_cap_cr": 85000.0  # Large-Cap (>20k Cr)
            },
            "support_resistance": {
                "swing_low": 2400.0,
                "swing_high": 2520.0,
            }
        }

    def test_01_all_five_conditions_met_triggers_long(self):
        bundle = self._get_base_bundle()
        sig = self.strat.evaluate(bundle)

        self.assertTrue(sig.triggered)
        self.assertEqual(sig.entry_price, 2500.0)
        self.assertGreater(sig.confidence, 7)
        # Verify Hard SL is below swing low / 20 EMA (around 2400 or max 5% risk)
        self.assertLess(sig.stop_loss, 2500.0)
        self.assertGreaterEqual(sig.stop_loss, 2500.0 * 0.95)
        # Verify Targets: T1 >= 6%, T2 >= 10%
        self.assertGreaterEqual(sig.target_1, 2500.0 * 1.06)
        self.assertGreaterEqual(sig.target_2, 2500.0 * 1.10)
        # Verify Dhan MTF 4x metadata
        self.assertEqual(sig.coded_exit_rules.get("leverage_multiplier"), 4.0)
        self.assertEqual(sig.coded_exit_rules.get("dhan_order_type"), "MTF_OR_CNC_GTT")
        self.assertEqual(sig.coded_exit_rules.get("scale_out_pct"), 50)

    def test_02_rejection_low_market_cap(self):
        bundle = self._get_base_bundle()
        bundle["fundamentals"]["market_cap_cr"] = 8500.0  # Small-Cap (< 20,000 Cr)
        sig = self.strat.evaluate(bundle)
        self.assertFalse(sig.triggered)

    def test_03_rejection_broken_ma_sequence(self):
        bundle = self._get_base_bundle()
        # Price below EMA 20
        bundle["price"]["live"] = 2400.0
        bundle["price"]["day_open"] = 2390.0
        sig = self.strat.evaluate(bundle)
        self.assertFalse(sig.triggered)

        # EMA 20 below EMA 50
        bundle = self._get_base_bundle()
        bundle["technicals"]["ema_20"] = 2300.0
        bundle["technicals"]["ema_50"] = 2350.0
        sig = self.strat.evaluate(bundle)
        self.assertFalse(sig.triggered)

    def test_04_rejection_adx_weak_trend(self):
        bundle = self._get_base_bundle()
        bundle["technicals"]["adx"] = 16.5  # ADX < 20
        sig = self.strat.evaluate(bundle)
        self.assertFalse(sig.triggered)

    def test_05_rejection_red_candle(self):
        bundle = self._get_base_bundle()
        # Red candle: Close < Open
        bundle["price"]["live"] = 2480.0
        bundle["price"]["day_open"] = 2500.0
        sig = self.strat.evaluate(bundle)
        self.assertFalse(sig.triggered)

    def test_06_rejection_underperforming_crs(self):
        bundle = self._get_base_bundle()
        # Underperforming Nifty 50
        bundle["technicals"]["crs_vs_nifty"] = -2.5
        sig = self.strat.evaluate(bundle)
        self.assertFalse(sig.triggered)

    def test_07_bearish_regime_short_trigger(self):
        bundle = self._get_base_bundle()
        # Bearish setup: EMA 20 < EMA 50, ADX >= 20, CRS underperforming, Red candle
        bundle["price"]["live"] = 2200.0
        bundle["price"]["day_open"] = 2250.0
        bundle["technicals"]["ema_20"] = 2280.0
        bundle["technicals"]["ema_50"] = 2380.0
        bundle["technicals"]["adx"] = 24.0
        bundle["technicals"]["crs_vs_nifty"] = -4.5

        sig = self.strat.evaluate(bundle)
        self.assertTrue(sig.triggered)
        self.assertIn("Short", sig.setup_details)
        self.assertLess(sig.target_1, 2200.0)
        self.assertGreater(sig.stop_loss, 2200.0)

    def test_08_registry_and_slug_integration(self):
        registry = StrategyRegistry()
        found = any(s.name == self.strat.name for s in registry.get_strategies())
        self.assertTrue(found, "MTFSwingScanXDhanStrategy must be registered in StrategyRegistry")

        slug = slugify_strategy(self.strat.name)
        self.assertEqual(slug, "mtf_swing_scanx_dhan")


if __name__ == "__main__":
    unittest.main()

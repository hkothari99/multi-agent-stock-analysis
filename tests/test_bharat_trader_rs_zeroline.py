"""
Unit Tests for Benchmark Relative Strength (RS) Zero-Line Strategy (Bharat Trader).
File: tests/test_bharat_trader_rs_zeroline.py
"""

import unittest
from strategies.bharat_trader_rs_zeroline import BharatTraderRSZeroLineStrategy
from strategies.registry import default_registry


class TestBharatTraderRSZeroLine(unittest.TestCase):

    def setUp(self):
        self.strategy = BharatTraderRSZeroLineStrategy()
        self.bullish_bundle = {
            "price": {
                "live": 1500.0,
                "close": 1500.0,
                "day_open": 1490.0,
                "day_high": 1515.0,
                "day_low": 1485.0
            },
            "technicals": {
                "period_n": 24,
                "rs_n_bars": 24,
                "stock_return_n": 18.5,
                "nifty_return_n": 11.2,
                "rs_zero_line": 7.3,        # 18.5 - 11.2 = +7.3% (Outperforming)
                "rsi_14": 62.5,             # > 50
                "supertrend_color": "green",# Positive
                "ema_5": 1492.0,
                "ema_21": 1450.0,
                "base_support_low": 1435.0   # Consolidation support
            },
            "fundamentals": {
                "market_cap_cr": 35000.0     # > 1,000 Cr
            }
        }

    def test_primary_bullish_trigger(self):
        signal = self.strategy.evaluate(self.bullish_bundle)
        self.assertTrue(signal.triggered)
        self.assertGreaterEqual(signal.confidence, 8)
        self.assertEqual(signal.entry_price, 1500.0)
        self.assertLess(signal.stop_loss, signal.entry_price)
        self.assertGreater(signal.target_1, signal.entry_price)
        self.assertIn("1 : 2.0", signal.risk_reward)
        self.assertIn("Bharat Trader RS Zero-Line", signal.setup_details)
        self.assertIn("5 EMA", signal.execution_rules)
        self.assertIn("21 EMA", signal.execution_rules)
        self.assertEqual(signal.coded_exit_rules["period_n"], 24)

    def test_rs_underperformance_invalidation(self):
        # Stock underperforming Nifty (RS < 0)
        bundle = dict(self.bullish_bundle)
        bundle["technicals"] = dict(bundle["technicals"])
        bundle["technicals"]["rs_zero_line"] = -2.5
        bundle["technicals"]["stock_return_n"] = 5.0
        bundle["technicals"]["nifty_return_n"] = 7.5
        signal = self.strategy.evaluate(bundle)
        self.assertFalse(signal.triggered)

    def test_rsi_filter_invalidation(self):
        # RSI <= 50 must invalidate
        bundle = dict(self.bullish_bundle)
        bundle["technicals"] = dict(bundle["technicals"])
        bundle["technicals"]["rsi_14"] = 46.0
        signal = self.strategy.evaluate(bundle)
        self.assertFalse(signal.triggered)

    def test_supertrend_red_invalidation(self):
        # SuperTrend Red must invalidate
        bundle = dict(self.bullish_bundle)
        bundle["technicals"] = dict(bundle["technicals"])
        bundle["technicals"]["supertrend_color"] = "red"
        signal = self.strategy.evaluate(bundle)
        self.assertFalse(signal.triggered)

    def test_liquidity_filter_invalidation(self):
        # Market Cap < 1,000 Cr must invalidate
        bundle = dict(self.bullish_bundle)
        bundle["fundamentals"] = dict(bundle["fundamentals"])
        bundle["fundamentals"]["market_cap_cr"] = 650.0
        signal = self.strategy.evaluate(bundle)
        self.assertFalse(signal.triggered)

    def test_secondary_21ema_pullback_add_point(self):
        # Price pulls back close to 21 EMA (e.g., live 1455 vs 21 EMA 1450) and bounces
        bundle = dict(self.bullish_bundle)
        bundle["price"] = dict(bundle["price"])
        bundle["technicals"] = dict(bundle["technicals"])
        bundle["price"]["live"] = 1455.0
        bundle["price"]["close"] = 1455.0
        bundle["price"]["day_open"] = 1448.0
        bundle["technicals"]["ema_21"] = 1450.0
        bundle["technicals"]["ema_5"] = 1460.0
        signal = self.strategy.evaluate(bundle)
        self.assertTrue(signal.triggered)
        self.assertGreaterEqual(signal.confidence, 9)
        self.assertIn("Secondary 21 EMA Pullback Add Point", signal.setup_details)

    def test_registry_registration(self):
        # Verify Core 17 strategy is registered in default_registry
        all_names = [s.name for s in default_registry.get_strategies()]
        self.assertIn("Benchmark Relative Strength (RS) Zero-Line Strategy (Bharat Trader)", all_names)


if __name__ == "__main__":
    unittest.main()

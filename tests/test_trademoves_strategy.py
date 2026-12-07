"""
Unit & Integration Tests for TRADEMOVES 15m ORB + 8 EMA Momentum Strategy.
Validates:
1. Bullish Breakout Trigger (Gap >= +1.5%, Close > 8 EMA, 8 EMA rising, RVOL >= 1.25x, Day Range Pos >= 65%).
2. Bearish Breakdown Trigger (Gap <= -1.5%, Close < 8 EMA, 8 EMA falling, RVOL >= 1.25x, Day Range Pos <= 35%).
3. Flat / Choppy Rejection (No gap, below EMA slope threshold).
4. Risk-to-Reward Calibration (Target 1 at 1:1.5, Target 2 at 1:2.0).
5. Backtest Runner Execution over synthetic OHLC data.
"""

import unittest
import numpy as np
import pandas as pd
from strategies.trademoves_orb import TradeMovesORBStrategy
from scoring import evaluate_trademoves_15m_orb
from backtest_engine import StrategyBacktestRunner


class TestTradeMovesORBStrategy(unittest.TestCase):

    def setUp(self):
        self.strat = TradeMovesORBStrategy()

    def test_01_bullish_breakout_trigger(self):
        """Test bullish breakout condition with gap up, rising 8 EMA, and delivery volume."""
        bundle = {
            "symbol": "TATAMOTORS.NS",
            "price": {
                "live": 1000.0,
                "day_open": 1018.0,
                "prev_close": 1000.0,
                "day_change_pct": 2.2,
                "day_high": 1025.0,
                "day_low": 1012.0
            },
            "technicals": {
                "ema_8": 998.0,
                "ema_8_slope": "up",
                "rvol": 1.6,
                "day_range_position_pct": 85.0
            }
        }
        sig = self.strat.evaluate(bundle)
        self.assertTrue(sig.triggered)
        self.assertEqual(sig.name, "TRADEMOVES 15m ORB + 8 EMA Momentum")
        self.assertEqual(sig.risk_reward, "1 : 1.5")
        self.assertIn("BULLISH_BREAKOUT", sig.setup_details)
        self.assertLess(sig.stop_loss, sig.entry_price)
        self.assertGreater(sig.target_1, sig.entry_price)

    def test_02_bearish_breakdown_trigger(self):
        """Test bearish breakdown condition with gap down, falling 8 EMA, and delivery volume."""
        bundle = {
            "symbol": "HDFCBANK.NS",
            "price": {
                "live": 1500.0,
                "day_open": 1465.0,
                "prev_close": 1500.0,
                "day_change_pct": -2.3,
                "day_high": 1470.0,
                "day_low": 1450.0
            },
            "technicals": {
                "ema_8": 1515.0,
                "ema_8_slope": "down",
                "rvol": 1.45,
                "day_range_position_pct": 20.0
            }
        }
        sig = self.strat.evaluate(bundle)
        self.assertTrue(sig.triggered)
        self.assertIn("BEARISH_BREAKDOWN", sig.setup_details)
        self.assertEqual(sig.risk_reward, "1 : 1.5 (Short)")
        self.assertGreater(sig.stop_loss, sig.entry_price)
        self.assertLess(sig.target_1, sig.entry_price)

    def test_03_choppy_rejection(self):
        """Test rejection when market open is flat and lacks momentum/volume."""
        bundle = {
            "symbol": "INFY.NS",
            "price": {
                "live": 1800.0,
                "day_open": 1802.0,
                "prev_close": 1800.0,
                "day_change_pct": 0.1,
                "day_high": 1808.0,
                "day_low": 1795.0
            },
            "technicals": {
                "ema_8": 1800.0,
                "ema_8_slope": "down",
                "rvol": 0.8,
                "day_range_position_pct": 50.0
            }
        }
        sig = self.strat.evaluate(bundle)
        self.assertFalse(sig.triggered)

    def test_04_scoring_helper_integration(self):
        """Test evaluate_trademoves_15m_orb standalone function in scoring module."""
        price_dict = {
            "live": 500.0, "day_open": 512.0, "prev_close": 500.0,
            "day_change_pct": 2.4, "day_high": 515.0, "day_low": 508.0
        }
        technicals_dict = {
            "ema_8": 496.0, "ema_8_slope": "up", "rvol": 1.7, "day_range_position_pct": 80.0
        }
        res = evaluate_trademoves_15m_orb(price_dict, technicals_dict)
        self.assertTrue(res["triggered"])
        self.assertEqual(res["direction"], "BULLISH_BREAKOUT")
        self.assertEqual(res["risk_reward"], "1 : 1.5")
        self.assertEqual(res["coded_exit_rules"]["hard_exit_condition"], "5m close reverse across 8 EMA or 15:15 IST Cutoff")

    def test_05_backtest_runner_execution(self):
        """Test backtest execution over synthetic price bars."""
        dates = pd.date_range("2025-01-01", periods=60, freq="B")
        np.random.seed(42)
        closes = 100.0 + np.cumsum(np.random.randn(60) * 1.5)
        highs = closes + np.random.uniform(0.5, 2.0, size=60)
        lows = closes - np.random.uniform(0.5, 2.0, size=60)
        opens = (closes + np.random.uniform(-1.0, 1.0, size=60))
        volumes = np.random.randint(50000, 200000, size=60)

        df = pd.DataFrame({
            "Open": opens, "High": highs, "Low": lows, "Close": closes, "Volume": volumes
        }, index=dates)

        runner = StrategyBacktestRunner(df, ticker="TEST.NS")
        report = runner.run_trademoves_15m_orb_backtest()
        self.assertIn("strategy_name", report)
        self.assertEqual(report["strategy_name"], "TRADEMOVES 15m ORB + 8 EMA")
        self.assertIn("win_rate_pct", report)
        self.assertIn("profit_factor", report)


if __name__ == "__main__":
    unittest.main()

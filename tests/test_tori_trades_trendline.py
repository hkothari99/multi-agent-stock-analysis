"""
Unit tests for Tori Trades Trendline Strategy (Bounce & Breakout).
Source / Masterclass: 'How To Trade TRENDLINES In UNDER 17 Minutes' by Tori Trades.
"""

import unittest
import pandas as pd
import numpy as np
from strategies.tori_trades_trendline import ToriTradesTrendlineStrategy
from backtest_engine import StrategyBacktestRunner


def _make_tori_bundle(**overrides):
    base = {
        "symbol": "TESTSTOCK.NS",
        "price": {
            "live": 500.0,
            "close": 500.0,
            "day_open": 494.0,
            "day_high": 505.0,
            "day_low": 489.0,
            "day_change_pct": 1.2,
            "volume": 200000,
        },
        "technicals": {
            "ema_20": 485.0,
            "sma_50": 470.0,
            "sma_200": 420.0,
            "rvol": 1.35,
            "volume_expansion": True,
            "rejection_candle": True
        },
        "support_resistance": {
            "trendline_support": 490.0,
            "trendline_touches": 3,
            "trendline_resistance": 520.0
        }
    }
    for k, v in overrides.items():
        if isinstance(v, dict) and k in base:
            base[k].update(v)
        else:
            base[k] = v
    return base


class TestToriTradesTrendlineStrategy(unittest.TestCase):

    def setUp(self):
        self.strat = ToriTradesTrendlineStrategy()

    def test_01_properties(self):
        """Verify strategy metadata conforms to BaseStrategy requirements."""
        self.assertIn("Tori Trades", self.strat.name)
        self.assertIn("Trendline", self.strat.name)
        self.assertEqual(self.strat.horizon, "Swing (3 to 15 Days)")

    def test_02_upward_trendline_bounce_triggers(self):
        """Verify Setup 1: Upward Trendline Bounce triggers with valid R:R >= 2.0."""
        bundle = _make_tori_bundle(
            support_resistance={
                "trendline_support": 492.0,
                "trendline_touches": 3
            },
            price={
                "live": 500.0,
                "day_open": 494.0,
                "day_low": 491.0,
                "day_high": 505.0
            }
        )
        sig = self.strat.evaluate(bundle)
        self.assertTrue(sig.triggered)
        self.assertEqual(sig.coded_exit_rules["setup_type"], "TRENDLINE_BOUNCE")
        self.assertGreaterEqual(sig.confidence, 8)
        self.assertLess(sig.stop_loss, sig.entry_price)
        self.assertGreater(sig.target_1, sig.entry_price)

        # Invariant: Minimum 1:2.0 Risk-to-Reward ratio for T1 and ~3.11 for T2
        risk = sig.entry_price - sig.stop_loss
        reward = sig.target_1 - sig.entry_price
        rr = reward / risk
        self.assertGreaterEqual(round(rr, 1), 2.0)
        rr_t2 = (sig.target_2 - sig.entry_price) / risk
        self.assertAlmostEqual(rr_t2, 3.11, places=1)
        rr_t2 = (sig.target_2 - sig.entry_price) / risk
        self.assertAlmostEqual(rr_t2, 3.11, places=1)
        self.assertEqual(sig.coded_exit_rules["scale_out_pct"], 50)
        self.assertEqual(sig.coded_exit_rules["stop_to_breakeven_at"], sig.target_1)

    def test_03_downward_trendline_breakout_triggers(self):
        """Verify Setup 2: Downward Trendline Breakout triggers on decisive break + volume."""
        bundle = _make_tori_bundle(
            support_resistance={
                "trendline_support": 450.0,  # far away
                "trendline_touches": 1,
                "trendline_resistance": 495.0  # broken out above 495
            },
            price={
                "live": 502.0,
                "day_open": 492.0,
                "day_low": 490.0,
                "day_high": 505.0
            },
            technicals={
                "rvol": 1.45,
                "volume_expansion": True,
                "sma_50": 480.0,
                "sma_200": 450.0
            }
        )
        sig = self.strat.evaluate(bundle)
        self.assertTrue(sig.triggered)
        self.assertEqual(sig.coded_exit_rules["setup_type"], "TRENDLINE_BREAKOUT")
        self.assertGreaterEqual(sig.confidence, 8)

        risk = sig.entry_price - sig.stop_loss
        reward = sig.target_1 - sig.entry_price
        rr = reward / risk
        self.assertGreaterEqual(round(rr, 1), 2.0)
        rr_t2 = (sig.target_2 - sig.entry_price) / risk
        self.assertAlmostEqual(rr_t2, 3.11, places=1)

    def test_04_no_trigger_when_support_broken(self):
        """Verify strategy does not trigger when trendline support is breached."""
        bundle = _make_tori_bundle(
            support_resistance={
                "trendline_support": 520.0,  # price is well below support
                "trendline_touches": 3,
                "trendline_resistance": 550.0
            },
            price={
                "live": 480.0,
                "day_open": 485.0,
                "day_low": 475.0,
                "day_high": 488.0
            }
        )
        sig = self.strat.evaluate(bundle)
        self.assertFalse(sig.triggered)
        self.assertIsNone(sig.coded_exit_rules.get("setup_type"))

    def test_05_backtest_runner_integration(self):
        """Verify StrategyBacktestRunner.run_tori_trades_trendline_backtest() executes cleanly."""
        # Create synthetic uptrend series with clear bounces
        dates = pd.date_range("2024-01-01", periods=100, freq="B")
        prices = [100.0]
        for idx in range(1, 100):
            # Upward trending series with periodic minor dips
            cycle = idx % 10
            change = 1.8 if cycle in (0, 1, 2, 3, 4, 8, 9) else -1.2
            prices.append(prices[-1] + change)

        closes = pd.Series(prices, index=dates)
        highs = closes + 2.0
        lows = closes - 1.5
        opens = closes.shift(1).fillna(closes.iloc[0])
        volumes = pd.Series([100000 + (i % 5) * 20000 for i in range(100)], index=dates)

        df = pd.DataFrame({
            "Open": opens, "High": highs, "Low": lows, "Close": closes, "Volume": volumes
        }, index=dates)

        runner = StrategyBacktestRunner(df, ticker="SYNTH.NS")
        res = runner.run_tori_trades_trendline_backtest()
        self.assertIn("strategy_name", res)
        self.assertIn("Tori Trades", res["strategy_name"])
        self.assertIn("win_rate_pct", res)
        self.assertIn("profit_factor", res)


if __name__ == "__main__":
    unittest.main()

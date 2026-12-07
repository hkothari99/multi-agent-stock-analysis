"""
Unit Test Suite for Vectorized Grid Optimizer & Institutional Metrics Engine.
Verifies VectorBT, Backtesting.py, and Freqtrade adaptations for Indian Equities.
"""

import unittest
import numpy as np
import pandas as pd
from vector_grid_optimizer import (
    calculate_institutional_metrics,
    filter_dynamic_pairlist,
    VectorizedStrategySweeper
)
from backtest_engine import StrategyBacktestRunner


class TestVectorOptimizerSuite(unittest.TestCase):

    def setUp(self):
        # Create a synthetic OHLCV dataset of 120 bars
        dates = pd.date_range("2024-01-01", periods=120, freq="B")
        np.random.seed(42)
        base_price = 1000.0 + np.cumsum(np.random.normal(1.5, 8.0, 120))
        high = base_price + np.random.uniform(5.0, 20.0, 120)
        low = base_price - np.random.uniform(5.0, 20.0, 120)
        open_p = low + np.random.uniform(2.0, 10.0, 120)
        close_p = base_price
        volume = np.random.uniform(500000, 2000000, 120)

        self.df = pd.DataFrame({
            "Open": open_p,
            "High": high,
            "Low": low,
            "Close": close_p,
            "Volume": volume
        }, index=dates)

    def test_calculate_institutional_metrics_empty(self):
        """Test edge case with empty return array."""
        res = calculate_institutional_metrics([])
        self.assertEqual(res["total_trades"], 0)
        self.assertEqual(res["sharpe_ratio"], 0.0)
        self.assertEqual(res["sqn"], 0.0)
        self.assertEqual(res["kelly_criterion_pct"], 0.0)

    def test_calculate_institutional_metrics_positive_series(self):
        """Test institutional metrics on a known series of returns."""
        returns = [4.2, -1.8, 6.5, -2.0, 5.1, 3.8, -1.5, 7.2]
        holdings = [5, 4, 6, 3, 5, 4, 3, 7]
        res = calculate_institutional_metrics(returns, holdings)

        self.assertEqual(res["total_trades"], 8)
        self.assertGreater(res["win_rate_pct"], 60.0)
        self.assertGreater(res["expectancy_pct"], 0.0)
        self.assertGreater(res["profit_factor"], 1.5)
        self.assertGreater(res["sqn"], 0.0)
        self.assertIn("Edge", res["sqn_rating"])
        self.assertGreater(res["sharpe_ratio"], 0.0)
        self.assertGreater(res["sortino_ratio"], 0.0)
        self.assertGreater(res["kelly_criterion_pct"], 0.0)
        self.assertGreaterEqual(res["half_kelly_pct"], 0.0)

    def test_van_tharp_sqn_formula(self):
        """Verify Van Tharp SQN matches sqrt(N) * (mean / std)."""
        returns = [2.0, 4.0, 6.0, 8.0]
        res = calculate_institutional_metrics(returns)
        arr = np.array(returns)
        expected_sqn = np.sqrt(len(arr)) * (np.mean(arr) / np.std(arr, ddof=1))
        self.assertAlmostEqual(res["sqn"], round(expected_sqn, 2), places=1)

    def test_filter_dynamic_pairlist_penny_stock(self):
        """Verify penny stocks (< ₹50) are rejected due to circuit risks."""
        df_penny = self.df.copy()
        df_penny["Close"] = 24.50
        passed, reason = filter_dynamic_pairlist(df_penny, "PENNY.NS")
        self.assertFalse(passed)
        self.assertIn("Penny stock", reason)

    def test_filter_dynamic_pairlist_liquid_stock(self):
        """Verify liquid stock with high turnover passes."""
        passed, reason = filter_dynamic_pairlist(self.df, "RELIANCE.NS")
        self.assertTrue(passed)
        self.assertIn("Liquid & Active", reason)

    def test_vectorized_sweeper_minervini(self):
        """Verify Minervini parameter sweep calculates combinations and plateau."""
        sweeper = VectorizedStrategySweeper(self.df, ticker="TEST.NS")
        sweep = sweeper.sweep_minervini_parameters(
            base_depth_range=[10.0, 14.0],
            rvol_range=[1.1, 1.4],
            target_range=[6.0, 10.0]
        )
        self.assertEqual(sweep["total_parameter_combinations"], 8)
        self.assertIn("profitable_combinations_pct", sweep)
        self.assertIn("robustness_status", sweep)
        self.assertIn("best_parameters", sweep)
        self.assertTrue(len(sweep["top_5_parameter_sets"]) > 0)

    def test_vectorized_sweeper_raschke(self):
        """Verify Linda Raschke Holy Grail parameter sweep."""
        sweeper = VectorizedStrategySweeper(self.df, ticker="TEST.NS")
        sweep = sweeper.sweep_raschke_holy_grail(
            adx_thresholds=[25.0, 30.0],
            ema_proximity_pct=[1.0, 2.0],
            holding_windows=[5, 10]
        )
        self.assertEqual(sweep["total_parameter_combinations"], 8)
        self.assertIn("robustness_status", sweep)
        self.assertIn("best_parameters", sweep)

    def test_backtest_runner_integration(self):
        """Verify StrategyBacktestRunner reports institutional metrics."""
        runner = StrategyBacktestRunner(self.df, ticker="TEST.NS")
        res = runner.run_minervini_swing()
        self.assertIn("sharpe_ratio", res)
        self.assertIn("sortino_ratio", res)
        self.assertIn("calmar_ratio", res)
        self.assertIn("sqn", res)
        self.assertIn("sqn_rating", res)
        self.assertIn("kelly_criterion_pct", res)
        self.assertIn("half_kelly_pct", res)


if __name__ == "__main__":
    unittest.main()

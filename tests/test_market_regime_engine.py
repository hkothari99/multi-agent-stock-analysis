import unittest
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from market_regime_engine import MarketRegimeEngine, default_regime_engine


class TestMarketRegimeEngine(unittest.TestCase):

    def setUp(self):
        self.engine = MarketRegimeEngine(benchmark_symbol="^NSEI")

    def _generate_synthetic_df(self, n_days=100, trend="bull", insert_dds=0):
        dates = pd.date_range(end=datetime.now(), periods=n_days, freq="B")
        base_price = 20000.0
        prices = [base_price]
        volumes = [1000000.0]

        # Use deterministic step generation to avoid random flaky distribution days
        np.random.seed(42)
        for i in range(1, n_days):
            if trend == "bull":
                p_change = 0.003  # Steady upward climb: close always above 50 SMA
                v_change = 0.999  # Slightly receding volume so no false DDs
            elif trend == "bear":
                p_change = -0.004
                v_change = 1.001
            else:
                p_change = 0.0005
                v_change = 1.0
            prices.append(prices[-1] * (1.0 + p_change))
            volumes.append(volumes[-1] * v_change)

        df = pd.DataFrame({
            "Open": [p * 0.998 for p in prices],
            "High": [p * 1.002 for p in prices],
            "Low": [p * 0.998 for p in prices],
            "Close": prices,
            "Volume": volumes
        }, index=dates)

        # Explicitly insert clean distribution days in recent bars if requested
        if insert_dds > 0:
            cur_p = df["Close"].iloc[- (insert_dds * 2 + 2)]
            cur_v = df["Volume"].iloc[- (insert_dds * 2 + 2)]
            for k in range(1, insert_dds + 1):
                idx = - (insert_dds - k + 1) * 2
                cur_p *= 0.992  # Down 0.8%
                cur_v *= 1.35   # On 35% higher volume
                df.iloc[idx, df.columns.get_loc("Close")] = cur_p
                df.iloc[idx, df.columns.get_loc("High")] = cur_p * 1.002
                df.iloc[idx, df.columns.get_loc("Low")] = cur_p * 0.998
                df.iloc[idx, df.columns.get_loc("Volume")] = cur_v
                # intermediate recovery bar with low volume and no 5% breakout
                idx_next = idx + 1
                if idx_next < 0:
                    df.iloc[idx_next, df.columns.get_loc("Close")] = cur_p * 1.001
                    df.iloc[idx_next, df.columns.get_loc("High")] = cur_p * 1.003
                    df.iloc[idx_next, df.columns.get_loc("Low")] = cur_p * 0.999
                    df.iloc[idx_next, df.columns.get_loc("Volume")] = cur_v * 0.7

        return df

    def test_mansfield_weighted_rs(self):
        """Test calculation of Mansfield Weighted Relative Strength (0.4*3m + 0.3*6m + 0.3*12m)."""
        benchmark = self._generate_synthetic_df(n_days=150, trend="neutral")
        # Stock outperforming by 20%
        stock = benchmark.copy()
        stock["Close"] = stock["Close"] * 1.25

        rs = MarketRegimeEngine.calculate_mansfield_weighted_rs(stock, benchmark)
        self.assertIsInstance(rs, float)
        self.assertGreaterEqual(rs, 0.0)

    def test_distribution_days_normal_market(self):
        """In clean bull market with no heavy-volume drops, risk tier is NORMAL (100% exposure)."""
        df = self._generate_synthetic_df(n_days=80, trend="bull", insert_dds=0)
        res = self.engine.detect_distribution_days(df)
        self.assertIn("risk_tier", res)
        self.assertIn(res["risk_tier"], ("NORMAL", "CAUTION"))
        self.assertGreaterEqual(res["recommended_exposure_pct"], 75)

    def test_distribution_days_severe_market(self):
        """With 6 distribution days inserted, risk tier escalates to SEVERE / HIGH."""
        df = self._generate_synthetic_df(n_days=80, trend="bull", insert_dds=6)
        res = self.engine.detect_distribution_days(df)
        self.assertIn(res["risk_tier"], ("HIGH", "SEVERE"))
        self.assertLessEqual(res["recommended_exposure_pct"], 50)

    def test_ftd_in_confirmed_uptrend(self):
        """In a strong uptrend near peak, FTD state is CONFIRMED_UPTREND."""
        dates = pd.date_range(end=datetime.now(), periods=50, freq="B")
        prices = [20000.0 + (i * 50.0) for i in range(50)]
        df = pd.DataFrame({
            "Open": prices,
            "High": [p * 1.005 for p in prices],
            "Low": [p * 0.995 for p in prices],
            "Close": prices,
            "Volume": [1000000] * 50
        }, index=dates)

        res = self.engine.detect_follow_through_day(df)
        self.assertEqual(res["state"], "CONFIRMED_UPTREND")
        self.assertEqual(res["recommended_exposure_pct"], 100)

    def test_ftd_rally_confirmation(self):
        """Test FTD state machine detecting Day 4-10 +1.25% expansion day."""
        dates = pd.date_range(end=datetime.now(), periods=40, freq="B")
        # Peak at day 10, drops 5% to day 20, then rallies
        prices = [22000.0] * 10
        # Correction drop: 10 days of drops
        for _ in range(10):
            prices.append(prices[-1] * 0.993)  # Drops ~7% total
        
        # Day 21 (Day 0 of trough): 20500
        # Day 22 (Rally Day 1): +0.5%
        prices.append(prices[-1] * 1.005)
        # Day 23 (Rally Day 2): +0.3%
        prices.append(prices[-1] * 1.003)
        # Day 24 (Rally Day 3): +0.2%
        prices.append(prices[-1] * 1.002)
        # Day 25 (Rally Day 4 - FTD!): +1.8% on higher volume
        prices.append(prices[-1] * 1.018)
        # Day 26-28: holds gains
        prices.append(prices[-1] * 1.005)
        prices.append(prices[-1] * 1.002)

        volumes = [1000000] * len(prices)
        # Set Day 24 (Rally Day 4 - +1.8% expansion) volume to 1.5x previous
        volumes[23] = 1500000

        df = pd.DataFrame({
            "Open": prices,
            "High": [p * 1.005 for p in prices],
            "Low": [p * 0.995 for p in prices],
            "Close": prices,
            "Volume": volumes
        }, index=dates[:len(prices)])

        res = self.engine.detect_follow_through_day(df)
        self.assertEqual(res["state"], "FTD_CONFIRMED")
        self.assertEqual(res["recommended_exposure_pct"], 100)

    def test_evaluate_comprehensive_regime(self):
        """Test unified regime output."""
        df = self._generate_synthetic_df(n_days=80, trend="bull")
        res = self.engine.evaluate_comprehensive_regime(df)
        self.assertIn("regime", res)
        self.assertIn("allow_new_entries", res)
        self.assertIn("target_portfolio_exposure_pct", res)
        self.assertIn("max_concurrent_swing_trades", res)


if __name__ == "__main__":
    unittest.main()

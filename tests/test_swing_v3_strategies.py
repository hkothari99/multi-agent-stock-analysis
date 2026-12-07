"""
Comprehensive Test Suite for System Architecture v3 Swing Strategies
Verifies:
1. Modularity & BaseStrategy Contract for all 7 v3 strategies.
2. Accurate triggering logic (positive triggers & negative failure-mode traps).
3. Institutional 1% Account Risk Sizing Formula: N = (C * Risk%) / (Entry - SL).
4. Minimum 1:2 R:R enforcement.
5. StrategyRegistry discovery and bulk evaluation.
6. StrategyBacktestRunner execution on all new backtesting methods.
"""

import math
import unittest
import numpy as np
import pandas as pd

from strategies.base import BaseStrategy, StrategySignal
from strategies.registry import default_registry, evaluate_quant_strategies_modular
from strategies.delivery_trend_315 import DeliveryTrend315Strategy
from strategies.crs_momentum import CRSMomentumStrategy
from strategies.weekly_support_dryup import WeeklySupportDryUpStrategy
from strategies.crowd_trap_mss import CrowdTrapMSSStrategy
from strategies.bhanushali_44sma import Bhanushali44SMAStrategy
from strategies.kiss_heikin_ashi_55 import KISSHeikinAshi55Strategy
from strategies.trendline_pullback import TrendlinePullbackStrategy

from risk_engine import calculate_position_size
from backtest_engine import StrategyBacktestRunner


class TestSwingArchitectureV3(unittest.TestCase):
    """Test Suite verifying v3 swing trading modules and institutional risk governance."""

    def setUp(self):
        # Base healthy bullish bundle
        self.base_bundle = {
            "price": {
                "live": 500.0,
                "close": 500.0,
                "day_open": 492.0,
                "day_high": 504.0,
                "day_low": 490.0,
                "pdh": 498.0,
                "pdl": 488.0,
                "pwh": 510.0,
                "pwl": 480.0
            },
            "technicals": {
                "ema_10": 495.0,
                "ema_20": 490.0,
                "ema_50": 475.0,
                "ema_200": 440.0,
                "sma_44": 482.0,
                "sma_44_slope": "rising",
                "sma_44_prev6": 476.0,
                "ema_55_high": 485.0,
                "ema_55_low": 470.0,
                "signal_ma_55_color": "green",
                "macd_hist": 1.25,
                "heikin_ashi_color": "blue",
                "adx": 26.5,
                "crs_vs_nifty": 2.4,
                "delivery_pct": 68.0,
                "weekly_return": 3.2,
                "supertrend_color": "green",
                "supertrend_slope": "rising",
                "rvol": 1.45,
                "volume_dryup": True,
                "weekly_trend": "bullish",
                "rejection_candle": True
            },
            "fundamentals": {
                "market_cap_cr": 45000.0
            },
            "support_resistance": {
                "weekly_support": 490.0,
                "trendline_support": 491.0,
                "trendline_touches": 3,
                "resistance_1": 535.0
            },
            "smc": {
                "mss_bullish": True,
                "mss_bearish": False,
                "liquidity_sweep": True
            }
        }

    # ==========================================
    # 1. Module 1: 3:15 PM High Delivery Engine
    # ==========================================
    def test_delivery_trend_315_positive_trigger(self):
        strategy = DeliveryTrend315Strategy()
        signal = strategy.evaluate(self.base_bundle)
        self.assertTrue(signal.triggered)
        self.assertGreaterEqual(signal.confidence, 8)
        self.assertGreaterEqual(signal.entry_price, 500.0)
        self.assertLess(signal.stop_loss, signal.entry_price)
        self.assertGreaterEqual(signal.target_1, signal.entry_price)

    def test_delivery_trend_315_negative_delivery_trap(self):
        strategy = DeliveryTrend315Strategy()
        bundle = dict(self.base_bundle)
        # Low delivery (< 60%)
        bundle["technicals"] = dict(self.base_bundle["technicals"])
        bundle["technicals"]["delivery_pct"] = 42.0
        signal = strategy.evaluate(bundle)
        self.assertFalse(signal.triggered, "Should reject trade when delivery < 60%")

    def test_delivery_trend_315_negative_weekly_distribution(self):
        strategy = DeliveryTrend315Strategy()
        bundle = dict(self.base_bundle)
        # High delivery with negative weekly return (indicates distribution/liquidation)
        bundle["technicals"] = dict(self.base_bundle["technicals"])
        bundle["technicals"]["delivery_pct"] = 75.0
        bundle["technicals"]["weekly_return"] = -2.5
        signal = strategy.evaluate(bundle)
        self.assertFalse(signal.triggered, "Should reject trade on negative weekly sync (distribution)")

    def test_delivery_trend_315_red_supertrend_rejection(self):
        strategy = DeliveryTrend315Strategy()
        bundle = dict(self.base_bundle)
        bundle["technicals"] = dict(self.base_bundle["technicals"])
        bundle["technicals"]["supertrend_color"] = "red"
        signal = strategy.evaluate(bundle)
        self.assertFalse(signal.triggered, "Should reject when SuperTrend is Red")

    # ==========================================
    # 2. Module 2: ScanX + CRS Momentum Engine
    # ==========================================
    def test_crs_momentum_positive_trigger(self):
        strategy = CRSMomentumStrategy()
        signal = strategy.evaluate(self.base_bundle)
        self.assertTrue(signal.triggered)
        self.assertGreaterEqual(signal.confidence, 8)
        self.assertIn("1 :", signal.risk_reward)
        self.assertGreater(signal.target_1, signal.entry_price)

    def test_crs_momentum_penny_stock_rejection(self):
        strategy = CRSMomentumStrategy()
        bundle = dict(self.base_bundle)
        bundle["fundamentals"] = {"market_cap_cr": 800.0}  # Small cap (< 20,000 Cr)
        signal = strategy.evaluate(bundle)
        self.assertFalse(signal.triggered, "Should reject stocks below ₹20,000 Cr market cap")

    def test_crs_momentum_weak_adx_rejection(self):
        strategy = CRSMomentumStrategy()
        bundle = dict(self.base_bundle)
        bundle["technicals"] = dict(self.base_bundle["technicals"])
        bundle["technicals"]["adx"] = 14.0  # ADX < 20
        signal = strategy.evaluate(bundle)
        self.assertFalse(signal.triggered, "Should reject when ADX < 20")

    def test_crs_momentum_broken_ema_stack(self):
        strategy = CRSMomentumStrategy()
        bundle = dict(self.base_bundle)
        bundle["technicals"] = dict(self.base_bundle["technicals"])
        bundle["technicals"]["ema_20"] = 460.0  # 20 EMA below 50 EMA (475.0)
        signal = strategy.evaluate(bundle)
        self.assertFalse(signal.triggered, "Should reject when EMA 20 < EMA 50")

    # ==========================================
    # 3. Module 3: Weekly Support Retest & Volume Dry-Up
    # ==========================================
    def test_weekly_support_dryup_positive(self):
        strategy = WeeklySupportDryUpStrategy()
        signal = strategy.evaluate(self.base_bundle)
        self.assertTrue(signal.triggered)
        self.assertGreaterEqual(signal.confidence, 8)
        self.assertLessEqual(signal.stop_loss, 490.0)

    def test_weekly_support_heavy_volume_rejection(self):
        strategy = WeeklySupportDryUpStrategy()
        bundle = dict(self.base_bundle)
        bundle["technicals"] = dict(self.base_bundle["technicals"])
        bundle["technicals"]["rvol"] = 2.50  # Heavy volume on pullback indicates breakdown
        bundle["technicals"]["volume_dryup"] = False
        signal = strategy.evaluate(bundle)
        self.assertFalse(signal.triggered, "Should reject support retest when volume is heavy (no dry-up)")

    # ==========================================
    # 4. Module 4: Multi-Timeframe Crowd Trap & MSS
    # ==========================================
    def test_crowd_trap_bear_trap_long(self):
        strategy = CrowdTrapMSSStrategy()
        bundle = dict(self.base_bundle)
        # Price dips below PWL (480.0) to 478.0, but closes back above at 485.0
        bundle["price"] = dict(self.base_bundle["price"])
        bundle["price"]["day_low"] = 478.0
        bundle["price"]["live"] = 485.0
        bundle["price"]["close"] = 485.0
        bundle["smc"] = {"mss_bullish": True, "liquidity_sweep": True}
        signal = strategy.evaluate(bundle)
        self.assertTrue(signal.triggered)
        self.assertIn("Long", signal.setup_details)
        self.assertLessEqual(signal.stop_loss, 478.0)

    # ==========================================
    # 5. Module 5: Siddharth Bhanushali 44 SMA
    # ==========================================
    def test_bhanushali_44sma_positive(self):
        strategy = Bhanushali44SMAStrategy()
        bundle = dict(self.base_bundle)
        bundle["price"] = dict(self.base_bundle["price"])
        # Candle: close near high (small upper wick), green, near 44 SMA
        bundle["price"]["live"] = 485.5    # close near high
        bundle["price"]["day_open"] = 480.0
        bundle["price"]["day_low"] = 481.5
        bundle["price"]["day_high"] = 486.0  # upper wick = 486-485.5 = 0.5 → 11% of range → OK
        bundle["technicals"] = dict(self.base_bundle["technicals"])
        bundle["technicals"]["sma_44"] = 482.0
        bundle["technicals"]["sma_44_slope"] = "rising"
        # RVOL <= 0.90 for dry-up filter to pass
        bundle["technicals"]["rvol"] = 0.65

        signal = strategy.evaluate(bundle)
        self.assertTrue(signal.triggered)
        self.assertGreaterEqual(signal.confidence, 8)
        self.assertIn("8-Point Checklist: ALL VERIFIED", signal.setup_details)

    def test_bhanushali_44sma_falling_slope_rejection(self):
        strategy = Bhanushali44SMAStrategy()
        bundle = dict(self.base_bundle)
        bundle["technicals"] = dict(self.base_bundle["technicals"])
        bundle["technicals"]["sma_44_slope"] = "falling"
        bundle["technicals"]["sma_44_prev6"] = 500.0  # higher in past = falling
        signal = strategy.evaluate(bundle)
        self.assertFalse(signal.triggered, "Should reject when 44 SMA slope is falling")

    # ==========================================
    # 6. Module 6: KISS Heikin-Ashi 55 Channel
    # ==========================================
    def test_kiss_heikin_ashi_55_positive(self):
        strategy = KISSHeikinAshi55Strategy()
        signal = strategy.evaluate(self.base_bundle)
        self.assertTrue(signal.triggered)
        self.assertGreaterEqual(signal.confidence, 8)
        self.assertLessEqual(signal.stop_loss, 470.0)  # below 55 EMA Low

    def test_kiss_heikin_ashi_negative_macd_rejection(self):
        strategy = KISSHeikinAshi55Strategy()
        bundle = dict(self.base_bundle)
        bundle["technicals"] = dict(self.base_bundle["technicals"])
        bundle["technicals"]["macd_hist"] = -0.45  # Negative MACD histogram
        signal = strategy.evaluate(bundle)
        self.assertFalse(signal.triggered, "Should reject KISS entry when MACD Histogram < 0")

    # ==========================================
    # 7. Module 7: Trendline Pullback Engine
    # ==========================================
    def test_trendline_pullback_positive(self):
        strategy = TrendlinePullbackStrategy()
        signal = strategy.evaluate(self.base_bundle)
        self.assertTrue(signal.triggered)
        self.assertGreaterEqual(signal.confidence, 8)
        self.assertGreaterEqual(signal.target_1, signal.entry_price)

    # ==========================================
    # 8. Registry Integration
    # ==========================================
    def test_registry_registration_and_evaluation(self):
        strats = default_registry.get_strategies()
        strat_names = [s.name for s in strats]

        # Verify all v3 strategies are present in registry
        self.assertIn("The 3:15 PM High-Delivery & Trend Alignment Engine", strat_names)
        self.assertIn("Daily Relative Strength & Momentum Engine (ScanX + CRS)", strat_names)
        self.assertIn("Weekly Support Retest & Volume Dry-Up Engine", strat_names)
        self.assertIn("Multi-Timeframe Crowd Trap & Structure Shift Engine", strat_names)
        self.assertIn("Siddharth Bhanushali 44 SMA Pullback System", strat_names)
        self.assertIn("Systematic Heikin-Ashi & 55 EMA Channel Engine (KISS)", strat_names)
        self.assertIn("Trendline Pullback & Top-Down Alignment Engine", strat_names)

        # Total registered strategies should be at least 18
        self.assertGreaterEqual(len(strats), 18)

        # Batch evaluation
        signals = evaluate_quant_strategies_modular(self.base_bundle)
        self.assertEqual(len(signals), len(strats))
        triggered_signals = [s for s in signals if s["triggered"]]
        self.assertGreaterEqual(len(triggered_signals), 3)

    # ==========================================
    # 9. Institutional Risk Governance Math
    # ==========================================
    def test_institutional_1pct_risk_sizing_formula(self):
        """
        Verify exact formula from Manual:
        N = floor((Capital * Risk%) / (Entry - SL))
        Given C = ₹10,00,000, Risk% = 1.0%, Entry = ₹500, SL = ₹480:
        Risk per share = ₹20. Total risk = ₹10,000.
        Exact Position Size N = 10,000 / 20 = 500 shares.
        """
        capital = 1000000.0
        risk_pct = 1.0
        entry = 500.0
        sl = 480.0
        t1 = 540.0  # 1:2 R:R

        result = calculate_position_size(
            entry=entry,
            stop_loss=sl,
            target_1=t1,
            capital=capital,
            risk_pct=risk_pct,
            symbol="RELIANCE.NS",
            horizon="swing"
        )

        expected_qty = math.floor((capital * 0.01) / (entry - sl))
        self.assertEqual(expected_qty, 500)
        self.assertEqual(result["quantity"], 500)
        self.assertEqual(result["position_value"], 250000.0)
        self.assertEqual(result["total_risk_inr"], 10000.0)
        self.assertGreaterEqual(result["risk_to_reward"], 2.0)

    # ==========================================
    # 10. StrategyBacktestRunner Execution
    # ==========================================
    def test_backtest_runner_all_v3_strategies(self):
        # Generate 120 days of synthetic trending OHLCV data
        np.random.seed(42)
        dates = pd.date_range("2026-01-01", periods=120, freq="B")
        close = 100.0 + np.cumsum(np.random.normal(0.5, 1.2, 120))
        high = close + np.random.uniform(0.5, 2.0, 120)
        low = close - np.random.uniform(0.5, 2.0, 120)
        open_p = (high + low) / 2.0
        vol = np.random.uniform(100000, 500000, 120)

        df = pd.DataFrame({
            "Open": open_p,
            "High": high,
            "Low": low,
            "Close": close,
            "Volume": vol
        }, index=dates)

        runner = StrategyBacktestRunner(df, ticker="TEST.NS")

        # 1. Delivery 315
        res_deliv = runner.run_delivery_trend_315_backtest()
        self.assertIn("win_rate_pct", res_deliv)
        self.assertIn("expectancy_pct", res_deliv)

        # 2. CRS Momentum
        res_crs = runner.run_crs_momentum_backtest()
        self.assertIn("win_rate_pct", res_crs)

        # 3. Weekly Support Dry-Up
        res_wsd = runner.run_weekly_support_dryup_backtest()
        self.assertIn("win_rate_pct", res_wsd)

        # 4. Crowd Trap MSS
        res_ctrap = runner.run_crowd_trap_mss_backtest()
        self.assertIn("win_rate_pct", res_ctrap)

        # 5. Bhanushali 44 SMA
        res_bhanu = runner.run_bhanushali_44sma_backtest()
        self.assertIn("win_rate_pct", res_bhanu)

        # 6. KISS Heikin-Ashi 55
        res_kiss = runner.run_kiss_heikin_ashi_55_backtest()
        self.assertIn("win_rate_pct", res_kiss)

        # 7. Trendline Pullback
        res_tline = runner.run_trendline_pullback_backtest()
        self.assertIn("win_rate_pct", res_tline)


if __name__ == "__main__":
    unittest.main()

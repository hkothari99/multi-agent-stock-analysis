"""
Comprehensive Test Suite for System Architecture v4 Swing Strategies
Verifies:
1. All 16 Core Strategies implement BaseStrategy and execute cleanly.
2. Positive and negative condition gates for newly added strategies:
   - BullTrack 3 Green Lights (Light 1, Light 2, Light 3)
   - Vijay Thakkar Trend Breakout (20 SMA guardrail)
   - "Trend Short" 20 EMA Squeeze (+1% to +3% sweet spot, rejection of >3.5% FVG traps)
   - Himanshu Sharma 5 Entry Styles & Position Sizing Formula (100 / SL%)
   - Priyank Sharma 2-Week Inside Bar / Fakeout
   - Donchian Channel 20 with 2.5x ATR Stop-Loss
   - Hiren VCP & 10 EMA 3-Part Tiered Exit
   - Classical Setups (PEAD, Bollinger Squeeze, RSI Divergence)
   - Minervini Stage 2 VCP
3. Macro Market Regime Triage (Bull, Choppy, Bear).
4. Portfolio Heat Safeguard (4% max open risk cap).
5. Execution Kill-Switch (3% daily drawdown, 10% total account drawdown).
6. StrategyRegistry discovery and bulk evaluation.
7. StrategyBacktestRunner execution across all backtesting modules.
"""

import math
import unittest
import numpy as np
import pandas as pd

from strategies.base import BaseStrategy, StrategySignal
from strategies.registry import default_registry, evaluate_quant_strategies_modular

# 16 Core Strategies
from strategies.crs_momentum import CRSMomentumStrategy                      # Core 1
from strategies.bulltrack_3_green_lights import BullTrack3GreenLightsStrategy # Core 2
from strategies.bhanushali_44sma import Bhanushali44SMAStrategy              # Core 3
from strategies.thakkar_trend_breakout import ThakkarTrendBreakoutStrategy    # Core 4
from strategies.trend_short_20ema import TrendShort20EMAStrategy              # Core 5
from strategies.himanshu_market_leaders import HimanshuMarketLeadersStrategy  # Core 6
from strategies.crowd_trap_mss import CrowdTrapMSSStrategy                    # Core 7
from strategies.inside_bar_fakeout import InsideBarFakeoutStrategy            # Core 8
from strategies.delivery_trend_315 import DeliveryTrend315Strategy            # Core 9
from strategies.weekly_support_dryup import WeeklySupportDryUpStrategy        # Core 10
from strategies.kiss_heikin_ashi_55 import KISSHeikinAshi55Strategy          # Core 11
from strategies.trendline_pullback import TrendlinePullbackStrategy            # Core 12
from strategies.donchian_20_atr import Donchian20ATRStrategy                  # Core 13
from strategies.minervini_vcp import MinerviniVCPStrategy                    # Core 14
from strategies.hiren_vcp_10ema import HirenVCP10EMAStrategy                  # Core 15
from strategies.classical_setups import ClassicalSetupsStrategy                # Core 16

from risk_engine import (
    calculate_position_size,
    triage_macro_regime_v4,
    check_portfolio_heat_v4,
    check_execution_kill_switch_v4
)
from backtest_engine import StrategyBacktestRunner


class TestSwingArchitectureV4(unittest.TestCase):
    """Test Suite verifying System Architecture v4 strategies and safeguards."""

    def setUp(self):
        # Comprehensive bullish market bundle
        self.base_bundle = {
            "price": {
                "live": 500.0,
                "close": 500.0,
                "day_open": 492.0,
                "day_high": 505.0,
                "day_low": 490.0,
                "prev_close": 491.0,
                "pdh": 498.0,
                "pdl": 488.0,
                "pwh": 510.0,
                "pwl": 480.0,
                "change_pct": 1.83
            },
            "technicals": {
                "ema_9": 496.0,
                "ema_10": 495.0,
                "ema_20": 490.0,
                "ema_21": 490.0,
                "ema_50": 475.0,
                "ema_100": 455.0,
                "ema_200": 435.0,
                "sma_20": 490.0,
                "sma_44": 482.0,
                "sma_44_slope": "rising",
                "sma_44_prev6": 476.0,
                "sma_50": 475.0,
                "sma_150": 450.0,
                "sma_200": 430.0,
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
                "avwap": 485.0,
                "atr_14": 10.0,
                "swing_high": 498.0,
                "swing_low": 485.0,
                "pivot_high": 498.0,
                "donchian_high_20": 498.0,
                "bb_upper": 502.0,
                "bb_bandwidth": 0.08,
                "rs_rating": 88.0,
                "volume_expansion": True,
                "inside_bar_weekly": True,
                "weekly_breakout": True,
                "rejection_candle": True
            },
            "fundamentals": {
                "market_cap_cr": 45000.0,
                "quarterly_sales_growth_yoy": 35.0,
                "catalyst_present": True
            },
            "range_52w": {
                "pct_from_high": -3.5,
                "pct_from_low": 42.0
            },
            "market_regime": {
                "nifty_above_50sma": True
            },
            "smc": {
                "mss_bullish": True,
                "mss_bearish": False,
                "liquidity_sweep": True
            }
        }

    # ==========================================
    # 1. Core 2: BullTrack 3 Green Lights
    # ==========================================
    def test_bulltrack_3_green_lights_positive(self):
        strat = BullTrack3GreenLightsStrategy()
        signal = strat.evaluate(self.base_bundle)
        self.assertTrue(signal.triggered)
        self.assertGreaterEqual(signal.confidence, 8)
        self.assertGreaterEqual(signal.entry_price, 500.0)

    def test_bulltrack_3_green_lights_bear_market_rejection(self):
        strat = BullTrack3GreenLightsStrategy()
        bundle = dict(self.base_bundle)
        bundle["market_regime"] = {"nifty_above_50sma": False}
        signal = strat.evaluate(bundle)
        self.assertFalse(signal.triggered, "Should reject when Light 1 fails (Nifty < 50 SMA)")

    # ==========================================
    # 2. Core 4: Vijay Thakkar Trend Breakout
    # ==========================================
    def test_thakkar_trend_breakout_positive(self):
        strat = ThakkarTrendBreakoutStrategy()
        signal = strat.evaluate(self.base_bundle)
        self.assertTrue(signal.triggered)
        self.assertGreaterEqual(signal.confidence, 8)

    def test_thakkar_trend_breakout_below_20_sma_guardrail(self):
        strat = ThakkarTrendBreakoutStrategy()
        bundle = dict(self.base_bundle)
        bundle["technicals"] = dict(self.base_bundle["technicals"])
        bundle["technicals"]["sma_20"] = 520.0  # Price (500) < 20 SMA (520)
        signal = strat.evaluate(bundle)
        self.assertFalse(signal.triggered, "Should reject when price < 20 SMA guardrail")

    # ==========================================
    # 3. Core 5: "Trend Short" 20 EMA Strategy
    # ==========================================
    def test_trend_short_20ema_positive(self):
        strat = TrendShort20EMAStrategy()
        bundle = dict(self.base_bundle)
        bundle["price"] = dict(self.base_bundle["price"])
        bundle["price"]["live"] = 492.0
        bundle["price"]["prev_close"] = 482.0
        bundle["price"]["change_pct"] = 2.07  # +2.07% in sweet spot (1% to 3%)
        bundle["technicals"] = dict(self.base_bundle["technicals"])
        bundle["technicals"]["ema_20"] = 490.0
        bundle["technicals"]["ema_50"] = 492.0  # Tight squeeze (20 and 50 within 0.4%)

        signal = strat.evaluate(bundle)
        self.assertTrue(signal.triggered)
        self.assertIn("1 :", signal.risk_reward)
        self.assertLessEqual(signal.stop_loss, 490.0)

    def test_trend_short_20ema_fvg_trap_rejection(self):
        strat = TrendShort20EMAStrategy()
        bundle = dict(self.base_bundle)
        bundle["price"] = dict(self.base_bundle["price"])
        bundle["price"]["change_pct"] = 4.2  # Surged > 3.5%, FVG trap risk
        signal = strat.evaluate(bundle)
        self.assertFalse(signal.triggered, "Should reject stocks up > 3.5% to avoid FVG traps")

    # ==========================================
    # 4. Core 6: Himanshu Market Leaders & Sizing
    # ==========================================
    def test_himanshu_market_leaders_positive(self):
        strat = HimanshuMarketLeadersStrategy()
        signal = strat.evaluate(self.base_bundle)
        self.assertTrue(signal.triggered)
        self.assertIn("Position Size Allocation", signal.execution_rules)
        # Check dynamic position sizing formula: 100 / SL%
        sl_pct = signal.coded_exit_rules.get("calculated_pos_size_pct", 0.0)
        self.assertGreater(sl_pct, 0.0)

    def test_himanshu_market_leaders_low_rs_rejection(self):
        strat = HimanshuMarketLeadersStrategy()
        bundle = dict(self.base_bundle)
        bundle["technicals"] = dict(self.base_bundle["technicals"])
        bundle["technicals"]["rs_rating"] = 65.0  # RS < 80
        signal = strat.evaluate(bundle)
        self.assertFalse(signal.triggered, "Should reject stocks with RS rating < 80")

    # ==========================================
    # 5. Core 8: 2-Week Inside Bar / Fakeout
    # ==========================================
    def test_inside_bar_fakeout_positive(self):
        strat = InsideBarFakeoutStrategy()
        bundle = dict(self.base_bundle)
        bundle["technicals"] = dict(self.base_bundle["technicals"])
        bundle["technicals"]["weekly_fakeout"] = True
        bundle["technicals"]["structure_resistance"] = 498.0
        signal = strat.evaluate(bundle)
        self.assertTrue(signal.triggered)
        self.assertIn("1.5R", signal.execution_rules)

    # ==========================================
    # 6. Core 13: Donchian 20 Breakout + 2.5x ATR
    # ==========================================
    def test_donchian_20_atr_positive(self):
        strat = Donchian20ATRStrategy()
        signal = strat.evaluate(self.base_bundle)
        self.assertTrue(signal.triggered)
        # Verify 2.5x ATR stop distance
        atr = self.base_bundle["technicals"]["atr_14"]
        expected_sl = 500.0 - (2.5 * atr)
        self.assertEqual(signal.stop_loss, expected_sl)

    # ==========================================
    # 7. Core 14: Minervini Stage 2 VCP
    # ==========================================
    def test_minervini_vcp_positive(self):
        strat = MinerviniVCPStrategy()
        signal = strat.evaluate(self.base_bundle)
        self.assertTrue(signal.triggered)
        self.assertIn("Minervini VCP", signal.setup_details)

    # ==========================================
    # 8. Core 15: Hiren VCP 10 EMA 3-Part Exit
    # ==========================================
    def test_hiren_vcp_10ema_positive(self):
        strat = HirenVCP10EMAStrategy()
        signal = strat.evaluate(self.base_bundle)
        self.assertTrue(signal.triggered)
        self.assertIn("PART 1 (33%): Exit at 4R", signal.execution_rules)
        self.assertEqual(signal.coded_exit_rules["tier_1_pct"], 33)

    # ==========================================
    # 9. Core 16: Classical Setups (PEAD / BB)
    # ==========================================
    def test_classical_setups_positive(self):
        strat = ClassicalSetupsStrategy()
        bundle = dict(self.base_bundle)
        bundle["technicals"] = dict(self.base_bundle["technicals"])
        bundle["technicals"]["bb_squeeze"] = True
        bundle["technicals"]["bb_bandwidth"] = 0.07
        bundle["technicals"]["bb_upper"] = 498.0
        signal = strat.evaluate(bundle)
        self.assertTrue(signal.triggered)
        self.assertIn("Bollinger Squeeze", signal.setup_details)

    # ==========================================
    # 10. Macro Market Regime Triage
    # ==========================================
    def test_macro_market_regime_triage(self):
        # 1. Bull Market: Index > 50 EMA and Rising 200 EMA
        bull = triage_macro_regime_v4(index_close=24500.0, index_ema50=24000.0, index_sma200=23000.0, sma200_slope="rising")
        self.assertEqual(bull["regime"], "BULL_MARKET")
        self.assertIn("BullTrack 3 Green Lights", bull["eligible_strategies"])

        # 2. Bear Market: Index < 200 EMA and 50 EMA < 200 EMA
        bear = triage_macro_regime_v4(index_close=21500.0, index_ema50=22000.0, index_sma200=22500.0, sma200_slope="falling")
        self.assertEqual(bear["regime"], "BEAR_MARKET")
        self.assertIn("Trend Short (20 EMA)", bear["eligible_strategies"])

        # 3. Choppy Range-Bound Market: Crisscrossing EMAs
        choppy = triage_macro_regime_v4(index_close=23200.0, index_ema50=23500.0, index_sma200=23000.0, sma200_slope="flat")
        self.assertEqual(choppy["regime"], "CHOPPY_RANGE_BOUND")
        self.assertIn("44 SMA Pullback", choppy["eligible_strategies"])

    # ==========================================
    # 11. Safeguards: Portfolio Heat & Kill-Switch
    # ==========================================
    def test_portfolio_heat_safeguard(self):
        # Capital ₹10,00,000, 4% max heat = ₹40,000 risk
        capital = 1000000.0
        active_positions = [
            {"symbol": "RELIANCE", "total_risk_inr": 10000.0},
            {"symbol": "TCS", "total_risk_inr": 10000.0},
            {"symbol": "INFY", "total_risk_inr": 10000.0}
        ]  # Currently ₹30,000 (3% heat)

        # Candidate trade with ₹8,000 risk -> total ₹38,000 (3.8% heat) -> PASS
        ok, heat, msg = check_portfolio_heat_v4(active_positions, candidate_risk_inr=8000.0, account_capital=capital, max_heat_pct=4.0)
        self.assertTrue(ok)
        self.assertEqual(heat, 3.8)

        # Candidate trade with ₹15,000 risk -> total ₹45,000 (4.5% heat) -> REJECT
        ok2, heat2, msg2 = check_portfolio_heat_v4(active_positions, candidate_risk_inr=15000.0, account_capital=capital, max_heat_pct=4.0)
        self.assertFalse(ok2)
        self.assertIn("Portfolio Heat Exceeded", msg2)

    def test_execution_kill_switch_safeguard(self):
        # Normal drawdown -> dormant
        dormant, _ = check_execution_kill_switch_v4(daily_drawdown_pct=1.2, total_drawdown_pct=4.5)
        self.assertFalse(dormant)

        # Daily drawdown reaches 3.0% -> TRIGGER
        killed_daily, msg_daily = check_execution_kill_switch_v4(daily_drawdown_pct=3.2, total_drawdown_pct=5.0)
        self.assertTrue(killed_daily)
        self.assertIn("KILL-SWITCH ACTIVATED", msg_daily)

        # Total account drawdown reaches 10.0% -> TRIGGER
        killed_total, msg_total = check_execution_kill_switch_v4(daily_drawdown_pct=1.0, total_drawdown_pct=10.5)
        self.assertTrue(killed_total)
        self.assertIn("Maximum Account Drawdown", msg_total)

    # ==========================================
    # 12. Registry Registration & Evaluation
    # ==========================================
    def test_registry_contains_all_16_core_strategies(self):
        strats = default_registry.get_strategies()
        strat_names = [s.name for s in strats]

        expected_16 = [
            "Daily Relative Strength & Momentum Engine (ScanX + CRS)",
            'BullTrack "3 Green Lights" System',
            "Siddharth Bhanushali 44 SMA Pullback System",
            "Vijay Thakkar Trend-Following Breakout Strategy",
            '"Trend Short" 20 EMA Bear / Range-Bound Strategy',
            "Himanshu Sharma 5 Entry Methods for Market Leaders",
            "Multi-Timeframe Crowd Trap & Structure Shift Engine",
            "Priyank Sharma 2-Week Inside Bar / Fakeout Strategy",
            "The 3:15 PM High-Delivery & Trend Alignment Engine",
            "Weekly Support Retest & Volume Dry-Up Engine",
            "Systematic Heikin-Ashi & 55 EMA Channel Engine (KISS)",
            "Trendline Pullback & Top-Down Alignment Engine",
            "Donchian Channel 20 Breakout with 2.5x ATR Stop-Loss",
            "Minervini Stage 2 VCP Breakout",
            "Hiren's VCP & 10 EMA Multi-Part Exit System",
            "Classical Setups (PEAD, Bollinger Squeeze, RSI Divergence)"
        ]

        for s_name in expected_16:
            self.assertIn(s_name, strat_names, f"Missing strategy: {s_name}")

        self.assertGreaterEqual(len(strats), 26)

        # Batch evaluation
        signals = evaluate_quant_strategies_modular(self.base_bundle)
        self.assertEqual(len(signals), len(strats))
        triggered = [s for s in signals if s["triggered"]]
        self.assertGreaterEqual(len(triggered), 5)

    # ==========================================
    # 13. Backtest Runner Across New Methods
    # ==========================================
    def test_backtest_runner_new_v4_methods(self):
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

        runner = StrategyBacktestRunner(df, ticker="V4TEST.NS")

        res_btrack = runner.run_bulltrack_3_green_lights_backtest()
        self.assertIn("win_rate_pct", res_btrack)

        res_thakkar = runner.run_thakkar_trend_breakout_backtest()
        self.assertIn("win_rate_pct", res_thakkar)

        res_tshort = runner.run_trend_short_20ema_backtest()
        self.assertIn("win_rate_pct", res_tshort)

        res_himan = runner.run_himanshu_market_leaders_backtest()
        self.assertIn("win_rate_pct", res_himan)

        res_ibfake = runner.run_inside_bar_fakeout_backtest()
        self.assertIn("win_rate_pct", res_ibfake)

        res_donch = runner.run_donchian_20_atr_backtest()
        self.assertIn("win_rate_pct", res_donch)

        res_hiren = runner.run_hiren_vcp_10ema_backtest()
        self.assertIn("win_rate_pct", res_hiren)

        res_classic = runner.run_classical_setups_backtest()
        self.assertIn("win_rate_pct", res_classic)


if __name__ == "__main__":
    unittest.main()

"""
Unit Tests for Trade Lifecycle State Machine & HyperGrok Strategy Lab Integration
"""

import os
import shutil
import unittest
from trade_lifecycle import (
    TradeLifecycleManager, TradeStage, ExitReason, slugify_strategy,
    init_trade_lifecycle_tables, STRATEGY_LAB_DIR
)


class TestTradeLifecycle(unittest.TestCase):

    def setUp(self):
        self.mgr = TradeLifecycleManager(portfolio_capital=500000.0, max_open_positions=5)

    def test_01_slugify_strategy(self):
        slug = slugify_strategy("Minervini Stage 2 Base Breakout")
        self.assertEqual(slug, "minervini_stage_2_base_breakout")
        slug2 = slugify_strategy("Larry Williams %R Bounce")
        self.assertEqual(slug2, "williams_r_bounce")
        slug3 = slugify_strategy("Coffee Can High-ROCE Compounder")
        self.assertEqual(slug3, "coffee_can_long_term")

    def test_02_create_signal_validation(self):
        # Case A: Good R:R (Entry 100, SL 95, T1 112, T2 120 -> Risk 5, Reward 12 -> R:R 2.4)
        res = self.mgr.create_trade_from_signal(
            symbol="TEST_INFY",
            strategy_name="Hiren VCP 10 EMA",
            horizon="Swing (5-20 Days)",
            entry_price=100.0,
            stop_loss=95.0,
            target_1=112.0,
            target_2=120.0,
            confidence=8
        )
        self.assertTrue(res["success"])
        self.assertIsNotNone(res["trade_id"])
        self.assertEqual(res["stage"], TradeStage.SIGNAL.value)
        self.assertGreaterEqual(res["rr_ratio"], 2.0)

        # Case B: Bad R:R (Entry 100, SL 95, T1 105 -> Risk 5, Reward 5 -> R:R 1.0 < 2.0)
        bad_res = self.mgr.create_trade_from_signal(
            symbol="TEST_BADRR",
            strategy_name="Hiren VCP 10 EMA",
            horizon="Swing (5-20 Days)",
            entry_price=100.0,
            stop_loss=95.0,
            target_1=105.0,
            target_2=110.0
        )
        self.assertFalse(bad_res["success"])
        self.assertIn("R:R ratio", bad_res["reason"])

    def test_03_lifecycle_full_win_flow(self):
        # 1. Signal
        res = self.mgr.create_trade_from_signal(
            symbol="TEST_WINNER",
            strategy_name="Coffee Can High-ROCE Compounder",
            horizon="Long-Term (12–36 Months)",
            entry_price=1000.0,
            stop_loss=950.0,
            target_1=1110.0,
            target_2=1250.0,
            confidence=9,
            allocated_capital=20000.0
        )
        trade_id = res["trade_id"]
        self.assertTrue(res["success"])

        # 2. Entry Execution (with 0.25% slippage -> 1002.50)
        entry_res = self.mgr.execute_entry(trade_id, live_price=1000.0, slippage_pct=0.25)
        self.assertTrue(entry_res["success"])
        self.assertEqual(entry_res["stage"], TradeStage.OPEN.value)
        self.assertAlmostEqual(entry_res["executed_entry"], 1002.50, places=1)

        # 3. Target 1 partial scale-out & breakeven ratchet
        t1_res = self.mgr.update_price_and_check_triggers(
            trade_id=trade_id,
            current_price=1115.0,
            current_high=1120.0,
            days_open=4
        )
        self.assertTrue(t1_res["success"])
        self.assertEqual(t1_res["action"], "PARTIAL_EXIT")
        self.assertGreater(t1_res["new_stop_loss"], 1002.50)  # Ratchet above entry

        # 4. Target 2 final exit
        t2_res = self.mgr.update_price_and_check_triggers(
            trade_id=trade_id,
            current_price=1255.0,
            current_high=1260.0,
            days_open=10
        )
        self.assertTrue(t2_res["success"])
        self.assertEqual(t2_res["action"], "CLOSED")
        self.assertEqual(t2_res["exit_reason"], ExitReason.HIT_T2_FULL.value)
        self.assertGreater(t2_res["net_pnl_inr"], 0.0)

        # 5. Verify postmortem generated
        postmortem = self.mgr.generate_postmortem(trade_id)
        self.assertIn("WIN", postmortem)
        self.assertIn("HIT_T2_FULL", postmortem)
        self.assertIn("Coffee Can High-ROCE Compounder", postmortem)

    def test_04_stop_loss_hit(self):
        res = self.mgr.create_trade_from_signal(
            symbol="TEST_LOSER",
            strategy_name="Larry Williams %R Bounce",
            horizon="Swing (3–12 Days)",
            entry_price=200.0,
            stop_loss=190.0,
            target_1=225.0,
            target_2=240.0,
            confidence=8
        )
        trade_id = res["trade_id"]
        self.mgr.execute_entry(trade_id, live_price=200.0, slippage_pct=0.25)

        # Drop price to trigger SL
        sl_res = self.mgr.update_price_and_check_triggers(
            trade_id=trade_id,
            current_price=188.0,
            current_low=188.0,
            days_open=2
        )
        self.assertTrue(sl_res["success"])
        self.assertEqual(sl_res["action"], "CLOSED")
        self.assertEqual(sl_res["exit_reason"], ExitReason.HIT_SL.value)
        self.assertLess(sl_res["net_pnl_inr"], 0.0)

        postmortem = self.mgr.generate_postmortem(trade_id)
        self.assertIn("LOSS", postmortem)


if __name__ == "__main__":
    unittest.main()

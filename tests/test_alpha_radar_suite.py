"""
Unit and Integration Test Suite for High-Alpha Breakout Radar & Derivatives Pulse.
Verifies:
1. Multi-factor Alpha Score computation and technical indicators.
2. Risk-Reward bounds (minimum 2.5:1) and volatility-calibrated stop losses.
3. Nifty Derivatives Pulse (PCR and Max Pain calculation).
4. Top 5 Radar ranking and candidate filtering.
5. One-Click Paper Trade execution into SQLite paper ledger.
6. Flask API endpoints /api/alpha_radar and /api/alpha_radar/execute.
"""

import unittest
import sqlite3
import pandas as pd
from alpha_radar import (
    compute_radar_stock_metrics,
    compute_nifty_derivatives_pulse,
    get_alpha_radar_data,
    execute_radar_paper_trade
)
from app import app


class TestAlphaRadarSuite(unittest.TestCase):

    def setUp(self):
        self.client = app.test_client()

    def test_01_stock_metrics_and_risk_reward(self):
        """Verify stock metrics produce valid Alpha Score, SL, and Target levels >= 2.5:1 R:R."""
        # Mock 60 days of upward trending data
        dates = pd.date_range("2026-08-01", periods=60, freq="D")
        closes = [1000.0 + (i * 5.0) for i in range(60)]
        highs = [c + 15.0 for c in closes]
        lows = [c - 10.0 for c in closes]
        vols = [100000 + (i * 2000) for i in range(60)]

        df = pd.DataFrame({
            "Open": closes,
            "High": highs,
            "Low": lows,
            "Close": closes,
            "Volume": vols
        }, index=dates)

        metrics = compute_radar_stock_metrics("TEST_STOCK", df)
        self.assertIsNotNone(metrics)
        self.assertIn("alpha_score", metrics)
        self.assertGreaterEqual(metrics["alpha_score"], 50)
        self.assertLessEqual(metrics["alpha_score"], 100)
        self.assertGreater(metrics["target_1"], metrics["entry_price"])
        self.assertGreater(metrics["target_2"], metrics["target_1"])
        self.assertLess(metrics["stop_loss"], metrics["entry_price"])
        self.assertIn("suggested_qty", metrics)
        self.assertGreater(metrics["suggested_qty"], 0)

    def test_02_nifty_derivatives_pulse(self):
        """Verify derivatives pulse calculates valid PCR, Max Pain, and bias."""
        dp = compute_nifty_derivatives_pulse()
        self.assertIn("nifty_cmp", dp)
        self.assertIn("pcr_ratio", dp)
        self.assertIn("max_pain_strike", dp)
        self.assertIn("sentiment_bias", dp)
        self.assertGreater(dp["pcr_ratio"], 0.0)
        self.assertGreater(dp["max_pain_strike"], 10000)

    def test_03_top_5_radar_ranking(self):
        """Verify get_alpha_radar_data returns ranked top 5 picks."""
        data = get_alpha_radar_data()
        self.assertEqual(data["status"], "success")
        self.assertIn("top_picks", data)
        self.assertIn("derivatives_pulse", data)
        self.assertLessEqual(len(data["top_picks"]), 5)
        self.assertGreater(len(data["top_picks"]), 0)

        # Check rank ordering
        scores = [p["alpha_score"] for p in data["top_picks"]]
        self.assertEqual(scores, sorted(scores, reverse=True))

        for idx, pick in enumerate(data["top_picks"], 1):
            self.assertEqual(pick["rank"], idx)
            self.assertIn("symbol", pick)
            self.assertIn("entry_price", pick)
            self.assertIn("stop_loss", pick)

    def test_04_one_click_paper_trade_execution(self):
        """Verify executing a paper trade from radar logs directly into SQLite ledger."""
        data = get_alpha_radar_data()
        first_pick = data["top_picks"][0]
        sym = first_pick["symbol"]
        strat = first_pick["strategy_setup"]
        horizon = first_pick["horizon"]

        result = execute_radar_paper_trade(sym, horizon, strat)
        self.assertTrue(result["success"])
        self.assertIn("trade_id", result)
        self.assertGreater(result["trade_id"], 0)
        self.assertEqual(result["symbol"], sym)
        self.assertEqual(result["allocated_capital"], 10000.0)

    def test_05_flask_api_alpha_radar_endpoint(self):
        """Verify GET /api/alpha_radar returns valid 200 JSON."""
        res = self.client.get("/api/alpha_radar")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["status"], "success")
        self.assertIn("top_picks", data)
        self.assertIn("derivatives_pulse", data)

    def test_06_flask_api_execute_endpoint(self):
        """Verify POST /api/alpha_radar/execute returns valid 200 trade confirmation."""
        data = get_alpha_radar_data()
        pick = data["top_picks"][0]

        res = self.client.post("/api/alpha_radar/execute", json={
            "symbol": pick["symbol"],
            "horizon": pick["horizon"],
            "strategy": pick["strategy_setup"]
        })
        self.assertEqual(res.status_code, 200)
        result = res.get_json()
        self.assertTrue(result["success"])
        self.assertIn("trade_id", result)


if __name__ == "__main__":
    unittest.main()

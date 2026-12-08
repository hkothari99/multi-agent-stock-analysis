"""
Automated Institutional Test Suite for FII/DII Tracker & Market Breadth Engine.
Verifies:
1. FII/DII flow calculations, caching, and sentiment classification.
2. NSE Market Breadth composite scoring (0-100), SMA participations, and regime detection.
3. Risk Engine Veto gates (Hostile Breadth & Institutional Distribution).
4. Flask API route /api/market_pulse integration.
"""

import unittest
from datetime import datetime, timezone
from fii_dii_tracker import (
    get_fii_dii_summary,
    analyze_institutional_sentiment,
    get_fallback_fii_dii
)
from market_breadth import (
    get_market_breadth_score,
    compute_breadth_from_metrics,
    get_fallback_breadth,
    calculate_stock_breadth_indicators
)
import risk_engine
from app import app


class TestFIIDIIAndMarketBreadth(unittest.TestCase):

    def setUp(self):
        self.app_client = app.test_client()

    # --- 1. FII / DII TRACKER TESTS ---

    def test_01_fii_dii_summary_structure(self):
        """Verifies FII/DII report contains all required financial metrics."""
        summary = get_fii_dii_summary()
        self.assertIn("fii_net_cr", summary)
        self.assertIn("dii_net_cr", summary)
        self.assertIn("total_net_cr", summary)
        self.assertIn("sentiment", summary)
        self.assertIn("score", summary)
        self.assertIn("verdict", summary)
        self.assertIsInstance(summary["fii_net_cr"], (int, float))
        self.assertIsInstance(summary["dii_net_cr"], (int, float))
        self.assertTrue(0 <= summary["score"] <= 100)

    def test_02_fii_dii_sentiment_classification(self):
        """Tests that institutional sentiment matrix correctly grades different liquidity scenarios."""
        # Scenario A: Strong Accumulation
        res_a = analyze_institutional_sentiment(1200.0, 1500.0)
        self.assertEqual(res_a["sentiment"], "STRONG ACCUMULATION")
        self.assertEqual(res_a["tone"], "BULLISH")
        self.assertTrue(res_a["score"] >= 80)

        # Scenario B: DII Absorption of FII selling
        res_b = analyze_institutional_sentiment(-2000.0, 3500.0)
        self.assertEqual(res_b["sentiment"], "DII ABSORPTION")
        self.assertEqual(res_b["tone"], "CAUTIOUSLY BULLISH")

        # Scenario C: Aggressive institutional dumping
        res_c = analyze_institutional_sentiment(-1800.0, -1200.0)
        self.assertEqual(res_c["sentiment"], "AGGRESSIVE DISTRIBUTION")
        self.assertEqual(res_c["tone"], "BEARISH")
        self.assertTrue(res_c["score"] <= 30)

    # --- 2. MARKET BREADTH ENGINE TESTS ---

    def test_03_market_breadth_structure(self):
        """Verifies Market Breadth engine outputs valid 0-100 composite score and SMA participations."""
        breadth = get_market_breadth_score()
        self.assertIn("composite_score", breadth)
        self.assertIn("regime", breadth)
        self.assertIn("is_hostile", breadth)
        self.assertIn("pct_above_20_dma", breadth)
        self.assertIn("pct_above_50_dma", breadth)
        self.assertIn("pct_above_200_dma", breadth)
        self.assertIn("ad_ratio", breadth)
        self.assertTrue(0.0 <= breadth["composite_score"] <= 100.0)
        self.assertIsInstance(breadth["is_hostile"], bool)

    def test_04_market_breadth_regime_thresholds(self):
        """Verifies synthetic market breadth data correctly maps into institutional regimes."""
        # Bullish regime test data (20 stocks above all SMAs, advancing)
        bullish_sample = [
            {"is_advancing": True, "above_20": True, "above_50": True, "above_200": True}
            for _ in range(20)
        ]
        res_bull = compute_breadth_from_metrics(bullish_sample)
        self.assertGreaterEqual(res_bull["composite_score"], 70.0)
        self.assertEqual(res_bull["regime"], "BULLISH EXPANSION")
        self.assertFalse(res_bull["is_hostile"])

        # Hostile breakdown test data (majority broken below 20/50/200 and declining)
        hostile_sample = [
            {"is_advancing": False, "above_20": False, "above_50": False, "above_200": False}
            for _ in range(18)
        ] + [
            {"is_advancing": True, "above_20": True, "above_50": False, "above_200": False}
            for _ in range(2)
        ]
        res_hostile = compute_breadth_from_metrics(hostile_sample)
        self.assertLess(res_hostile["composite_score"], 35.0)
        self.assertEqual(res_hostile["regime"], "HOSTILE / CAPITAL PRESERVATION")
        self.assertTrue(res_hostile["is_hostile"])

    # --- 3. RISK ENGINE INTEGRATION & VETO GATES ---

    def test_05_risk_engine_macro_integration(self):
        """Verifies get_global_macro_and_market_regime incorporates FII/DII and breadth data."""
        macro = risk_engine.get_global_macro_and_market_regime()
        self.assertIn("fii_dii", macro)
        self.assertIn("market_breadth", macro)
        self.assertIn("india_vix", macro)
        self.assertIn("crude_oil_usd", macro)

    def test_06_hostile_breadth_veto_enforcement(self):
        """Ensures the Risk Officer vetoes any proposed BUY signal when market breadth is hostile."""
        from datetime import datetime, timezone, timedelta
        now_ts = datetime.now(timezone(timedelta(hours=5, minutes=30))).isoformat()
        fake_evidence = {
            "symbol": "TATAMOTORS",
            "data_timestamp": now_ts,
            "price": {"live": 950.0, "day_change_pct": 2.0},
            "technicals": {"rvol": 1.8},
            "range_52w": {"position_pct": 80.0},
            "profile": {"sector": "Automobile"}
        }
        fake_eval = {
            "scores": {"bull": {"score": 85}, "bear": {"score": 15}},
            "verdict": {"verdict": "BUY", "confidence": 9}
        }
        hostile_macro = {
            "regime": "CASH MODE",
            "market_breadth": {
                "composite_score": 24.5,
                "is_hostile": True,
                "description": "Broad institutional distribution."
            },
            "fii_dii": {"sentiment": "BALANCED"}
        }

        risk_res = risk_engine.risk_officer_evaluation(
            fake_evidence, fake_eval, macro_data=hostile_macro
        )

        self.assertTrue(risk_res["veto_applied"])
        self.assertIn(risk_res["final_verdict"], ["WATCH", "AVOID"])
        self.assertTrue("Breadth" in risk_res["veto_reason"] or "CASH MODE" in risk_res["veto_reason"])

    # --- 4. FLASK API ENDPOINT ---

    def test_07_api_market_pulse_endpoint(self):
        """Tests that /api/market_pulse delivers HTTP 200 with FII/DII and breadth payload."""
        response = self.app_client.get("/api/market_pulse")
        self.assertEqual(response.status_code, 200)
        json_data = response.get_json()
        self.assertEqual(json_data["status"], "success")
        self.assertIn("fii_dii", json_data)
        self.assertIn("market_breadth", json_data)
        self.assertIn("timestamp", json_data)

    # --- 5. SOCIAL SENTIMENT & INSIDER INTELLIGENCE TESTS ---

    def test_08_sentiment_engine_and_smart_money_divergence(self):
        """Verifies social mood, legal insider tracking, and contrarian divergence matrix."""
        from sentiment_engine import (
            evaluate_smart_money_divergence,
            get_social_and_insider_intelligence
        )
        # Test A: Retail Panic + Smart Money Buying -> Strong Contrarian Buy
        fake_reddit = {"score": 25.0, "mood": "PANIC"}
        fake_twitter = {"score": 30.0, "mood": "FUD"}
        fake_insider = {"conviction_score": 85.0, "status": "PROMOTER ACCUMULATION"}
        res = evaluate_smart_money_divergence(fake_reddit, fake_twitter, fake_insider, fii_dii_score=75.0)
        self.assertEqual(res["bias"], "BULLISH_CONTRARIAN")
        self.assertIn("CONTRARIAN BUY", res["signal"])

        # Test B: Full Report execution + 15m cache hit
        report = get_social_and_insider_intelligence("INFY", force_refresh=True)
        self.assertIn("reddit", report)
        report_cached = get_social_and_insider_intelligence("INFY")
        self.assertEqual(report["timestamp"], report_cached["timestamp"])
        self.assertIn("twitter", report)
        self.assertIn("insider_filings", report)
        self.assertIn("smart_money_divergence", report)
        self.assertTrue(0 <= report["reddit"]["score"] <= 100)
        self.assertTrue(0 <= report["twitter"]["score"] <= 100)

    def test_09_api_social_sentiment_endpoint(self):
        """Tests that /api/social_sentiment delivers HTTP 200 with complete social & insider analysis."""
        response = self.app_client.get("/api/social_sentiment?symbol=RELIANCE")
        self.assertEqual(response.status_code, 200)
        json_data = response.get_json()
        self.assertEqual(json_data["status"], "success")
        self.assertIn("report", json_data)
        self.assertEqual(json_data["report"]["symbol"], "RELIANCE")


if __name__ == "__main__":
    unittest.main()

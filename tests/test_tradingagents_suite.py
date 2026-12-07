"""
Automated Test Suite for TauricResearch TradingAgents Architecture (test_tradingagents_suite.py)
Verifies:
  1. Symbol normalization for NSE/BSE equities.
  2. Analyst team multi-dimensional reporting.
  3. Multi-round structured adversarial debate (Pitch, Critique, Rebuttals).
  4. Trader agent level calculations & risk/reward enforcement.
  5. Tri-profile risk management governance (Conservative, Neutral, Aggressive).
  6. Fund Manager binding consensus & Finance Act 2024 tax deductions.
  7. End-to-end state graph propagation.
  8. Flask API endpoints (/api/tradingagents/propagate).
"""

import unittest
import os
import sys

# Ensure project root is in sys.path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tradingagents_graph import TradingAgentsGraph, DEFAULT_CONFIG
from app import app, DASHBOARD_ACCESS_KEY


class TestTradingAgentsArchitecture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph = TradingAgentsGraph(config={"debate_rounds": 2})
        cls.test_client = app.test_client()

    def test_01_ticker_normalization(self):
        """Verifies ticker normalization strips noise and builds proper NSE suffixes."""
        clean, nse = self.graph.normalize_ticker("TATASTEEL")
        self.assertEqual(clean, "TATASTEEL")
        self.assertEqual(nse, "TATASTEEL.NS")

        clean2, nse2 = self.graph.normalize_ticker("RELIANCE.NS")
        self.assertEqual(clean2, "RELIANCE")
        self.assertEqual(nse2, "RELIANCE.NS")

        clean3, nse3 = self.graph.normalize_ticker("infy.bo")
        self.assertEqual(clean3, "INFY")
        self.assertEqual(nse3, "INFY.NS")

    def test_02_analyst_team_intelligence(self):
        """Verifies all 4 analyst specialists produce structured evaluations."""
        state = {
            "symbol_clean": "TATASTEEL",
            "evidence": {
                "fundamentals": {"pe_ratio": 15.2},
                "analyst": {"consensus": "BUY", "upside_pct": 22.0, "buy_percentage": 75.0},
                "price": {"live": 150.0},
                "technicals": {"sma_50": 140.0, "sma_200": 130.0, "rvol": 2.1},
                "range_52w": {"position_pct": 82.0},
                "news": {"positive": 3, "negative": 0}
            },
            "sector_tailwind": {"quadrant": "LEADING", "sector_name": "NIFTY METAL", "mansfield_rs_pct": 3.4}
        }
        res = self.graph.node_analyst_team(state)
        reports = res.get("analyst_reports", {})

        self.assertIn("fundamental", reports)
        self.assertIn("technical", reports)
        self.assertIn("sentiment", reports)
        self.assertIn("news", reports)

        self.assertGreaterEqual(reports["fundamental"]["score"], 50)
        self.assertEqual(reports["technical"]["trend"], "UPTREND")
        self.assertEqual(reports["news"]["sector_quadrant"], "LEADING")

    def test_03_multi_round_adversarial_debate(self):
        """Verifies multi-round debate produces iterative pitches, critiques, and rebuttals."""
        state = {
            "symbol_clean": "TATASTEEL",
            "analyst_reports": {
                "fundamental": {"score": 75, "upside_target_pct": 20.0, "buy_percentage": 80.0},
                "technical": {"score": 70, "live_price": 150.0, "trend": "UPTREND", "rvol": 2.0, "position_52w_pct": 80.0, "sma_50": 140.0, "sma_200": 130.0},
                "sentiment": {"score": 65},
                "news": {"score": 70, "sector_name": "NIFTY METAL", "sector_quadrant": "LEADING", "sector_mrs_pct": 2.5}
            },
            "bayesian_edge": {"insight_summary": "High win rate in leading sectors"}
        }
        res = self.graph.node_research_debate(state)
        debate = res.get("research_debate", {})

        self.assertEqual(debate["total_rounds"], 2)
        self.assertEqual(len(debate["rounds"]), 2)
        self.assertIn("Bull Thesis", debate["rounds"][0]["bull"])
        self.assertIn("Bear Critique", debate["rounds"][0]["bear"])
        self.assertIn("Bull Rebuttal", debate["rounds"][1]["bull"])
        self.assertIn("Bear Counter", debate["rounds"][1]["bear"])
        self.assertIn(debate["debate_winner"], ["Bull", "Bear"])

    def test_04_trader_agent_proposal(self):
        """Verifies trader agent defines disciplined trade levels with positive risk/reward."""
        state = {
            "symbol_clean": "TATASTEEL",
            "evidence": {
                "price": {"live": 150.0, "open": 148.0, "high": 152.0, "low": 147.0, "close_prev": 148.0},
                "technicals": {"sma_50": 140.0, "sma_200": 130.0, "adx": 32.0, "rsi": 64.0, "rvol": 2.2},
                "range_52w": {"low": 110.0, "high": 160.0, "position_pct": 80.0},
                "analyst": {"upside_pct": 20.0}
            },
            "research_debate": {"bull_score": 75, "bear_score": 35}
        }
        res = self.graph.node_trader_agent(state)
        proposal = res.get("trader_proposal", {})

        self.assertEqual(proposal["action"], "BUY")
        self.assertGreater(proposal["entry_price"], 0)
        self.assertLess(proposal["stop_loss"], proposal["entry_price"])
        self.assertGreater(proposal["target_1"], proposal["entry_price"])
        self.assertGreaterEqual(proposal["risk_reward"], 1.5)

    def test_05_tri_profile_risk_governance(self):
        """Verifies Conservative, Neutral, and Aggressive risk profiles evaluate hurdles."""
        state = {
            "trader_proposal": {
                "action": "BUY",
                "entry_price": 100.0,
                "stop_loss": 97.0,  # 3.0% risk (under 4.5% hurdle)
                "target_1": 110.0,
                "risk_reward": 3.33  # > 2.2 hurdle
            }
        }
        res = self.graph.node_risk_management_team(state)
        risk = res.get("risk_assessments", {})

        self.assertTrue(risk["conservative"]["approved"])
        self.assertTrue(risk["neutral"]["approved"])
        self.assertTrue(risk["aggressive"]["approved"])
        self.assertEqual(risk["total_approvals"], 3)

    def test_06_fund_manager_consensus_and_taxes(self):
        """Verifies Fund Manager synthesizes risk votes and deducts statutory taxes."""
        state = {
            "research_debate": {"bull_score": 75, "bear_score": 35},
            "trader_proposal": {
                "action": "BUY",
                "entry_price": 100.0,
                "stop_loss": 97.0,
                "target_1": 110.0,
                "target_2": 115.0,
                "risk_reward": 3.33
            },
            "risk_assessments": {"total_approvals": 3},
            "bayesian_edge": {"sizing_multiplier": 1.25, "insight_summary": "Empirical edge"}
        }
        res = self.graph.node_fund_manager(state)
        fm = res.get("fund_manager_verdict", {})

        self.assertEqual(fm["decision"], "BUY")
        self.assertGreaterEqual(fm["confidence"], 8)
        self.assertEqual(fm["bayesian_sizing_multiplier"], 1.25)
        self.assertGreater(fm["allocated_capital_inr"], 0)
        self.assertGreater(fm["statutory_deductions_inr"], 0)
        self.assertGreater(fm["estimated_target1_net_pnl_inr"], 0)

    def test_07_end_to_end_state_propagation(self):
        """Verifies complete TradingAgentsGraph.propagate execution."""
        state = self.graph.propagate("TATASTEEL", rounds=2)

        self.assertEqual(state["symbol_clean"], "TATASTEEL")
        self.assertIn("analyst_reports", state)
        self.assertIn("research_debate", state)
        self.assertIn("trader_proposal", state)
        self.assertIn("risk_assessments", state)
        self.assertIn("fund_manager_verdict", state)
        self.assertGreaterEqual(len(state["audit_trail"]), 5)

    def test_08_api_endpoint(self):
        """Verifies /api/tradingagents/propagate returns valid JSON state."""
        resp = self.test_client.get(
            f"/api/tradingagents/propagate?symbol=CDSL&rounds=2&key={DASHBOARD_ACCESS_KEY}",
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()

        self.assertEqual(data["symbol_clean"], "CDSL")
        self.assertIn("fund_manager_verdict", data)
        self.assertIn(data["fund_manager_verdict"]["decision"], ["BUY", "WATCH", "AVOID"])


if __name__ == "__main__":
    unittest.main()

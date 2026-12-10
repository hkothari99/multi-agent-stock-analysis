"""
Unit & Integration Tests for Sector Momentum Agent (`sector_momentum_agent.py`)
and `hi-imcodeman/stock-nse-india` Python NSE endpoint/session adapters.
"""

import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import nse_market_feed
from nse_market_feed import (
    _NseSessionManager,
    fetch_nse_all_sectoral_indices,
    fetch_nse_sector_gainers,
)
from sector_momentum_agent import SectorMomentumAgent, canonicalize_sector_name
from scoring import evaluate_deterministic
from tradingagents_graph import TradingAgentsGraph
from app import app, format_buy_signal_message, global_state, reset_state_for_run, run_agent_pipeline


class TestSectorMomentumAgent(unittest.TestCase):

    def setUp(self):
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._orig_caches = (
            nse_market_feed.ALL_INDICES_CACHE,
            nse_market_feed.SECTOR_GAINERS_CACHE,
        )
        nse_market_feed.ALL_INDICES_CACHE = os.path.join(self._tmp_dir.name, "all_indices.json")
        nse_market_feed.SECTOR_GAINERS_CACHE = os.path.join(self._tmp_dir.name, "sector_gainers.json")

        self.mock_all_indices_payload = {
            "data": [
                {
                    "key": "SECTORAL INDICES",
                    "index": "NIFTY PSU BANK",
                    "last": 9850.0,
                    "percentChange": 1.65,
                    "oneWeekAgoVal": 9450.0,
                    "perChange30d": 8.4,
                    "advances": 10,
                    "declines": 2,
                    "unchanged": 0,
                },
                {
                    "key": "INDICES ELIGIBLE IN DERIVATIVES",
                    "index": "NIFTY BANK",
                    "last": 58200.0,
                    "percentChange": 0.45,
                    "oneWeekAgoVal": 57600.0,
                    "perChange30d": 3.1,
                    "advances": 8,
                    "declines": 4,
                    "unchanged": 0,
                },
                {
                    "key": "THEMATIC INDICES",
                    "index": "NIFTY INFRASTRUCTURE",
                    "last": 8900.0,
                    "percentChange": -1.35,
                    "oneWeekAgoVal": 9100.0,
                    "perChange30d": -2.4,
                    "advances": 5,
                    "declines": 25,
                    "unchanged": 0,
                },
                {
                    "key": "BROAD MARKET INDICES",
                    "index": "NIFTY 50",
                    "last": 25800.0,
                    "percentChange": 0.1,
                    "advances": 25,
                    "declines": 25,
                    "unchanged": 0,
                },
            ]
        }

        self.mock_rotation_payload = {
            "sectors": [
                {"name": "NIFTY PSU BANK", "mansfield_rs": 2.4, "dmrs_velocity": 0.9, "change_5d_pct": 4.2, "quadrant": "LEADING"},
                {"name": "NIFTY BANK", "mansfield_rs": 0.8, "dmrs_velocity": 0.2, "change_5d_pct": 1.0, "quadrant": "IMPROVING"},
                {"name": "NIFTY INFRA", "mansfield_rs": -2.5, "dmrs_velocity": -0.7, "change_5d_pct": -2.2, "quadrant": "LAGGING"},
            ]
        }

    def tearDown(self):
        (
            nse_market_feed.ALL_INDICES_CACHE,
            nse_market_feed.SECTOR_GAINERS_CACHE,
        ) = self._orig_caches
        self._tmp_dir.cleanup()

    @patch("nse_market_feed.requests.Session")
    def test_01_nse_session_recovers_from_403_and_parses_all_indices(self, mock_sess_cls):
        mgr = _NseSessionManager(cookie_ttl_sec=60, max_uses=10)
        warm_resp = MagicMock(status_code=200)
        forbidden_resp = MagicMock(status_code=403)
        ok_resp = MagicMock(status_code=200)
        ok_resp.json.return_value = self.mock_all_indices_payload

        sess_inst = MagicMock()
        # First API call 403 -> invalidates session -> second warmup + 200 succeed
        sess_inst.get.side_effect = [warm_resp, forbidden_resp, warm_resp, ok_resp]
        mock_sess_cls.return_value = sess_inst

        with patch("nse_market_feed._NSE_SESSION", mgr):
            sectors = fetch_nse_all_sectoral_indices(force_refresh=True)

        names = [s["index"] for s in sectors]
        self.assertIn("NIFTY PSU BANK", names)
        self.assertIn("NIFTY BANK", names)
        self.assertIn("NIFTY INFRASTRUCTURE", names)
        self.assertNotIn("NIFTY 50", names)
        psu = next(s for s in sectors if s["index"] == "NIFTY PSU BANK")
        self.assertAlmostEqual(psu["percent_change"], 1.65, places=2)
        self.assertEqual(psu["advances"], 10)
        self.assertGreater(psu["breadth_pct"], 80.0)

    @patch("nse_market_feed._NSE_SESSION.get_json")
    def test_02_sector_gainers_equity_stockindex_fallback(self, mock_get_json):
        # Legacy equity-stockIndices returns None (404), active equity-stockIndex returns constituent gainers
        mock_get_json.side_effect = [
            None,
            {
                "data": [
                    {"symbol": "NIFTY PSU BANK", "pChange": 1.65, "lastPrice": 9850.0, "totalTradedValue": 0},
                    {"symbol": "PNB", "pChange": 3.4, "lastPrice": 152.0, "totalTradedValue": 5200000000, "totalTradedVolume": 34000000},
                    {"symbol": "BANKBARODA", "pChange": 2.1, "lastPrice": 295.0, "totalTradedValue": 4100000000, "totalTradedVolume": 14000000},
                    {"symbol": "UCOBANK", "pChange": -0.8, "lastPrice": 44.0, "totalTradedValue": 500000000, "totalTradedVolume": 11000000},
                ]
            },
        ]
        gainers = fetch_nse_sector_gainers("NIFTY PSU BANK", limit=5, force_refresh=True)
        self.assertEqual([g["symbol"] for g in gainers], ["PNB", "BANKBARODA"])
        self.assertEqual(gainers[0]["nse_ticker"], "PNB.NS")

    @patch("sector_momentum_agent.fetch_nse_sector_gainers", return_value=[{"nse_ticker": "PNB.NS", "pchange": 3.4}])
    def test_03_sector_momentum_agent_identifies_rising_and_passes_signal(self, _mock_gainers):
        self.assertEqual(canonicalize_sector_name("NIFTY INFRASTRUCTURE"), "NIFTY INFRA")
        agent = SectorMomentumAgent()
        live_rows = [
            {"index": "NIFTY PSU BANK", "last": 9850.0, "percent_change": 1.65, "week_change_pct": 4.2, "month_change_pct": 8.4, "advances": 10, "declines": 2, "unchanged": 0, "breadth_pct": 83.3},
            {"index": "NIFTY INFRASTRUCTURE", "last": 8900.0, "percent_change": -1.35, "week_change_pct": -2.2, "month_change_pct": -2.4, "advances": 5, "declines": 25, "unchanged": 0, "breadth_pct": 16.7},
        ]
        brief = agent.run(
            live_sectoral_indices=live_rows,
            sector_rotation_data=self.mock_rotation_payload,
            include_tickers=True,
        )
        self.assertEqual(brief["rising_count"], 2)  # PSU BANK + BANK (improving fallback)
        self.assertTrue(brief["top_rising_sector"].startswith("NIFTY PSU BANK"))
        self.assertIn("PNB.NS", brief["rising_sector_tickers"])

        pnb_sig = agent.get_stock_sector_signal("PNB.NS", sector_brief=brief)
        self.assertTrue(pnb_sig["sector_going_up"])
        self.assertEqual(pnb_sig["status"], "GOING_UP")
        self.assertIn("CONFIRMS UPTREND", pnb_sig["agent_message"])

        lt_sig = agent.get_stock_sector_signal("LT.NS", sector_brief=brief)
        self.assertFalse(lt_sig["sector_going_up"])
        self.assertEqual(lt_sig["status"], "GOING_DOWN")
        self.assertIn("WARNING", lt_sig["agent_message"])

    def test_04_handoff_to_scoring_and_tradingagents_graph(self):
        agent = SectorMomentumAgent()
        brief = agent.run(
            live_sectoral_indices=[
                {"index": "NIFTY PSU BANK", "last": 9850.0, "percent_change": 1.8, "week_change_pct": 4.0, "advances": 10, "declines": 2, "breadth_pct": 83.3},
            ],
            sector_rotation_data=self.mock_rotation_payload,
            include_tickers=False,
        )
        sec_sig = agent.get_stock_sector_signal("PNB.NS", sector_brief=brief)

        evidence = {
            "symbol": "PNB.NS",
            "price": {"live": 152.0, "day_change_pct": 2.4, "open": 149.0, "high": 153.0, "low": 148.5, "close_prev": 148.4},
            "range_52w": {"high": 160.0, "low": 95.0, "position_pct": 87.7, "pct_from_high": -5.0},
            "technicals": {"rvol": 2.2, "price_vs_sma_pct": 5.5, "window_return_pct": 7.0, "day_range_position_pct": 85.0, "trend": "up", "sma_50": 140.0, "sma_200": 125.0},
            "analyst": {"upside_pct": 22.0, "buy_pct": 85.0, "sell_pct": 5.0, "consensus": "Buy"},
            "news": {"total": 2, "positive": 2, "negative": 0},
            "fundamentals": {"roe": 16.0, "revenue_growth": 14.0, "debt_to_equity": 0.4},
            "sector_agent_signal": sec_sig,
        }

        with patch("sector_rotation.get_sector_tailwind_score", return_value={"sector": "NIFTY PSU BANK", "quadrant": "LEADING", "confidence_adjustment": 15, "mansfield_rs": 2.4, "dmrs_velocity": 0.9, "reasoning": "Mock LEADING"}):
            res = evaluate_deterministic(evidence)

        self.assertTrue(res["verdict"]["sector_going_up"])
        self.assertEqual(res["verdict"]["sector_status"], "GOING_UP")
        self.assertIsNotNone(res["scores"]["sector_radar"])
        self.assertTrue(any("Sector Radar" in r for r in res["scores"]["bull"]["reasons"]))

        # Verify TradingAgentsGraph runs Node 0 SectorMomentumAgent and hands off cleanly
        g = TradingAgentsGraph(config={"debate_rounds": 1})
        st = {
            "symbol": "PNB.NS",
            "symbol_clean": "PNB",
            "company_name": "Punjab National Bank",
            "evidence": evidence,
            "sector_brief": brief,
            "sector_tailwind": {"quadrant": "LEADING", "sector_name": "NIFTY PSU BANK", "mansfield_rs_pct": 2.4},
            "bayesian_edge": {"insight_summary": "Strong edge", "sizing_multiplier": 1.0},
            "audit_trail": [],
        }
        st = g.node_sector_momentum_agent(st)
        st = g.node_analyst_team(st)
        st = g.node_research_debate(st)
        st = g.node_trader_agent(st)
        st = g.node_risk_management_team(st)
        st = g.node_fund_manager(st)

        self.assertTrue(st["sector_signal"]["sector_going_up"])
        self.assertTrue(st["analyst_reports"]["news"]["sector_going_up"])
        self.assertIn("Sector Radar CONFIRMS UPTREND", st["research_debate"]["rounds"][0]["bull"])
        self.assertTrue(st["trader_proposal"]["sector_going_up"])
        self.assertIn("Sector Radar: NIFTY PSU BANK=GOING_UP", st["fund_manager_verdict"]["rationale"])

        # Verify Telegram formatter includes Sector Radar line
        msg = format_buy_signal_message({
            "symbol": "PNB.NS",
            "name": "PNB",
            "cap_segment": "large",
            "confidence": 9,
            "price": 152.0,
            "day_change_pct": 2.4,
            "horizons": res["horizons"],
            "quant_strategies": res["quant_strategies"],
            "sector_agent_signal": sec_sig,
        })
        self.assertIn("Sector Radar (NIFTY PSU BANK)", msg)

    @patch("sector_momentum_agent.SectorMomentumAgent.run")
    def test_05_demo_pipeline_and_api_endpoint(self, mock_agent_run):
        mock_brief = {
            "agent": "Sector Radar",
            "rising_count": 2,
            "top_rising_sector": "NIFTY PSU BANK (+1.65%)",
            "rising_sectors": [
                {"sector": "NIFTY PSU BANK", "nse_index": "NIFTY PSU BANK", "percent_change": 1.65, "week_change_pct": 4.2, "advances": 10, "declines": 2, "breadth_pct": 83.3, "mansfield_rs": 2.4, "quadrant": "LEADING", "sector_going_up": True, "status": "GOING_UP"},
            ],
            "by_sector": {
                "NIFTY PSU BANK": {"sector": "NIFTY PSU BANK", "nse_index": "NIFTY PSU BANK", "percent_change": 1.65, "week_change_pct": 4.2, "advances": 10, "declines": 2, "breadth_pct": 83.3, "mansfield_rs": 2.4, "quadrant": "LEADING", "sector_going_up": True, "status": "GOING_UP"},
            },
            "rising_sector_tickers": ["PNB.NS"],
            "summary": "Rising sectors (1): NIFTY PSU BANK +1.65%",
        }
        mock_agent_run.return_value = mock_brief

        reset_state_for_run("demo")
        run_agent_pipeline("demo")

        self.assertEqual(global_state["agents"]["sector_agent"]["status"], "done")
        self.assertEqual(global_state["agents"]["sector_agent"]["stat1_val"], "2")
        self.assertIn("NIFTY PSU BANK", global_state["agents"]["sector_agent"]["stat2_val"])

        with app.test_client() as client:
            resp = client.get("/api/sector_agent")
            self.assertEqual(resp.status_code, 200)
            data = resp.get_json()
            self.assertEqual(data["rising_count"], 2)


if __name__ == "__main__":
    unittest.main()

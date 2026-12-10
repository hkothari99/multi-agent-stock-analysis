"""
Unit Tests for NSE Institutional Feed & Large Block Deals (`tests/test_nse_institutional_deals.py`)
===================================================================================================
Verifies:
1. Block deals parsing filters >= ₹10 Crore threshold.
2. Volume gainers parsing filters >= 2x weekly volume surge.
3. Candidate symbol aggregation correctly formats Yahoo/NSE tickers.
4. Telegram `/deals` and `/gainers` command parsing and formatted messages.
5. REST API routes `/api/market/block_deals` and `/api/market/volume_gainers`.
"""

import os
import tempfile
import unittest
from unittest.mock import patch, MagicMock
import nse_market_feed
from nse_market_feed import (
    fetch_nse_block_deals,
    fetch_nse_previous_day_deals,
    fetch_nse_volume_gainers,
    get_institutional_momentum_candidates,
    get_deal_context_for_symbol,
)
from app import app, process_telegram_incoming_message


class TestNseInstitutionalDeals(unittest.TestCase):

    def setUp(self):
        # Isolate NSE disk caches per test so live %TEMP% caches never bypass HTTP mocks
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._orig_caches = (
            nse_market_feed.BLOCK_DEALS_CACHE,
            nse_market_feed.PREV_DAY_DEALS_CACHE,
            nse_market_feed.VOL_GAINERS_CACHE,
        )
        nse_market_feed.BLOCK_DEALS_CACHE = os.path.join(self._tmp_dir.name, "block.json")
        nse_market_feed.PREV_DAY_DEALS_CACHE = os.path.join(self._tmp_dir.name, "prev.json")
        nse_market_feed.VOL_GAINERS_CACHE = os.path.join(self._tmp_dir.name, "vol.json")
        self.mock_block_deals_response = {
            "timestamp": "30-Nov-2026 14:16:56",
            "data": [
                {
                    "symbol": "ABCAPITAL",
                    "series": "BL",
                    "session": "Session 2",
                    "lastPrice": 412.0,
                    "pchange": 0.41,
                    "totalTradedVolume": 19395000,
                    "totalTradedValue": 7990740000.0,  # ₹799.07 Cr
                    "lastUpdateTime": "30-Nov-2026 14:16:56",
                },
                {
                    "symbol": "SMALLCO",
                    "series": "EQ",
                    "session": "Session 1",
                    "lastPrice": 50.0,
                    "pchange": 1.2,
                    "totalTradedVolume": 100000,
                    "totalTradedValue": 5000000.0,  # ₹0.5 Cr (< ₹10 Cr threshold)
                    "lastUpdateTime": "30-Nov-2026 09:30:00",
                },
            ]
        }

        self.mock_snapshot_response = {
            "as_on_date": "30-Nov-2026",
            "BLOCK_DEALS_DATA": [
                {
                    "buySell": "BUY",
                    "clientName": "GRASIM INDUSTRIES LIMITED",
                    "date": "30-Nov-2026",
                    "name": "Aditya Birla Capital Ltd.",
                    "qty": "19395000",
                    "symbol": "ABCAPITAL",
                    "watp": "412",
                },
            ],
            "BULK_DEALS_DATA": [
                {
                    "buySell": "BUY",
                    "clientName": "GRASIM INDUSTRIES LIMITED",
                    "date": "30-Nov-2026",
                    "name": "Aditya Birla Capital Ltd.",
                    "qty": "19395000",
                    "symbol": "ABCAPITAL",
                    "watp": "412",
                },
                {
                    "buySell": "BUY",
                    "clientName": "SBI MUTUAL FUND",
                    "date": "30-Nov-2026",
                    "name": "Coromandel International Ltd",
                    "qty": "1000000",
                    "symbol": "COROMANDEL",
                    "watp": "1800",
                },
                {
                    "buySell": "SELL",
                    "clientName": "PROMOTER ENTITY",
                    "date": "30-Nov-2026",
                    "name": "Sell Co",
                    "qty": "1000000",
                    "symbol": "SELLCO",
                    "watp": "500",
                },
                {
                    "buySell": "BUY",
                    "clientName": "TINY INVESTOR",
                    "date": "30-Nov-2026",
                    "name": "Tiny Co",
                    "qty": "10000",
                    "symbol": "TINYCO",
                    "watp": "100",
                },
            ],
        }

        self.mock_volume_gainers_response = {
            "data": [
                {
                    "symbol": "ITCHOTELS",
                    "companyName": "ITC Hotels Limited",
                    "volume": "2,155.11 L",
                    "week1volChange": 10.14,
                    "week2volChange": 15.88,
                    "ltp": 195.76,
                    "pChange": 6.01,
                    "turnover": "1,672.33 Cr",
                },
                {
                    "symbol": "LOWVOL",
                    "companyName": "Low Vol Corp",
                    "volume": "1.00 L",
                    "week1volChange": 1.1,
                    "week2volChange": 1.05,
                    "ltp": 100.0,
                    "pChange": -0.5,
                    "turnover": "10.00 Cr",
                },
            ]
        }

    def tearDown(self):
        (
            nse_market_feed.BLOCK_DEALS_CACHE,
            nse_market_feed.PREV_DAY_DEALS_CACHE,
            nse_market_feed.VOL_GAINERS_CACHE,
        ) = self._orig_caches
        self._tmp_dir.cleanup()

    @patch("requests.get")
    def test_01_block_deals_filters_ten_crores(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = self.mock_block_deals_response
        mock_get.return_value = mock_resp

        deals = fetch_nse_block_deals(min_value_cr=10.0, force_refresh=True)
        self.assertEqual(len(deals), 1)
        self.assertEqual(deals[0]["symbol"], "ABCAPITAL")
        self.assertEqual(deals[0]["nse_ticker"], "ABCAPITAL.NS")
        self.assertAlmostEqual(deals[0]["value_cr"], 799.07, places=1)
        self.assertTrue(deals[0]["is_institutional_large"])

    @patch("requests.get")
    def test_02_volume_gainers_filters_two_x(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = self.mock_volume_gainers_response
        mock_get.return_value = mock_resp

        gainers = fetch_nse_volume_gainers(min_vol_mult=2.0, force_refresh=True)
        self.assertEqual(len(gainers), 1)
        self.assertEqual(gainers[0]["symbol"], "ITCHOTELS")
        self.assertEqual(gainers[0]["nse_ticker"], "ITCHOTELS.NS")
        self.assertGreaterEqual(gainers[0]["effective_mult"], 15.0)

    @patch("requests.Session")
    @patch("requests.get")
    def test_03_combined_momentum_candidates(self, mock_get, mock_session_cls):
        def side_effect(url, **kwargs):
            m = MagicMock()
            m.status_code = 200
            if "block-deal" in url:
                m.json.return_value = self.mock_block_deals_response
            else:
                m.json.return_value = self.mock_volume_gainers_response
            return m

        mock_get.side_effect = side_effect
        sess_inst = MagicMock()
        snap_resp = MagicMock()
        snap_resp.status_code = 200
        snap_resp.json.return_value = self.mock_snapshot_response
        sess_inst.get.return_value = snap_resp
        mock_session_cls.return_value = sess_inst

        cands = get_institutional_momentum_candidates()
        self.assertIn("ABCAPITAL.NS", cands)
        self.assertIn("COROMANDEL.NS", cands)
        self.assertIn("ITCHOTELS.NS", cands)
        self.assertNotIn("SMALLCO.NS", cands)
        self.assertNotIn("SELLCO.NS", cands)

    @patch("requests.Session")
    @patch("requests.get")
    def test_04_telegram_commands_deals_and_gainers(self, mock_get, mock_session_cls):
        def side_effect(url, **kwargs):
            m = MagicMock()
            m.status_code = 200
            if "block-deal" in url:
                m.json.return_value = self.mock_block_deals_response
            else:
                m.json.return_value = self.mock_volume_gainers_response
            return m

        mock_get.side_effect = side_effect
        sess_inst = MagicMock()
        snap_resp = MagicMock()
        snap_resp.status_code = 200
        snap_resp.json.return_value = self.mock_snapshot_response
        sess_inst.get.return_value = snap_resp
        mock_session_cls.return_value = sess_inst

        msg_deals = process_telegram_incoming_message("/deals")
        self.assertIn("NSE OFFICIAL BLOCK DEALS", msg_deals)
        self.assertIn("ABCAPITAL", msg_deals)
        self.assertIn("799.07 Crores", msg_deals)
        self.assertIn("PREV-DAY LARGE BUY DEALS", msg_deals)

        msg_gainers = process_telegram_incoming_message("/gainers")
        self.assertIn("NSE VOLUME SPURTS & GAINERS", msg_gainers)
        self.assertIn("ITCHOTELS", msg_gainers)
        self.assertIn("Weekly Avg", msg_gainers)

    def test_05_http_api_endpoints(self):
        with app.test_client() as client:
            r1 = client.get("/api/market/block_deals")
            self.assertEqual(r1.status_code, 200)
            d1 = r1.get_json()
            self.assertEqual(d1["status"], "ok")
            self.assertIn("deals", d1)
            self.assertIn("previous_day_deals", d1)

            r2 = client.get("/api/market/volume_gainers")
            self.assertEqual(r2.status_code, 200)
            d2 = r2.get_json()
            self.assertEqual(d2["status"], "ok")
            self.assertIn("gainers", d2)

    @patch("requests.Session")
    def test_06_previous_day_large_deals_and_dedup(self, mock_session_cls):
        sess_inst = MagicMock()
        snap_resp = MagicMock()
        snap_resp.status_code = 200
        snap_resp.json.return_value = self.mock_snapshot_response
        sess_inst.get.return_value = snap_resp
        mock_session_cls.return_value = sess_inst

        res = fetch_nse_previous_day_deals(min_value_cr=10.0, deal_side="BUY", force_refresh=True)
        self.assertEqual(res["as_on_date"], "30-Nov-2026")
        syms = [d["symbol"] for d in res["deals"]]
        # ABCAPITAL appeared in both BLOCK and BULK — must deduplicate to 1 entry
        self.assertEqual(syms.count("ABCAPITAL"), 1)
        self.assertIn("COROMANDEL", syms)
        self.assertNotIn("SELLCO", syms)
        self.assertNotIn("TINYCO", syms)


if __name__ == "__main__":
    unittest.main()

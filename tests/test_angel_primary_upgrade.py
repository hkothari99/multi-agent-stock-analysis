"""
Unit & Integration Tests for Yahoo-Optional Multi-Provider Upgrade:
  1. scrip_master AMXIDX index resolution + local SQLite company name resolver
  2. Angel One SmartAPI getCandleData historical OHLCV + rate-limit backoff
  3. Real 15m Session VWAP & ORB breakout calculation
  4. Screener.in Indian fundamental ratio parser
  5. get_live_evidence_bundle Yahoo-free primary execution path
  6. /api/data_health endpoint
"""

import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch
import pandas as pd

import scrip_master
import angel_data_client
import data_sources
from scoring import evaluate_deterministic
from app import app


class TestAngelPrimaryUpgrade(unittest.TestCase):

    def setUp(self):
        angel_data_client._CANDLE_CACHE.clear()
        data_sources._SCREENER_CACHE.clear()

    def test_01_scrip_master_index_tokens(self):
        self.assertEqual(scrip_master.get_token_for_symbol("^NSEI"), "99926000")
        self.assertEqual(scrip_master.get_token_for_symbol("^CNXIT"), "99926008")
        self.assertEqual(scrip_master.get_token_for_symbol("^INDIAVIX"), "99926017")
        self.assertEqual(scrip_master.get_token_for_symbol("NIFTY BANK"), "99926009")

    def test_02_angel_historical_df_parses_and_handles_rate_limit(self):
        mock_cli = MagicMock()
        mock_cli.is_authenticated = True
        now = datetime.now()
        sample_rows = [
            [(now - timedelta(days=i)).strftime("%Y-%m-%dT00:00:00+05:30"), 1480 + i, 1505 + i, 1475 + i, 1495 + i, 1000000 + i * 1000]
            for i in range(10, 0, -1)
        ]
        # First attempt hits rate limit exception, second attempt succeeds cleanly
        mock_cli.smart_api.getCandleData.side_effect = [
            Exception("Access denied because of exceeding access rate"),
            {"status": True, "message": "SUCCESS", "data": sample_rows},
        ]

        with patch("angel_data_client.time.sleep", return_value=None):
            df = angel_data_client.get_angel_historical_df("^NSEI", days=30, interval="ONE_DAY", client=mock_cli, force_refresh=True)

        self.assertIsNotNone(df)
        self.assertEqual(len(df), 10)
        self.assertListEqual(list(df.columns), ["Open", "High", "Low", "Close", "Volume"])
        self.assertGreater(float(df["Close"].iloc[-1]), 1495.0)

    def test_03_intraday_vwap_and_orb_15m(self):
        # Prior day + today 15m candles (price breaks above first candle High 1500 & VWAP)
        rows = [
            ["2026-12-09T09:15:00+05:30", 1470.0, 1485.0, 1468.0, 1480.0, 100000],
            ["2026-12-10T09:15:00+05:30", 1490.0, 1500.0, 1488.0, 1495.0, 200000],
            ["2026-12-10T09:30:00+05:30", 1496.0, 1525.0, 1494.0, 1520.0, 300000],
        ]
        df_15m = pd.DataFrame(rows, columns=["Datetime", "Open", "High", "Low", "Close", "Volume"])
        df_15m["Datetime"] = pd.to_datetime(df_15m["Datetime"])
        df_15m = df_15m.set_index("Datetime")

        with patch("angel_data_client.get_angel_historical_df", return_value=df_15m):
            intra = angel_data_client.compute_intraday_vwap_and_orb("CIPLA.NS")

        self.assertIsNotNone(intra)
        self.assertEqual(intra["orb_high"], 1500.0)
        self.assertEqual(intra["orb_low"], 1488.0)
        self.assertTrue(intra["above_vwap"])
        self.assertTrue(intra["orb_breakout"])
        self.assertEqual(intra["rvol_15m"], 2.0)

    def test_04_screener_fundamentals_parser(self):
        sample_html = """
        <html>
        <h1>Cipla Ltd</h1>
        <div id="top-ratios">
          <ul>
            <li><span class="name">Market Cap</span><span class="value">₹ <span class="number">1,20,659</span> Cr.</span></li>
            <li><span class="name">High / Low</span><span class="value">₹ <span class="number">1,540</span> / <span class="number">1,252</span></span></li>
            <li><span class="name">Stock P/E</span><span class="value"><span class="number">38.9</span></span></li>
            <li><span class="name">ROCE</span><span class="value"><span class="number">15.5</span> %</span></li>
            <li><span class="name">ROE</span><span class="value"><span class="number">11.6</span> %</span></li>
          </ul>
        </div>
        <a href="/market/IN001/">Pharmaceuticals</a>
        </html>
        """
        mock_resp = MagicMock(status_code=200, text=sample_html)
        with patch.object(data_sources._session, "get", return_value=mock_resp):
            f = data_sources.fetch_screener_fundamentals("CIPLA.NS", force_refresh=True)

        self.assertEqual(f["name"], "Cipla Ltd")
        self.assertEqual(f["sector"], "Pharmaceuticals")
        self.assertAlmostEqual(f["market_cap"], 120659e7, places=0)
        self.assertAlmostEqual(f["pe_ratio"], 38.9, places=1)
        self.assertAlmostEqual(f["roe"], 0.116, places=3)
        self.assertAlmostEqual(f["roce"], 0.155, places=3)
        self.assertAlmostEqual(f["hi_52w"], 1540.0, places=1)
        self.assertAlmostEqual(f["lo_52w"], 1252.0, places=1)

    @patch("yfinance.Ticker", side_effect=AssertionError("Yahoo Finance should NOT be called when Angel One + Screener succeed!"))
    @patch("data_sources.fetch_google_news_rss", return_value=[{"title": "Cipla wins order", "publisher": "ET", "sentiment": "positive", "link": "https://example.com"}])
    @patch("data_sources.fetch_screener_fundamentals", return_value={"name": "Cipla Ltd", "sector": "Pharmaceuticals", "market_cap": 1.2e12, "pe_ratio": 38.9, "roe": 0.12, "roce": 0.16, "hi_52w": 1540.0, "lo_52w": 1252.0, "source": "SCREENER_IN"})
    @patch("angel_data_client.compute_intraday_vwap_and_orb", return_value={"vwap": 1485.0, "vwap_distance_pct": 1.68, "above_vwap": True, "orb_high": 1500.0, "orb_low": 1480.0, "orb_breakout": True, "rvol_15m": 1.8, "source": "ANGEL_ONE_15M"})
    def test_05_bundle_zero_yahoo_dependency_and_vwap_scoring(self, _mock_intra, _mock_scr, _mock_news, _mock_yf):
        idx = pd.date_range("2026-01-01", periods=65, freq="B")
        daily_df = pd.DataFrame(
            {
                "Open": [1400.0 + i for i in range(65)],
                "High": [1415.0 + i for i in range(65)],
                "Low": [1395.0 + i for i in range(65)],
                "Close": [1410.0 + i for i in range(65)],
                "Volume": [1000000] * 64 + [2400000],
            },
            index=idx,
        )
        mock_cli = MagicMock()
        mock_cli.get_batch_quotes.return_value = {
            "CIPLA": {"ltp": 1510.0, "open": 1490.0, "high": 1515.0, "low": 1485.0, "close": 1473.0, "day_change_pct": 2.51, "volume": 2400000, "52w_high": 1540.0, "52w_low": 1200.0}
        }

        with patch("angel_data_client.get_angel_historical_df", return_value=daily_df), \
             patch("angel_data_client.get_angel_client", return_value=mock_cli):
            bundle = data_sources.get_live_evidence_bundle("CIPLA.NS", "large")

        self.assertIsNotNone(bundle)
        self.assertEqual(bundle["data_source_primary"], "ANGEL_ONE")
        self.assertEqual(bundle["data_provenance"]["candles"], "ANGEL_ONE")
        self.assertEqual(bundle["data_provenance"]["fundamentals"], "SCREENER_IN")
        self.assertTrue(bundle["technicals"]["orb_breakout"])
        self.assertEqual(bundle["technicals"]["rvol_5m"], 1.8)

        with patch("sector_rotation.get_sector_tailwind_score", return_value={"sector": "NIFTY PHARMA", "quadrant": "LEADING", "confidence_adjustment": 15, "mansfield_rs": 3.4, "dmrs_velocity": 0.6, "reasoning": "Mock LEADING"}):
            scored = evaluate_deterministic(bundle)
        self.assertTrue(any("Above VWAP" in r for r in scored["scores"]["technician"]["reasons"]))
        self.assertTrue(any("15m ORB breakout" in r for r in scored["scores"]["bull"]["reasons"]))

    def test_06_data_health_api_endpoint(self):
        with app.test_client() as client:
            resp = client.get("/api/data_health")
            self.assertEqual(resp.status_code, 200)
            data = resp.get_json()
            self.assertEqual(data["status"], "ok")
            self.assertIn("yahoo_independence_pct", data)
            self.assertIn("telemetry", data)


if __name__ == "__main__":
    unittest.main()

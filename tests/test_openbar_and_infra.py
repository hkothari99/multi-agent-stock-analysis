"""
Test Suite for OpenBar Chart Suite, Pine v6 Exporter, OpenBar Loopback Bridge,
and stdlib zlib/gzip HTTP Compression Middleware.
"""

import gzip
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

import numpy as np
import pandas as pd


class _MockOpenBarHandler(BaseHTTPRequestHandler):
    recorded = []

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"symbol": "NSE:RELIANCE", "interval": "1d"}).encode())

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode() or "{}") if length else {}
        self.__class__.recorded.append((self.path, body))
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"ok": True, "path": self.path}).encode())

    def log_message(self, format, *args):
        pass


class TestOpenBarAndInfra(unittest.TestCase):
    def _sample_ohlcv(self, n: int = 130) -> pd.DataFrame:
        rng = np.random.default_rng(99)
        dates = pd.bdate_range("2026-01-01", periods=n)
        rets = 0.0015 + rng.normal(0.0, 0.015, n)
        closes = 1000.0 * np.cumprod(1.0 + rets)
        opens = np.concatenate(([1000.0], closes[:-1]))
        highs = np.maximum(opens, closes) * (1.0 + rng.uniform(0.002, 0.015, n))
        lows = np.minimum(opens, closes) * (1.0 - rng.uniform(0.002, 0.015, n))
        vols = rng.integers(100_000, 1_500_000, size=n).astype(float)
        return pd.DataFrame(
            {"Open": opens, "High": highs, "Low": lows, "Close": closes, "Volume": vols},
            index=dates,
        )

    def test_01_vpvr_avwap_ha_renko_linreg_and_divergence(self):
        from openbar_chart_suite import (
            compute_anchored_vwap,
            compute_heikin_ashi,
            compute_linreg_channel,
            compute_renko,
            compute_vpvr,
            detect_rsi_divergences,
        )

        df = self._sample_ohlcv(130)
        vpvr = compute_vpvr(df, rows=24, va_pct=70.0)
        self.assertTrue(vpvr["available"])
        self.assertGreaterEqual(vpvr["vah"], vpvr["poc"])
        self.assertGreaterEqual(vpvr["poc"], vpvr["val"])
        va_vol = sum(b["total"] for b in vpvr["bins"] if b["in_value_area"])
        self.assertGreaterEqual(va_vol / vpvr["total_volume"], 0.69)

        avwap = compute_anchored_vwap(df, lookback_swing=60, std_mult=1.0)
        self.assertTrue(avwap["available"])
        self.assertGreaterEqual(avwap["upper"][-1]["value"], avwap["line"][-1]["value"])
        self.assertGreaterEqual(avwap["line"][-1]["value"], avwap["lower"][-1]["value"])

        ha = compute_heikin_ashi(df)
        self.assertEqual(len(ha), len(df))
        self.assertGreaterEqual(ha[-1]["high"], max(ha[-1]["open"], ha[-1]["close"]))

        renko = compute_renko(df)
        self.assertGreater(renko["brick_size"], 0.0)
        self.assertGreater(len(renko["bricks"]), 0)
        # Strictly ascending dates for Lightweight Charts compatibility
        dates = [b["time"] for b in renko["bricks"]]
        self.assertEqual(dates, sorted(set(dates)))

        # Perfect linear series should yield R² near 1.0
        lin_dates = pd.bdate_range("2026-01-01", periods=50)
        lin_vals = np.linspace(100.0, 200.0, 50)
        lin_df = pd.DataFrame(
            {"Open": lin_vals, "High": lin_vals + 1, "Low": lin_vals - 1, "Close": lin_vals, "Volume": 1000.0},
            index=lin_dates,
        )
        lr = compute_linreg_channel(lin_df, length=50, mult=2.0)
        self.assertTrue(lr["available"])
        self.assertGreater(lr["r2"], 0.999)
        self.assertAlmostEqual(lr["slope_total_pct"], 100.0, places=1)

        divs = detect_rsi_divergences(df)
        self.assertIsInstance(divs, list)

    def test_02_pine_script_generation_and_openbar_folder_sync(self):
        from openbar_chart_suite import generate_pine_script, sync_pine_scripts_to_openbar

        for key in ("minervini_vcp", "raschke_pullback", "nse_quant_overlay"):
            out = generate_pine_script(key, symbol="MCX")
            self.assertIn("//@version=6", out["code"])
            self.assertTrue(out["filename"].endswith(".pine"))

        with tempfile.TemporaryDirectory() as tmp:
            ind_dir = os.path.join(tmp, "indicators")
            sync_res = sync_pine_scripts_to_openbar(symbols=["RELIANCE", "MCX"], indicators_dir=ind_dir)
            self.assertEqual(sync_res["status"], "ok")
            self.assertEqual(len(sync_res["scripts_written"]), 3)
            self.assertTrue(os.path.exists(sync_res["watchlist_path"]))
            with open(sync_res["watchlist_path"], encoding="utf-8") as wf:
                wl_text = wf.read()
            self.assertIn("NSE:RELIANCE", wl_text)
            self.assertIn("NSE:MCX", wl_text)

    def test_03_openbar_loopback_bridge_ssrf_guard_and_mock_push(self):
        from openbar_chart_suite import OpenBarBridgeClient

        with self.assertRaises(ValueError):
            OpenBarBridgeClient("https://evil.example.com:19836")

        _MockOpenBarHandler.recorded = []
        srv = HTTPServer(("127.0.0.1", 0), _MockOpenBarHandler)
        port = srv.server_port
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            client = OpenBarBridgeClient(f"http://127.0.0.1:{port}")
            st = client.get_state()
            self.assertTrue(st["connected"])

            res = client.push_trade_setup(
                "MCX",
                entry_price=4000.0,
                stop_loss=3800.0,
                target_1=4300.0,
                target_2=4600.0,
                strategy="Minervini VCP",
                add_alert=True,
            )
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["openbar_symbol"], "NSE:MCX")
            paths = [p for p, _ in _MockOpenBarHandler.recorded]
            self.assertIn("/api/chart", paths)
            self.assertEqual(paths.count("/api/drawing"), 4)
            self.assertIn("/api/notes", paths)
            self.assertIn("/api/alert", paths)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_04_flask_openbar_routes_and_zlib_gzip_compression(self):
        os.environ["TESTING"] = "1"
        import app as app_module

        client = app_module.app.test_client()
        df = self._sample_ohlcv(120)

        with patch("angel_data_client.fetch_ohlcv_angel_first", return_value=df):
            r_ha = client.get("/api/chart_data/MCX?mode=ha", headers={"X-Forwarded-For": "203.0.113.10"})
            self.assertEqual(r_ha.status_code, 200)
            p_ha = r_ha.get_json()
            self.assertEqual(p_ha["status"], "success")
            self.assertIn("vpvr", p_ha)
            self.assertIn("avwap", p_ha)
            self.assertIn("linreg", p_ha)
            self.assertTrue(p_ha["vpvr"]["available"])

            r_renko = client.get("/api/chart_data/MCX?mode=renko")
            self.assertEqual(r_renko.status_code, 200)
            self.assertGreater(r_renko.get_json()["renko_brick_size"], 0.0)

        # Pine download route
        r_pine = client.get("/api/pine_export?strategy=raschke_pullback&symbol=INFY&download=1")
        self.assertEqual(r_pine.status_code, 200)
        self.assertIn(b"//@version=6", r_pine.data)

        # Verify zlib gzip compression on GET /
        r_gz = client.get("/", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(r_gz.status_code, 200)
        self.assertEqual(r_gz.headers.get("Content-Encoding"), "gzip")
        decompressed = gzip.decompress(r_gz.data)
        self.assertIn(b"tv-chart-view", decompressed)
        self.assertLess(len(r_gz.data), len(decompressed))

        # Mutating bridge push requires auth when proxied
        if app_module.DASHBOARD_ACCESS_KEY:
            r_unauth = client.post(
                "/api/openbar_bridge/push",
                headers={"X-Forwarded-For": "203.0.113.10"},
                json={"symbol": "MCX"},
            )
            self.assertEqual(r_unauth.status_code, 401)


if __name__ == "__main__":
    unittest.main()

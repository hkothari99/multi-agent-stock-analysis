"""
Verification suite for 57-strategy live wiring, portable cron endpoints,
cloud cluster identity detection, and non-mocked Telegram commands/webhooks.
"""

import os
import sys
import unittest
from unittest.mock import patch

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from strategies.registry import default_registry
from core.cluster_coordination import get_node_identity
from data_sources import load_demo_data


class TestCloudAutonomousScanner(unittest.TestCase):

    def test_01_registry_has_57_unique_strategies(self):
        strats = default_registry.get_strategies()
        names = [getattr(s, "name", type(s).__name__) for s in strats]
        self.assertEqual(len(strats), 57)
        self.assertEqual(len(set(names)), 57)

    def test_02_run_agent_pipeline_populates_all_57_strategies(self):
        from app import run_agent_pipeline, global_state, reset_state_for_run, format_buy_signal_message

        reset_state_for_run("demo")
        with patch("app.AGENT_DELAY", 0.0), patch("app.save_run_audit", return_value=None):
            run_agent_pipeline("demo", is_routine_auto_scan=True)

        verdicts = global_state.get("verdicts", [])
        self.assertGreater(len(verdicts), 0)
        first = verdicts[0]
        self.assertIn("quant_strategies", first)
        self.assertEqual(len(first["quant_strategies"]), 57)
        self.assertIn("/57", first.get("strategy_confluence", ""))

        # Format buy message must render triggered strategy names cleanly
        sample_buy = dict(first)
        sample_buy["triggered_strategies"] = ["Minervini VCP", "Raschke Holy Grail"]
        msg = format_buy_signal_message(sample_buy)
        self.assertIn("Strategies Matched (2/57)", msg)
        self.assertIn("Minervini VCP", msg)

    def test_03_telegram_scan_command_returns_stock_sl_targets(self):
        from app import process_telegram_incoming_message

        demo_bundles = load_demo_data(os.path.join(BASE_DIR, "demo_data"))
        self.assertGreater(len(demo_bundles), 0)

        with patch("app.fetch_and_screen_universe", return_value=(demo_bundles, len(demo_bundles))):
            reply = process_telegram_incoming_message("/scan", sender_chat_id="test_chat")

        self.assertIn("LIVE ANGEL ONE", reply)
        self.assertIn("57-STRATEGY SCAN", reply)
        self.assertIn("Entry:", reply)
        self.assertIn("SL:", reply)
        self.assertIn("T1:", reply)
        self.assertIn("T2:", reply)

    def test_04_telegram_real_report_not_hardcoded(self):
        from app import process_telegram_incoming_message

        bearish_bundle = {
            "symbol": "TESTBEAR.NS",
            "name": "Test Bear Co",
            "cap_segment": "mid",
            "price": {"live": 250.0, "day_change_pct": -3.5, "day_high": 258.0, "day_low": 248.0, "previous_close": 259.0},
            "technicals": {
                "trend": "down", "price_vs_sma_pct": -8.2, "rvol": 0.7, "rsi_14": 34.0,
                "adx_14": 18.0, "plus_di": 12.0, "minus_di": 28.0, "swing_high": 280.0,
                "swing_low": 245.0, "atr_14": 6.5, "window_return_pct": -12.0
            },
            "range_52w": {"high": 340.0, "low": 240.0, "position_pct": 10.0},
            "fundamentals": {"roe": 6.0, "debt_to_equity": 1.8},
            "analyst": {"consensus": "Sell", "upside_pct": -5.0, "buy_pct": 20.0},
            "news": {"total": 2, "positive": 0, "negative": 2, "tone": "Negative"},
        }

        with patch("data_sources.fetch_single_stock_evidence", return_value=bearish_bundle):
            reply = process_telegram_incoming_message("report TESTBEAR", sender_chat_id="test_chat")

        self.assertIn("LIVE ANALYSIS", reply)
        self.assertNotIn("BUY (High Institutional Conviction)", reply)
        self.assertIn("/57", reply)
        self.assertIn("Target 1:", reply)

    def test_05_cron_endpoints_and_webhook_auth_enforced(self):
        from app import app

        with patch.dict(os.environ, {
            "CRON_SECRET": "unit-cron-secret-99",
            "TELEGRAM_WEBHOOK_SECRET": "unit-tg-secret",
            "TELEGRAM_CHAT_ID": "999111",
        }):
            with app.test_client() as client:
                # Unauthorized cron request rejected
                unauth = client.get("/api/cron/monitor")
                self.assertEqual(unauth.status_code, 401)

                # Authorized Bearer CRON_SECRET executes monitor
                with patch("app.run_open_positions_monitor", return_value={"monitored": 0, "signal_exits": 0, "paper_exits": 0}):
                    ok_mon = client.get("/api/cron/monitor", headers={"Authorization": "Bearer unit-cron-secret-99"})
                    self.assertEqual(ok_mon.status_code, 200)
                    self.assertEqual(ok_mon.get_json()["status"], "ok")

                # Cron scan respects bearer token too
                with patch("app.run_autonomous_market_cycle", return_value={"status": "executed", "scan_executed": True}):
                    ok_scan = client.get("/api/cron/scan", headers={"Authorization": "Bearer unit-cron-secret-99"})
                    self.assertEqual(ok_scan.status_code, 200)
                    self.assertTrue(ok_scan.get_json()["scan_executed"])

                # Telegram webhook rejects wrong secret
                bad_wh = client.post("/telegram/webhook", json={"message": {"chat": {"id": 999111}, "text": "status"}})
                self.assertEqual(bad_wh.status_code, 403)

                # Valid webhook secret dispatches reply
                with patch("app.process_telegram_incoming_message", return_value="OK_REPLY"), \
                     patch("app.send_telegram_message", return_value=True) as mock_send:
                    good_wh = client.post(
                        "/telegram/webhook",
                        headers={"X-Telegram-Bot-Api-Secret-Token": "unit-tg-secret"},
                        json={"message": {"chat": {"id": 999111}, "text": "/scan"}}
                    )
                    self.assertEqual(good_wh.status_code, 200)
                    mock_send.assert_called_once_with("OK_REPLY")

    def test_06_cloud_container_role_autodetection(self):
        with patch.dict(os.environ, {"NODE_ROLE": "", "ANGEL_API_KEY": "k1", "ANGEL_CLIENT_CODE": "c1", "CRON_SECRET": "cron1"}, clear=False):
            _, role_cloud = get_node_identity()
            self.assertEqual(role_cloud, "CLOUD_STANDBY")

        with patch.dict(os.environ, {
            "NODE_ROLE": "", "ANGEL_API_KEY": "k1", "ANGEL_CLIENT_CODE": "c1",
            "CRON_SECRET": "", "FLY_APP_NAME": "", "RENDER": "", "RAILWAY_ENVIRONMENT": "", "K_SERVICE": "", "DYNO": ""
        }, clear=False):
            with patch("core.cluster_coordination.os.path.exists", return_value=False), \
                 patch("core.cluster_coordination.os.path.isdir", return_value=False):
                _, role_local = get_node_identity()
                self.assertEqual(role_local, "PRIMARY_ANGEL")


if __name__ == "__main__":
    unittest.main(verbosity=2)

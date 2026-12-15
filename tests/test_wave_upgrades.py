import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import patch

import numpy as np
import pandas as pd

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)


class TestWaveUpgrades(unittest.TestCase):
    """Regression tests covering Waves 1-3 audits, Angel-first upgrades, and UI/cluster hardening."""

    def test_01_market_lab_dp_not_double_gst_taxed(self):
        from market_lab_engine import get_statutory_friction_pct

        notional = 100000.0
        pct = get_statutory_friction_pct(notional)
        # Expected: stt(0.0020) + stamp(0.00015) + txn(0.0000594) + sebi(0.000002)
        # + dp(14.75/100000=0.0001475) + slip(0.0010) + gst(0.18*(txn+sebi))
        expected_no_dp_gst = (
            0.0020 + 0.00015 + 2 * 0.0000297 + 2 * 0.000001
            + (14.75 / notional) + 0.0010
            + 0.18 * (2 * 0.0000297 + 2 * 0.000001)
        )
        self.assertAlmostEqual(pct, expected_no_dp_gst, places=8)

    def test_02_backtest_supertrend_state_and_non_lookahead_orb(self):
        from backtest_engine import StrategyBacktestRunner

        dates = pd.bdate_range("2025-01-01", periods=80)
        # Strong rally then sharp selloff to flip SuperTrend both ways
        closes = np.concatenate([
            np.linspace(100, 160, 45),
            np.linspace(158, 95, 35),
        ])
        df = pd.DataFrame({
            "Open": closes * 0.995,
            "High": closes * 1.015,
            "Low": closes * 0.985,
            "Close": closes,
            "Volume": np.full(80, 1_500_000),
        }, index=dates)

        # Force high RVOL + close near high on bar 25, then next bar opens low and drops
        df.iloc[25, df.columns.get_loc("Open")] = 120.0
        df.iloc[25, df.columns.get_loc("Low")] = 119.5
        df.iloc[25, df.columns.get_loc("High")] = 126.0
        df.iloc[25, df.columns.get_loc("Close")] = 125.8
        df.iloc[25, df.columns.get_loc("Volume")] = 6_000_000

        runner = StrategyBacktestRunner(df, ticker="TESTST.NS")
        st_vals = set(runner.df["SuperTrend_Direction"].unique().tolist())
        self.assertIn(1, st_vals)
        self.assertIn(-1, st_vals)

        orb_res = runner.run_intraday_orb()
        self.assertIn("gross_wins", orb_res)
        for tr in orb_res.get("recent_sample_trades", []):
            # Must not enter at bar 25 close 125.8; must enter at bar >= 26 Open
            self.assertNotEqual(tr["entry_date"], str(dates[25]))

    def test_03_trade_lifecycle_partial_exit_weighted_pnl(self):
        from trade_lifecycle import TradeLifecycleManager, ExitReason

        tmp_db = os.path.join(tempfile.gettempdir(), f"test_tl_partial_{os.getpid()}.db")
        for suf in ("", "-wal", "-shm"):
            if os.path.exists(tmp_db + suf):
                os.remove(tmp_db + suf)

        try:
            with patch.dict(os.environ, {"SIGNALS_DB_PATH": tmp_db}):
                mgr = TradeLifecycleManager(portfolio_capital=100000.0)
                created = mgr.create_trade_from_signal(
                    symbol="PARTIALCO",
                    strategy_name="Minervini Stage 2",
                    horizon="swing",
                    entry_price=100.0,
                    stop_loss=90.0,
                    target_1=120.0,
                    target_2=140.0,
                    confidence=9,
                    allocated_capital=10000.0,
                )
                self.assertTrue(created["success"])
                tid = created["trade_id"]
                exec_res = mgr.execute_entry(tid, live_price=100.0, slippage_pct=0.0)
                self.assertTrue(exec_res["success"])

                # Trigger T1 partial exit (50% sold at 120)
                t1_res = mgr.update_price_and_check_triggers(tid, current_price=121.0, days_open=3)
                self.assertEqual(t1_res["action"], "PARTIAL_EXIT")

                # Close runner at T2 (140)
                t2_res = mgr.update_price_and_check_triggers(tid, current_price=141.0, days_open=6)
                self.assertEqual(t2_res["action"], "CLOSED")
                self.assertEqual(t2_res["exit_reason"], ExitReason.HIT_T2_FULL.value)
                # Weighted gross: 50sh @ 120 + 50sh @ 140 (~30% gain on 10k) minus statutory fees/taxes
                self.assertGreater(t2_res["net_pnl_inr"], 1500.0)
        finally:
            for suf in ("", "-wal", "-shm"):
                if os.path.exists(tmp_db + suf):
                    try:
                        os.remove(tmp_db + suf)
                    except Exception:
                        pass

    def test_04_alpha_radar_live_pcr_and_max_pain(self):
        from alpha_radar import _fetch_nse_option_chain_pcr_and_max_pain, compute_nifty_derivatives_pulse

        sample_oc = {
            "records": {
                "data": [
                    {"strikePrice": 24000, "PE": {"openInterest": 500000}, "CE": {"openInterest": 100000}},
                    {"strikePrice": 24500, "PE": {"openInterest": 300000}, "CE": {"openInterest": 300000}},
                    {"strikePrice": 25000, "PE": {"openInterest": 100000}, "CE": {"openInterest": 500000}},
                ]
            }
        }
        with patch("nse_market_feed._NSE_SESSION.get_json", return_value=sample_oc):
            oc = _fetch_nse_option_chain_pcr_and_max_pain(24510.0)
            self.assertIsNotNone(oc)
            self.assertEqual(oc["source"], "NSE_OPTION_CHAIN")
            self.assertAlmostEqual(oc["pcr_ratio"], 1.0, places=2)
            self.assertEqual(oc["max_pain_strike"], 24500)

        with patch("nse_market_feed._NSE_SESSION.get_json", return_value=None), \
             patch("angel_data_client.fetch_ohlcv_angel_first", return_value=None):
            pulse = compute_nifty_derivatives_pulse()
            self.assertEqual(pulse["source"], "UNAVAILABLE_FALLBACK")

    def test_05_websocket_cache_priority_in_batch_quotes(self):
        import angel_data_client as adc

        with adc._WS_LOCK:
            adc._WS_LTP_CACHE["TESTWS"] = {
                "symbol": "TESTWS",
                "open": 500.0,
                "high": 515.0,
                "low": 498.0,
                "close": 499.0,
                "ltp": 512.25,
                "day_change_pct": 2.66,
                "volume": 120000,
                "ts": time.time(),
                "source": "ANGEL_ONE_WS",
            }
        try:
            with patch.object(adc, "get_angel_client", return_value=None):
                out = adc.get_realtime_batch_ohlc(["TESTWS"])
                self.assertIn("TESTWS", out)
                self.assertEqual(out["TESTWS"]["source"], "ANGEL_ONE_WS")
                self.assertAlmostEqual(out["TESTWS"]["ltp"], 512.25, places=2)
        finally:
            with adc._WS_LOCK:
                adc._WS_LTP_CACHE.pop("TESTWS", None)

    def test_06_risk_officer_filter_e_and_asm_gsm_clean(self):
        import risk_engine

        ev = {
            "symbol": "TESTRISK",
            "price": {"live": 500.0, "day_change_pct": 1.2, "day_high": 505.0, "day_low": 495.0, "volume": 100000, "rvol": 1.5},
            "technicals": {"atr_14": 10.0, "rsi_14": 58.0, "adx": 28.0},
            "fundamentals": {"pe_ratio": 25.0, "sector": "IT"},
            "news": ["Strong Q2 order book growth"],
            "analyst": {"upside_pct": 18.0},
        }
        eval_res = {
            "verdict": {"verdict": "BUY", "confidence": 8, "bull_score": 85, "bear_score": 15},
            "horizons": {"swing": {"levels": {"entry_zone": [498.0, 502.0], "stop_loss": 475.0, "target_1": 560.0, "target_2": 600.0}}},
        }
        macro = {"regime": "CASH MODE", "regime_warning": "VIX > 24", "india_vix": 29.0, "crude_oil_usd": 75.0, "market_breadth": {"is_hostile": False, "composite_score": 55}}
        with patch("risk_engine.check_data_staleness", return_value=(False, 2, "Fresh")), \
             patch("risk_engine.check_earnings_blackout", return_value=(False, "")):
            ro = risk_engine.risk_officer_evaluation(ev, eval_res, macro)
        self.assertTrue(ro["veto_applied"])
        self.assertEqual(ro["final_verdict"], "WATCH")
        self.assertIn("CASH MODE", ro["veto_reason"])

        # Filter E must never upgrade AVOID -> WATCH in CASH MODE
        eval_avoid = {
            "verdict": {"verdict": "AVOID", "confidence": 3, "bull_score": 20, "bear_score": 80},
            "horizons": {},
        }
        with patch("risk_engine.check_data_staleness", return_value=(False, 2, "Fresh")), \
             patch("risk_engine.check_earnings_blackout", return_value=(False, "")):
            ro_avoid = risk_engine.risk_officer_evaluation(ev, eval_avoid, macro)
        self.assertEqual(ro_avoid["final_verdict"], "AVOID")

    def test_07_app_logout_config_closing_bell_and_telegram(self):
        import app as app_mod
        from telegram_alerts import format_gap_check_alert

        # Telegram index level must not carry ₹ prefix
        gap_txt = format_gap_check_alert([], nifty_open_pct=0.35, nifty_cmp=24650.5, vix=13.2)
        self.assertIn("Level: 24,650.5", gap_txt)
        self.assertNotIn("₹24,650.5", gap_txt)

        # Config and logout cookies
        client = app_mod.app.test_client()
        cfg_resp = client.get("/config")
        self.assertEqual(cfg_resp.status_code, 200)
        cfg = cfg_resp.get_json()
        self.assertIn("auto_scan_active", cfg)

        dh_resp = client.get("/api/data_health")
        self.assertEqual(dh_resp.status_code, 200)
        dh = dh_resp.get_json()
        self.assertIn("ws_stream", dh)
        self.assertIn("circuit_breaker_tripped", dh)

        logout_resp = client.get("/logout")
        cookies = "\n".join(logout_resp.headers.getlist("Set-Cookie"))
        self.assertIn("quant_access_key=", cookies)
        self.assertIn("quant_session_token=", cookies)

        # Closing bell fires at 15:30 IST instead of being shadowed by hourly pulse
        ist = timezone(timedelta(hours=5, minutes=30))
        closing_dt = datetime(2026, 12, 10, 15, 30, tzinfo=ist)
        sent_msgs = []
        app_mod.market_bell_notified_date = None
        app_mod.last_hourly_pulse_hour = -1
        with patch("core.cluster_coordination.claim_daily_event_once", return_value=True), \
             patch("app.send_telegram_message", side_effect=lambda m: sent_msgs.append(m) or True), \
             patch("paper_trading_engine.format_daily_paper_telegram_report", return_value="PAPER REPORT"), \
             patch("paper_trading_engine.advance_trial_day", return_value=None):
            app_mod._dispatch_market_bells_if_due(closing_dt, "2026-12-10")
        self.assertTrue(any("CLOSING BELL" in m for m in sent_msgs))

    def test_08_db_adapter_thread_local_sessions(self):
        from core.db_adapter import _get_http_session

        s_main = _get_http_session()
        other = []
        t = threading.Thread(target=lambda: other.append(_get_http_session()))
        t.start()
        t.join(timeout=5)
        self.assertEqual(len(other), 1)
        self.assertIsNot(s_main, other[0])

    def test_09_yahoo_fallback_appends_nse_suffix_and_vector_grid_kelly(self):
        import angel_data_client as adc
        from vector_grid_optimizer import VectorizedStrategySweeper

        seen_symbols = []

        class _FakeTicker:
            def __init__(self, sym):
                seen_symbols.append(sym)
            def history(self, period="1y", interval="1d"):
                return pd.DataFrame({"Close": [1800.0]})

        with patch.object(adc, "get_angel_historical_df", return_value=None), \
             patch("yfinance.Ticker", side_effect=_FakeTicker):
            df = adc.fetch_ohlcv_angel_first("INFY", days=365, exchange="NSE")
        self.assertIsNotNone(df)
        self.assertEqual(seen_symbols, ["INFY.NS"])

        dates = pd.bdate_range("2025-01-01", periods=120)
        closes = np.linspace(100, 160, 120) + np.sin(np.arange(120) * 0.4) * 3.0
        hist = pd.DataFrame({
            "Open": closes * 0.995,
            "High": closes * 1.015,
            "Low": closes * 0.985,
            "Close": closes,
            "Volume": np.full(120, 500_000),
        }, index=dates)
        sweep = VectorizedStrategySweeper(hist, ticker="TEST.NS").sweep_raschke_holy_grail()
        self.assertIn("half_kelly_pct", sweep["best_parameters"])


if __name__ == "__main__":
    unittest.main()

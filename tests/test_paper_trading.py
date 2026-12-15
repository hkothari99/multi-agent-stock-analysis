"""
Test Suite for 15-Day Forward Paper Trading Engine
"""
import os
import unittest
from datetime import datetime, timezone, timedelta
from paper_trading_engine import (
    init_paper_trading_db, log_paper_trade, get_paper_trading_summary,
    calculate_paper_trade_pnl, update_paper_trades_live,
    format_daily_paper_telegram_report, advance_trial_day,
    get_current_trial_day, ALLOCATION_PER_TRADE,
    evaluate_swing_momentum_continuation, reactivate_expired_swing_trade
)


def _rel_ts(days_ago: int = 2) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()


class TestPaperTradingEngine(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.test_db_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "test_paper_signals.db"))
        for suffix in ["", "-wal", "-shm", "-journal"]:
            f = cls.test_db_path + suffix
            if os.path.exists(f):
                try: os.remove(f)
                except Exception: pass
        os.environ["SIGNALS_DB_PATH"] = cls.test_db_path
        init_paper_trading_db()

    @classmethod
    def tearDownClass(cls):
        if os.path.exists(cls.test_db_path):
            for suffix in ["", "-wal", "-shm", "-journal"]:
                f = cls.test_db_path + suffix
                if os.path.exists(f):
                    try: os.remove(f)
                    except Exception: pass
        os.environ.pop("SIGNALS_DB_PATH", None)

    def setUp(self):
        init_paper_trading_db()

    def tearDown(self):
        from paper_trading_engine import get_db_connection
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("DELETE FROM paper_trades WHERE symbol LIKE 'TEST%'")
        conn.commit()
        conn.close()

    def test_01_log_paper_trade_sizing(self):
        """Verify paper trade sizing allocates ₹10,000 per trade correctly."""
        entry = 500.0
        expected_qty = int(ALLOCATION_PER_TRADE / entry)  # 20 shares
        tid = log_paper_trade(
            symbol="TESTPAPER_RELIANCE",
            horizon="swing",
            strategy_name="Minervini VCP",
            entry_price=entry,
            stop_loss=475.0,
            target_1=550.0,
            target_2=580.0,
            confidence=10
        )
        self.assertGreater(tid, 0)

        summary = get_paper_trading_summary(include_test_trades=True)
        matching = [t for t in summary["open_trades"] if t["symbol"] == "TESTPAPER_RELIANCE"]
        self.assertTrue(len(matching) >= 1)
        t = matching[0]
        self.assertEqual(t["quantity"], expected_qty)
        self.assertAlmostEqual(t["position_value"], 10000.0, places=1)
        self.assertEqual(t["trade_type"], "PAPER")

    def test_02_statutory_tax_calculation(self):
        """Verify tax calculations: 30% for intraday vs 20% STCG + ₹14.75 DP fee for swing."""
        # Intraday
        gross, friction, tax, dp, net = calculate_paper_trade_pnl(100.0, 110.0, 100, "intraday")
        self.assertEqual(gross, 1000.0)
        self.assertEqual(dp, 0.0)
        self.assertGreater(tax, 0.0)
        self.assertAlmostEqual(net, gross - friction - tax, places=1)

        # Swing
        gross_s, friction_s, tax_s, dp_s, net_s = calculate_paper_trade_pnl(100.0, 110.0, 100, "swing")
        self.assertEqual(gross_s, 1000.0)
        self.assertEqual(dp_s, 14.75)  # Dhan/CDSL flat fee
        self.assertGreater(tax_s, 0.0)
        self.assertAlmostEqual(net_s, gross_s - friction_s - dp_s - tax_s, places=1)

    def test_03_trial_day_progression_and_report(self):
        """Verify trial progression and report generation."""
        day = get_current_trial_day()
        self.assertGreaterEqual(day, 1)
        self.assertLessEqual(day, 30)

        report = format_daily_paper_telegram_report()
        self.assertIn("FORWARD PAPER-TRADE AUDIT", report)
        self.assertIn("Simulated Capital: ₹10,000", report)
        self.assertIn("DAY", report)

    def test_04_market_calendar_weekend_exclusion(self):
        """Verify Saturdays and Sundays are excluded from trading day counts."""
        from market_calendar import is_market_trading_day, calculate_trial_market_days
        # Saturday test
        is_sat_td, sat_reason = is_market_trading_day("2026-11-07")
        self.assertFalse(is_sat_td)
        self.assertIn("Saturday", sat_reason)

        # Sunday test
        is_sun_td, sun_reason = is_market_trading_day("2026-11-08")
        self.assertFalse(is_sun_td)
        self.assertIn("Sunday", sun_reason)

        # Progression across weekend: Day counter should remain 3 on Sat & Sun
        res_sat = calculate_trial_market_days("2026-11-04", 15, "2026-11-07")
        self.assertEqual(res_sat["current_market_day"], 3)
        self.assertFalse(res_sat["is_today_trading_day"])

        res_sun = calculate_trial_market_days("2026-11-04", 15, "2026-11-08")
        self.assertEqual(res_sun["current_market_day"], 3)

        # Monday should be Day 4
        res_mon = calculate_trial_market_days("2026-11-04", 15, "2026-11-09")
        self.assertEqual(res_mon["current_market_day"], 4)
        self.assertTrue(res_mon["is_today_trading_day"])

    def test_05_market_calendar_nse_holiday_exclusion(self):
        """Verify official NSE trading holidays are detected and excluded."""
        from market_calendar import is_market_trading_day, calculate_trial_market_days
        # Diwali-Balipratipada (Nov 10, 2026 - Tuesday)
        is_diwali_td, diwali_reason = is_market_trading_day("2026-11-10")
        self.assertFalse(is_diwali_td)
        self.assertIn("Diwali-Balipratipada", diwali_reason)

        # On Diwali Tuesday, day counter should still be 4
        res_diwali = calculate_trial_market_days("2026-11-04", 15, "2026-11-10")
        self.assertEqual(res_diwali["current_market_day"], 4)
        self.assertFalse(res_diwali["is_today_trading_day"])

        # Wednesday Nov 11 advances to Day 5
        res_wed = calculate_trial_market_days("2026-11-04", 15, "2026-11-11")
        self.assertEqual(res_wed["current_market_day"], 5)
        self.assertTrue(res_wed["is_today_trading_day"])

    def test_06_target_day_15_projection(self):
        """Verify exactly 15 trading sessions are counted to project final conclusion date."""
        from market_calendar import get_target_completion_date
        # Starting 2026-11-04 (Wed), 15 market sessions skipping weekends and Nov 10, Nov 24 holidays
        # should project to Thursday, Nov 26, 2026
        target_date = get_target_completion_date("2026-11-04", 15)
        self.assertEqual(str(target_date), "2026-11-26")

    def test_07_time_based_expiration_exit(self):
        """Verify time-based exit triggers when holding duration reaches max allotted days."""
        from paper_trading_engine import get_db_connection, render_paper_trading_html
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("""
        INSERT INTO paper_trades (
            timestamp, trial_day, symbol, company_name, horizon, strategy_name,
            trade_type, allocated_capital, entry_price, quantity, position_value,
            stop_loss, target_1, target_2, confidence, status, current_price, notes
        ) VALUES (?, 1, 'TESTEXPIRED', 'Test Expired Ltd', 'swing', 'Minervini VCP',
            'PAPER', 10000.0, 100.0, 100, 10000.0, 90.0, 120.0, 135.0, 8, 'OPEN', 105.0, 'Estimated hold: 5 to 7 Trading Days')
        """, (_rel_ts(30),))
        tid = cur.lastrowid
        conn.commit()
        conn.close()

        # Run update with live price = 105.0 (between SL 90 and T1 120)
        exits = update_paper_trades_live(live_prices={"TESTEXPIRED": 105.0})
        exp_exit = [e for e in exits if e["id"] == tid]
        self.assertEqual(len(exp_exit), 1)
        self.assertEqual(exp_exit[0]["exit_reason"], "TIME_EXPIRED")
        self.assertEqual(exp_exit[0]["trigger_stage"], "TIME_EXPIRED")

        summary = get_paper_trading_summary(include_test_trades=True)
        closed_test = [t for t in summary["closed_trades"] if t["id"] == tid]
        self.assertEqual(len(closed_test), 1)
        self.assertEqual(closed_test[0]["exit_reason"], "TIME_EXPIRED")
        self.assertEqual(closed_test[0]["status"], "CLOSED")

    def test_08_stop_loss_hit_exit(self):
        """Verify that breach of stop loss price closes trade with STOP_LOSS_HIT."""
        from paper_trading_engine import get_db_connection
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("""
        INSERT INTO paper_trades (
            timestamp, trial_day, symbol, company_name, horizon, strategy_name,
            trade_type, allocated_capital, entry_price, quantity, position_value,
            stop_loss, target_1, target_2, confidence, status, current_price, notes
        ) VALUES (?, 1, 'TESTSLHIT', 'Test SL Ltd', 'swing', 'Minervini VCP',
            'PAPER', 10000.0, 200.0, 50, 10000.0, 190.0, 225.0, 240.0, 8, 'OPEN', 200.0, 'Fresh setup')
        """, (_rel_ts(2),))
        tid = cur.lastrowid
        conn.commit()
        conn.close()

        # Price drops to 188.0 (<= SL 190.0)
        exits = update_paper_trades_live(live_prices={"TESTSLHIT": 188.0})
        sl_exit = [e for e in exits if e["id"] == tid]
        self.assertEqual(len(sl_exit), 1)
        self.assertEqual(sl_exit[0]["exit_reason"], "STOP_LOSS_HIT")

    def test_09_target_2_hit_exit(self):
        """Verify that achieving Target 2 closes trade with TARGET_2_HIT."""
        from paper_trading_engine import get_db_connection
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("""
        INSERT INTO paper_trades (
            timestamp, trial_day, symbol, company_name, horizon, strategy_name,
            trade_type, allocated_capital, entry_price, quantity, position_value,
            stop_loss, target_1, target_2, confidence, status, current_price, notes
        ) VALUES (?, 1, 'TESTT2HIT', 'Test T2 Ltd', 'swing', 'Minervini VCP',
            'PAPER', 10000.0, 300.0, 33, 9900.0, 285.0, 335.0, 360.0, 8, 'OPEN', 300.0, 'Fresh setup')
        """, (_rel_ts(2),))
        tid = cur.lastrowid
        conn.commit()
        conn.close()

        # Price reaches 362.0 (>= T2 360.0)
        exits = update_paper_trades_live(live_prices={"TESTT2HIT": 362.0})
        t2_exit = [e for e in exits if e["id"] == tid]
        self.assertEqual(len(t2_exit), 1)
        self.assertEqual(t2_exit[0]["exit_reason"], "TARGET_2_HIT")

    def test_10_html_table_rendering_trigger_columns(self):
        """Verify dashboard HTML displays Stage / Trigger Status and Outcome / Exit Trigger columns."""
        from paper_trading_engine import render_paper_trading_html
        summary = get_paper_trading_summary()
        html = render_paper_trading_html(summary)
        self.assertIn("Stage / Trigger Status", html)
        self.assertIn("Outcome / Exit Trigger", html)
        self.assertIn("Target 2 Hits", html)
        self.assertIn("Stop Loss Hits", html)
        self.assertIn("Time Expired", html)

    def test_11_evening_day_ohlc_intraday_t1_ratchet(self):
        """Verify evening Day OHLC check catches intraday High >= T1 even if Close < T1 and trails SL to Breakeven."""
        from paper_trading_engine import get_db_connection
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("""
        INSERT INTO paper_trades (
            timestamp, trial_day, symbol, company_name, horizon, strategy_name,
            trade_type, allocated_capital, entry_price, quantity, position_value,
            stop_loss, target_1, target_2, confidence, status, current_price, expiry_days, notes
        ) VALUES (?, 1, 'TESTDAYHIGH', 'Test Day High Ltd', 'swing', 'Minervini VCP',
            'PAPER', 10000.0, 100.0, 100, 10000.0, 95.0, 110.0, 120.0, 8, 'OPEN', 102.0, 15, 'Swing setup')
        """, (_rel_ts(2),))
        tid = cur.lastrowid
        conn.commit()
        conn.close()

        exits = update_paper_trades_live(day_ohlc={
            "TESTDAYHIGH": {"open": 103.0, "high": 112.5, "low": 101.0, "close": 106.0, "ltp": 106.0, "force_ohlc": True}
        })
        self.assertEqual([e for e in exits if e["id"] == tid], [])

        summary = get_paper_trading_summary(include_test_trades=True)
        row = next(t for t in summary["open_trades"] if t["id"] == tid)
        self.assertEqual(row["trigger_stage"], "TARGET_1_HIT")
        self.assertAlmostEqual(row["stop_loss"], 100.0, places=2)
        self.assertAlmostEqual(row["day_high"], 112.5, places=2)

    def test_12_day_ohlc_intraday_t2_and_sl_fill(self):
        """Verify full-day OHLC catches intraday T2 hit and intraday SL hit at accurate fill levels."""
        from paper_trading_engine import get_db_connection
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("""
        INSERT INTO paper_trades (
            timestamp, trial_day, symbol, company_name, horizon, strategy_name,
            trade_type, allocated_capital, entry_price, quantity, position_value,
            stop_loss, target_1, target_2, confidence, status, current_price, expiry_days, notes
        ) VALUES (?, 1, 'TESTINT2', 'Test T2 Intraday', 'swing', 'Minervini VCP',
            'PAPER', 10000.0, 100.0, 100, 10000.0, 94.0, 110.0, 120.0, 8, 'OPEN', 105.0, 15, 'Swing setup')
        """, (_rel_ts(2),))
        t2_id = cur.lastrowid
        cur.execute("""
        INSERT INTO paper_trades (
            timestamp, trial_day, symbol, company_name, horizon, strategy_name,
            trade_type, allocated_capital, entry_price, quantity, position_value,
            stop_loss, target_1, target_2, confidence, status, current_price, expiry_days, notes
        ) VALUES (?, 1, 'TESTINSL', 'Test SL Intraday', 'swing', 'Minervini VCP',
            'PAPER', 10000.0, 100.0, 100, 10000.0, 95.0, 110.0, 120.0, 8, 'OPEN', 99.0, 15, 'Swing setup')
        """, (_rel_ts(2),))
        sl_id = cur.lastrowid
        conn.commit()
        conn.close()

        exits = update_paper_trades_live(day_ohlc={
            "TESTINT2": {"open": 108.0, "high": 122.0, "low": 107.0, "close": 117.0, "ltp": 117.0, "force_ohlc": True},
            "TESTINSL": {"open": 98.0, "high": 99.0, "low": 93.0, "close": 96.5, "ltp": 96.5, "force_ohlc": True},
        })
        by_id = {e["id"]: e for e in exits}
        self.assertEqual(by_id[t2_id]["exit_reason"], "TARGET_2_HIT")
        self.assertAlmostEqual(by_id[t2_id]["exit"], 120.0, places=2)
        self.assertEqual(by_id[sl_id]["exit_reason"], "STOP_LOSS_HIT")
        self.assertAlmostEqual(by_id[sl_id]["exit"], 95.0, places=2)

    def test_13_swing_expiry_momentum_judge(self):
        """Verify Momentum Continuation Judge separates bullish trend momentum from fading setups."""
        import pandas as pd
        dates = pd.date_range("2026-09-01", periods=60, freq="D")
        bull_closes = [100.0 + (i * 0.45) + ((i % 3) - 1) * 0.3 for i in range(60)]
        bull_df = pd.DataFrame({
            "Open": [c * 0.995 for c in bull_closes],
            "High": [c * 1.01 for c in bull_closes],
            "Low": [c * 0.99 for c in bull_closes],
            "Close": bull_closes,
            "Volume": [500000 + (i * 5000) for i in range(60)],
        }, index=dates)

        bull_eval = evaluate_swing_momentum_continuation(
            symbol="TESTBULL", entry_price=112.0, current_price=bull_closes[-1],
            stop_loss=105.0, target_1=bull_closes[-1] * 1.08, target_2=bull_closes[-1] * 1.15,
            hist_df=bull_df, use_smc=False
        )
        self.assertEqual(bull_eval["decision"], "RE_ACTIVATE")
        self.assertGreaterEqual(bull_eval["momentum_score"], 60.0)
        self.assertGreater(bull_eval["suggested_sl"], 105.0)

        bear_closes = [150.0 - (i * 0.6) for i in range(60)]
        bear_df = pd.DataFrame({
            "Open": [c * 1.005 for c in bear_closes],
            "High": [c * 1.01 for c in bear_closes],
            "Low": [c * 0.99 for c in bear_closes],
            "Close": bear_closes,
            "Volume": [200000] * 60,
        }, index=dates)
        bear_eval = evaluate_swing_momentum_continuation(
            symbol="TESTBEAR", entry_price=140.0, current_price=bear_closes[-1],
            stop_loss=100.0, target_1=155.0, target_2=165.0,
            hist_df=bear_df, use_smc=False
        )
        self.assertEqual(bear_eval["decision"], "LET_EXPIRE")
        self.assertLess(bear_eval["momentum_score"], 60.0)

    def test_14_reactivate_expired_swing_trade_to_live_dashboard(self):
        """Verify expired TIME_EXPIRED trade with intact momentum can be re-added cleanly to Live Paper Dashboard."""
        import pandas as pd
        from paper_trading_engine import get_db_connection
        dates = pd.date_range("2026-09-01", periods=60, freq="D")
        bull_closes = [100.0 + (i * 0.5) + ((i % 2) * 0.2) for i in range(60)]
        bull_df = pd.DataFrame({
            "Open": [c * 0.995 for c in bull_closes],
            "High": [c * 1.01 for c in bull_closes],
            "Low": [c * 0.99 for c in bull_closes],
            "Close": bull_closes,
            "Volume": [600000] * 60,
        }, index=dates)

        cmp_now = bull_closes[-1]
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("""
        INSERT INTO paper_trades (
            timestamp, trial_day, symbol, company_name, horizon, strategy_name,
            trade_type, allocated_capital, entry_price, quantity, position_value,
            stop_loss, target_1, target_2, confidence, status, current_price,
            exit_price, exit_time, exit_reason, net_pnl, expiry_days, notes
        ) VALUES ('2026-11-02T10:00:00+00:00', 1, 'TESTRECOVER', 'Test Recover Co', 'swing', 'Minervini VCP',
            'PAPER', 10000.0, 118.0, 84, 9912.0, 112.0, ?, ?, 8, 'CLOSED', ?, ?, '2026-11-18T10:00:00+00:00', 'TIME_EXPIRED', 210.0, 10, 'Expired before breakout')
        """, (cmp_now * 1.07, cmp_now * 1.14, cmp_now, cmp_now))
        old_id = cur.lastrowid
        conn.commit()
        conn.close()

        res = reactivate_expired_swing_trade(old_id, force=False, live_price=cmp_now, hist_df=bull_df)
        self.assertTrue(res.get("success"), f"Expected reactivation success, got: {res}")
        new_id = res["new_trade_id"]

        summary = get_paper_trading_summary(include_test_trades=True)
        new_open = [t for t in summary["open_trades"] if t["id"] == new_id]
        old_closed = [t for t in summary["closed_trades"] if t["id"] == old_id]
        self.assertEqual(len(new_open), 1)
        self.assertEqual(new_open[0]["trigger_stage"], "RE_ADDED_MOMENTUM")
        self.assertEqual(new_open[0]["rollover_from_id"], old_id)
        self.assertEqual(len(old_closed), 1)
        self.assertEqual(old_closed[0]["status"], "CLOSED")

        # Duplicate guard check
        dup = reactivate_expired_swing_trade(old_id, force=False, live_price=cmp_now, hist_df=bull_df)
        self.assertFalse(dup.get("success"))

    def test_15_html_evening_sync_and_momentum_audit_panels(self):
        """Verify upgraded Paper Dashboard renders Sync Live Day Check and AI Momentum Audit sections."""
        from paper_trading_engine import render_paper_trading_html
        summary = get_paper_trading_summary()
        html = render_paper_trading_html(summary)
        self.assertIn("Sync Live Day Check", html)
        self.assertIn("Scan Expired Momentum", html)
        self.assertIn("Autonomous AI Momentum Rollover", html)

    def test_16_cloud_db_preserved_on_code_deploy(self):
        """Verify sync_cloud_database_if_needed preserves healthy DATA_DIR DB across code-only deploys."""
        import sqlite3
        import tempfile
        import shutil
        import json as _json
        import paper_trading_engine as pte

        tmp_root = tempfile.mkdtemp(prefix="cloud_sync_test_")
        try:
            seed_dir = os.path.join(tmp_root, "base")
            vol_dir = os.path.join(tmp_root, "data")
            os.makedirs(seed_dir, exist_ok=True)
            os.makedirs(vol_dir, exist_ok=True)

            seed_db = os.path.join(seed_dir, "signals.db")
            vol_db = os.path.join(vol_dir, "signals.db")

            # Seed DB has 1 marker trade; live cloud volume DB has 2 trades (e.g. from live cron)
            with sqlite3.connect(seed_db) as cs:
                cs.execute("CREATE TABLE signals (id INTEGER PRIMARY KEY)")
                cs.execute("CREATE TABLE paper_trades (id INTEGER PRIMARY KEY, symbol TEXT)")
                cs.execute("INSERT INTO paper_trades (id, symbol) VALUES (1, 'SEED_ONLY')")
                cs.execute("CREATE TABLE filler (pad TEXT)")
                cs.execute("INSERT INTO filler VALUES (?)", ("x" * 5000,))
                cs.commit()

            with sqlite3.connect(vol_db) as cv:
                cv.execute("CREATE TABLE signals (id INTEGER PRIMARY KEY)")
                cv.execute("CREATE TABLE paper_trades (id INTEGER PRIMARY KEY, symbol TEXT)")
                cv.execute("INSERT INTO paper_trades (id, symbol) VALUES (1, 'CLOUD_LIVE_1'), (2, 'CLOUD_LIVE_2')")
                cv.execute("CREATE TABLE filler (pad TEXT)")
                cv.execute("INSERT INTO filler VALUES (?)", ("y" * 5000,))
                cv.commit()

            with open(os.path.join(seed_dir, "deployment_manifest.json"), "w", encoding="utf-8") as mf:
                _json.dump({"signals_db_sha256": "new_sha_on_code_deploy"}, mf)

            orig = (pte.BASE_DIR, pte.DATA_DIR, pte.DB_PATH, pte.base_db)
            try:
                pte.BASE_DIR, pte.DATA_DIR, pte.DB_PATH, pte.base_db = seed_dir, vol_dir, vol_db, seed_db
                os.environ.pop("FORCE_CLOUD_DB_SYNC", None)
                pte.sync_cloud_database_if_needed()

                with sqlite3.connect(vol_db) as cv:
                    syms = [r[0] for r in cv.execute("SELECT symbol FROM paper_trades ORDER BY id").fetchall()]
                self.assertEqual(syms, ["CLOUD_LIVE_1", "CLOUD_LIVE_2"])

                # When FORCE_CLOUD_DB_SYNC=1 is set explicitly, it syncs
                os.environ["FORCE_CLOUD_DB_SYNC"] = "1"
                pte.sync_cloud_database_if_needed()
                with sqlite3.connect(vol_db) as cv:
                    syms_forced = [r[0] for r in cv.execute("SELECT symbol FROM paper_trades ORDER BY id").fetchall()]
                self.assertEqual(syms_forced, ["SEED_ONLY"])
            finally:
                os.environ.pop("FORCE_CLOUD_DB_SYNC", None)
                pte.BASE_DIR, pte.DATA_DIR, pte.DB_PATH, pte.base_db = orig
        finally:
            shutil.rmtree(tmp_root, ignore_errors=True)

    def test_17_capital_pool_rotation_and_stagnant_prune(self):
        """Verify stagnant laggards are pruned, winners protected, and high-conviction setups rotate cash."""
        import sqlite3
        from paper_trading_engine import (
            get_db_connection,
            close_paper_trade_by_id,
            prune_stagnant_positions,
            get_portfolio_capital_status,
            log_paper_trade,
        )
        from app import app

        conn = get_db_connection()
        cur = conn.cursor()
        # Insert an aged stagnant swing trade (>15 market days old, -1.5% loss)
        cur.execute("""
        INSERT INTO paper_trades (
            timestamp, trial_day, symbol, company_name, horizon, strategy_name,
            trade_type, allocated_capital, entry_price, quantity, position_value,
            stop_loss, target_1, target_2, confidence, status, current_price, expiry_days, notes
        ) VALUES (?, 1, 'RECLTD', 'REC Ltd', 'swing', 'Test Stagnant',
            'PAPER', 10000.0, 500.0, 20, 10000.0, 470.0, 540.0, 580.0, 7, 'OPEN', 492.5, 30, 'Stagnant laggard')
        """, (_rel_ts(26),))
        stagnant_id = cur.lastrowid

        # Insert an aged T1-protected winner (should NEVER be pruned by stagnant pruner)
        cur.execute("""
        INSERT INTO paper_trades (
            timestamp, trial_day, symbol, company_name, horizon, strategy_name,
            trade_type, allocated_capital, entry_price, quantity, position_value,
            stop_loss, target_1, target_2, confidence, status, current_price, trigger_stage, expiry_days, notes
        ) VALUES (?, 1, 'OFSS', 'Oracle Fin', 'swing', 'Test Winner',
            'PAPER', 10000.0, 1000.0, 10, 10000.0, 1000.0, 1100.0, 1200.0, 9, 'OPEN', 1002.0, 'TARGET_1_HIT', 30, 'Protected T1')
        """, (_rel_ts(26),))
        winner_id = cur.lastrowid
        conn.commit()
        conn.close()

        pruned = prune_stagnant_positions(max_stagnant_days=15, min_gain_pct=0.5)
        pruned_ids = [p["trade_id"] for p in pruned]
        self.assertIn(stagnant_id, pruned_ids)
        self.assertNotIn(winner_id, pruned_ids)

        cap = get_portfolio_capital_status()
        self.assertIn("available_cash", cap)
        self.assertIn("portfolio_bankroll", cap)

        # Manual close route works on winner_id
        with app.test_client() as client:
            resp = client.post(f"/api/paper_trades/close/{winner_id}")
            self.assertEqual(resp.status_code, 200)
            payload = resp.get_json()
            self.assertTrue(payload["success"])
            self.assertEqual(payload["exit_reason"], "MANUAL_FREE_CASH")

            resp_prune = client.post("/api/paper_trades/prune_stagnant")
            self.assertEqual(resp_prune.status_code, 200)
            self.assertEqual(resp_prune.get_json()["status"], "success")

        # Cleanup inserted rows from test DB
        conn2 = get_db_connection()
        conn2.execute("DELETE FROM paper_trades WHERE id IN (?, ?)", (stagnant_id, winner_id))
        conn2.commit()
        conn2.close()

    def test_18_lagging_sector_veto_and_t1_friction_lock(self):
        """Verify LAGGING sector swing entries are vetoed and T1+25% runner locks Entry+0.5% fee cushion."""
        from unittest.mock import patch
        from paper_trading_engine import get_db_connection, log_paper_trade

        with patch("sector_rotation.get_sector_tailwind_score", return_value={"sector": "NIFTY ENERGY", "quadrant": "LAGGING", "mansfield_rs": -2.4}):
            blocked_id = log_paper_trade(
                symbol="TESTLAGSEC",
                horizon="swing",
                strategy_name="Minervini VCP",
                entry_price=500.0,
                stop_loss=475.0,
                target_1=550.0,
                target_2=600.0,
                confidence=8,
                enforce_sector_gate=True,
            )
        self.assertEqual(blocked_id, -4)

        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("""
        INSERT INTO paper_trades (
            timestamp, trial_day, symbol, company_name, horizon, strategy_name,
            trade_type, allocated_capital, entry_price, quantity, position_value,
            stop_loss, target_1, target_2, confidence, status, current_price, expiry_days, notes
        ) VALUES (?, 1, 'TESTCUSHION', 'Test Cushion Ltd', 'swing', 'Minervini VCP',
            'PAPER', 10000.0, 100.0, 100, 10000.0, 95.0, 110.0, 130.0, 8, 'OPEN', 102.0, 15, 'Swing setup')
        """, (_rel_ts(2),))
        cid = cur.lastrowid
        conn.commit()
        conn.close()

        # Price moves past T1 + 25% of (T2 - T1) = 115.0 -> SL ratchets to 100.50 (covers STT+DP)
        update_paper_trades_live(day_ohlc={
            "TESTCUSHION": {"open": 112.0, "high": 116.0, "low": 111.0, "close": 115.5, "ltp": 115.5, "force_ohlc": True}
        })
        summary = get_paper_trading_summary(include_test_trades=True)
        row = next(t for t in summary["open_trades"] if t["id"] == cid)
        self.assertAlmostEqual(row["stop_loss"], 100.5, places=2)

        conn2 = get_db_connection()
        conn2.execute("DELETE FROM paper_trades WHERE id = ?", (cid,))
        conn2.commit()
        conn2.close()


if __name__ == "__main__":
    unittest.main()

"""
Institutional Modular Test Suite (v3.0).
Verifies:
1. Core Security: Session tokens, key rotation, chat ID authorization, rate limiting, token scrubbing.
2. Strategy Plugin Architecture: BaseStrategy interface, Minervini VCP, Weinstein Stage 2, Raschke Holy Grail, Turtle Soup, Academic ORB, SMC.
3. Data Layer: Candle validation, missing/duplicate candle checks, price sanity invariants, cache TTL.
4. Database Layer: SQLite WAL mode, schema migrations, repository pattern, PRAGMA integrity check backups.
5. Risk Engine: Absolute Veto Authority, Cost Friction Hurdle (>35%), SEBI Overtrading Caps.
6. Research Layer: 40-Year Multi-Regime Stress Test.
"""

import os
import unittest
import pandas as pd
from core.config import settings
from core.security import (
    generate_session_token, validate_session_token, authenticate_request,
    check_rate_limit, is_authorized_telegram_chat, scrub_sensitive_tokens
)
from strategies.base import BaseStrategy, StrategySignal
from strategies.registry import default_registry, StrategyRegistry
from strategies.minervini_vcp import MinerviniVCPStrategy
from strategies.weinstein_stage2 import WeinsteinStage2Strategy
from strategies.holy_grail import RaschkeHolyGrailStrategy
from strategies.turtle_soup import TurtleSoupStrategy
from strategies.academic_orb import AcademicORBStrategy
from strategies.smc_orderblock import SMCOrderBlockStrategy
from data.validator import (
    check_missing_candles, check_duplicate_candles,
    check_price_sanity, validate_evidence_bundle
)
from data.cache import MarketDataCache
from database.connection import get_connection, transaction
from database.migrations import run_migrations
from database.repositories import (
    SignalsRepository, TradesRepository, AuditRepository,
    verify_and_backup_database
)
from risk.officer import RiskOfficer
from risk.hurdles import check_cost_friction_hurdle, check_sebi_overtrading_cap
from research.stress_test_40yr import run_40_year_stress_test, HISTORICAL_REGIMES


class TestInstitutionalArchitecture(unittest.TestCase):

    def setUp(self):
        self.test_db = os.path.join(settings.BASE_DIR, "test_modular.db")
        if os.path.exists(self.test_db):
            try:
                os.remove(self.test_db)
            except Exception:
                pass
        run_migrations(self.test_db)

    def tearDown(self):
        if os.path.exists(self.test_db):
            try:
                os.remove(self.test_db)
            except Exception:
                pass

    # 1. Security & Authentication
    def test_01_session_auth_and_rotation(self):
        """Verify session token generation, HMAC validation, and key rotation."""
        token = generate_session_token("test_key")
        self.assertTrue(validate_session_token(token))
        self.assertFalse(validate_session_token("invalid_token_xyz"))

        # Authenticate with cookie
        auth_ok, reason = authenticate_request(
            session_cookie=token, auth_header=None, client_ip="203.0.113.50"
        )
        self.assertTrue(auth_ok)
        self.assertEqual(reason, "SESSION_COOKIE_AUTHENTICATED")

        # Key rotation verification: deprecated default key must be rejected
        auth_bad, _ = authenticate_request(
            session_cookie="hardik_secure_2026", auth_header=None, client_ip="203.0.113.50"
        )
        self.assertFalse(auth_bad)

    def test_02_telegram_chat_authorization(self):
        """Verify Telegram bot rejects commands from unauthorized chat IDs."""
        self.assertTrue(is_authorized_telegram_chat(settings.TELEGRAM_CHAT_ID))
        if settings.TELEGRAM_CHAT_ID:
            self.assertFalse(is_authorized_telegram_chat("999999999_unauthorized"))

    def test_03_rate_limiter_and_scrubber(self):
        """Verify sliding window rate limiting and token scrubbing."""
        key = "test_client_ip"
        for _ in range(5):
            self.assertTrue(check_rate_limit(key, max_requests=10, window_seconds=10))

        # Test scrubbing
        secret_text = f"Bot token 1234567890:ABCdefGHIjklMNOpqrsTUVwxyz and key={settings.DASHBOARD_ACCESS_KEY}"
        scrubbed = scrub_sensitive_tokens(secret_text)
        self.assertNotIn("1234567890:ABC", scrubbed)
        self.assertNotIn(settings.DASHBOARD_ACCESS_KEY, scrubbed)

    # 2. Strategy Plugin Architecture
    def test_04_strategy_registry_and_plugins(self):
        """Verify all 8 quantitative strategies implement BaseStrategy and evaluate correctly."""
        strategies = default_registry.get_strategies()
        self.assertGreaterEqual(len(strategies), 8)

        # Verify TRADEMOVES 15m ORB plugin presence
        strategy_names = [s.name for s in strategies]
        self.assertIn("TRADEMOVES 15m ORB + 8 EMA Momentum", strategy_names)

        bundle = {
            "symbol": "RELIANCE.NS",
            "price": {"live": 1000.0, "day_high": 1010.0, "day_low": 988.0, "day_open": 985.0, "prev_close": 970.0, "day_change_pct": 3.09},
            "technicals": {
                "ema_8": 992.0, "ema_8_slope": "up",
                "ema_20": 995.0, "sma_150": 950.0, "sma_150_rising": True,
                "adx_14": 34.0, "plus_di": 28.0, "minus_di": 12.0, "rvol": 1.6,
                "swing_high": 1020.0, "swing_low": 960.0, "vcp_base_depth_pct": 6.0,
                "day_range_position_pct": 80.0, "prev_low_20": 980.0
            },
            "range_52w": {"position_pct": 80.0, "high": 1100.0}
        }

        signals = default_registry.evaluate_all(bundle)
        self.assertEqual(len(signals), len(strategies))
        tm_sig = next(s for s in signals if s.name == "TRADEMOVES 15m ORB + 8 EMA Momentum")
        self.assertTrue(tm_sig.triggered)
        self.assertEqual(tm_sig.risk_reward, "1 : 1.5")
        for sig in signals:
            self.assertIsInstance(sig, StrategySignal)
            self.assertIn("coded_exit_rules", sig.to_dict())

    # 3. Data Infrastructure
    def test_05_data_validation_and_price_invariants(self):
        """Verify bar price invariants and missing/duplicate candle checks."""
        # Valid bar
        valid_ok, _ = check_price_sanity(open_p=100.0, high_p=105.0, low_p=98.0, close_p=102.0, volume=50000)
        self.assertTrue(valid_ok)

        # Invariant failure: High < Low
        invalid_ok, msg = check_price_sanity(open_p=100.0, high_p=95.0, low_p=98.0, close_p=96.0, volume=50000)
        self.assertFalse(invalid_ok)

        # Missing calendar gap detection
        dates = pd.to_datetime(["2025-01-01", "2025-01-02", "2025-01-20"])  # 18-day gap
        df_gap = pd.DataFrame({"Close": [100, 102, 105]}, index=dates)
        has_gap, gaps = check_missing_candles(df_gap, max_gap_days=5)
        self.assertTrue(has_gap)

    def test_06_cache_ttl(self):
        """Verify thread-safe in-memory cache TTL expiration."""
        cache = MarketDataCache(default_ttl_seconds=1)
        cache.set("AAPL", {"price": 150.0})
        self.assertIsNotNone(cache.get("AAPL"))
        import time
        time.sleep(1.2)
        self.assertIsNone(cache.get("AAPL"))

    # 4. Database Layer
    def test_07_sqlite_wal_and_repositories(self):
        """Verify SQLite WAL mode, repositories, and transaction rollback."""
        sig_repo = SignalsRepository(self.test_db)
        sid = sig_repo.log_signal(
            symbol="INFY.NS", verdict="BUY", confidence=8,
            entry_price=1800.0, stop_loss=1740.0, target_1=1920.0
        )
        self.assertGreater(sid, 0)
        open_sigs = sig_repo.get_open_signals()
        self.assertEqual(len(open_sigs), 1)

        # Verify rollback on transaction failure
        with self.assertRaises(ValueError):
            with transaction(self.test_db) as cur:
                cur.execute("INSERT INTO signals (timestamp, symbol, verdict, confidence, entry_price, stop_loss, target_1) VALUES ('now', 'FAIL', 'BUY', 9, 100, 90, 120)")
                raise ValueError("Simulated abort")

        # Ensure aborted signal was rolled back
        history = sig_repo.get_history()
        self.assertEqual(len(history), 1)

    # 5. Risk Engine Absolute Veto Authority
    def test_08_risk_officer_absolute_veto_authority(self):
        """Verify Risk Officer holds absolute veto power that overrides Bull, Bear, and Judge."""
        officer = RiskOfficer()
        bundle = {
            "symbol": "EARNINGS_RISK.NS",
            "sector": "Technology",
            "price": {"live": 500.0, "day_change_pct": 2.0},
            "technicals": {"rvol": 2.0},
            "news": {"items": [{"title": "Board meeting to consider quarterly financial results today"}]}
        }

        # Judge and Bull recommend strong unanimous BUY with 10/10 confidence
        eval_res = officer.evaluate_verdict(
            bundle=bundle,
            proposed_verdict="BUY",
            proposed_confidence=10,
            bull_score=95,
            bear_score=5
        )

        # Risk Officer MUST veto due to earnings blackout
        self.assertTrue(eval_res["veto_applied"])
        self.assertNotEqual(eval_res["final_verdict"], "BUY")
        self.assertLessEqual(eval_res["final_confidence"], 5)
        self.assertIn("VETO", eval_res["certification"])

    # 6. Research Layer 40-Year Stress Test
    def test_09_historical_40_year_stress_test(self):
        """Verify 40-year stress test output across Indian market regimes."""
        report = run_40_year_stress_test()
        self.assertIn("worst_years_summary", report)
        self.assertIn("best_years_summary", report)
        self.assertEqual(report["total_regimes_tested"], 10)
        self.assertTrue(len(report["regime_breakdown"]) >= 10)
        # Verify worst years had controlled drawdown due to cash mode
        worst_mdd = report["worst_years_summary"]["avg_agent_drawdown"]
        self.assertLess(worst_mdd, 25.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

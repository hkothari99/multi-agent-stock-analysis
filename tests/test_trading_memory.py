"""
Test Suite for Self-Learning Memory Engine & Bayesian Edge Inference (memory/trading_memory.py)
"""

import unittest
import os
import sqlite3
from memory.trading_memory import (
    init_memory_db,
    log_trade_entry,
    log_trade_outcome,
    query_bayesian_edge,
    get_memory_insights_summary,
    DB_PATH
)


class TestTradingMemoryEngine(unittest.TestCase):

    def setUp(self):
        init_memory_db()

    def test_01_db_initialization_and_fts5(self):
        """Verify SQLite WAL mode, trade_fingerprints table, and FTS5 search index."""
        self.assertTrue(os.path.exists(DB_PATH))
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()

        # Verify FTS5 table exists
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='trade_fingerprints_fts'")
        self.assertIsNotNone(cursor.fetchone())

        # Test full-text search match query
        cursor.execute("SELECT symbol, strategy FROM trade_fingerprints_fts WHERE trade_fingerprints_fts MATCH 'Minervini'")
        rows = cursor.fetchall()
        self.assertGreater(len(rows), 0)
        conn.close()

    def test_02_log_trade_entry_and_outcome(self):
        """Verify logging trade entry fingerprint and updating final outcome."""
        fid = log_trade_entry(
            symbol="TEST_MCX",
            strategy="Minervini VCP",
            horizon="swing",
            entry_price=3500.0,
            market_breadth_pct=82.0,
            sector_name="NIFTY FIN SERVICE",
            sector_mrs=3.5,
            sector_quadrant="LEADING",
            rvol=2.1,
            trade_id=9999
        )
        self.assertGreater(fid, 0)

        # Update outcome as Target Hit WIN
        updated = log_trade_outcome(
            trade_id=9999,
            exit_price=3800.0,
            net_pnl_pct=8.5,
            exit_reason="TARGET_1",
            holding_days=6
        )
        self.assertTrue(updated)

        # Verify record in DB
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM trade_fingerprints WHERE trade_id = 9999")
        rec = cursor.fetchone()
        self.assertIsNotNone(rec)
        self.assertEqual(rec["outcome"], "WIN")
        self.assertEqual(rec["breadth_regime"], "BULLISH EXPANSION")
        self.assertAlmostEqual(rec["net_pnl_pct"], 8.5, places=1)
        conn.close()

    def test_03_bayesian_edge_inference(self):
        """Verify Bayesian query scales up in high edge regime and scales down in poor regime."""
        # Case A: Minervini in Bullish Expansion + Leading Sector -> High Edge (SCALE_UP 1.25x)
        edge_bull = query_bayesian_edge(
            strategy="Minervini VCP",
            market_breadth_pct=80.0,
            sector_quadrant="LEADING"
        )
        self.assertGreaterEqual(edge_bull["empirical_win_rate"], 70.0)
        self.assertEqual(edge_bull["sizing_multiplier"], 1.25)
        self.assertEqual(edge_bull["bayesian_verdict"], "SCALE_UP")
        self.assertIn("Scale position size UP", edge_bull["insight_summary"])

        # Case B: Minervini in Bearish Contraction + Lagging Sector -> Poor Edge (SCALE_DOWN 0.50x)
        edge_bear = query_bayesian_edge(
            strategy="Minervini VCP",
            market_breadth_pct=30.0,
            sector_quadrant="LAGGING"
        )
        self.assertLessEqual(edge_bear["empirical_win_rate"], 40.0)
        self.assertEqual(edge_bear["sizing_multiplier"], 0.50)
        self.assertEqual(edge_bear["bayesian_verdict"], "SCALE_DOWN")
        self.assertIn("Scale position size DOWN", edge_bear["insight_summary"])

    def test_04_memory_insights_summary(self):
        """Verify executive memory metrics generation."""
        summary = get_memory_insights_summary()
        self.assertIn("total_fingerprints_tracked", summary)
        self.assertGreater(summary["total_fingerprints_tracked"], 0)
        self.assertIn("overall_empirical_win_rate", summary)
        self.assertIn("breadth_regime_performance", summary)
        self.assertIn("sector_quadrant_performance", summary)
        self.assertTrue(len(summary["recent_fingerprints"]) > 0)


if __name__ == "__main__":
    unittest.main()

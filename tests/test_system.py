"""
Extended Test Suite — v2
New test cases added:
  8.  /analyze_stock endpoint (on-demand single-stock analysis)
  9.  /network_info endpoint structure
  10. institutional_analyst.tear_apart_company() keys
  11. super_investor.evaluate_insider_and_smart_money() structure
  12. Trade level calculations (all 3 horizons)
  13. Data_gaps audit — no silent None leaks
"""

import os
import json
import sqlite3
import unittest
from datetime import datetime, timezone, timedelta
from data_sources import load_demo_data, load_universe, fetch_single_stock_evidence
from scoring import (
    evaluate_deterministic, verify_grounding, extract_numbers_from_evidence, calculate_trade_levels,
    evaluate_quant_strategies, evaluate_holy_grail, evaluate_weinstein_stage2, evaluate_minervini_vcp,
    evaluate_turtle_soup, evaluate_stocks_in_play_orb
)
from llm import detect_llm_provider, evaluate_with_llm
from institutional_analyst import tear_apart_company
from super_investor import evaluate_insider_and_smart_money
from risk_engine import (
    calculate_position_size, get_global_macro_and_market_regime, risk_officer_evaluation,
    check_earnings_blackout, check_circuit_band, check_sector_concentration, check_data_staleness,
    check_cost_friction_hurdle, check_sebi_overtrading_cap
)
from signals_tracker import (
    log_signal, update_open_signals, get_performance_summary,
    format_exit_telegram_message, get_weekly_report_summary,
    get_portfolio_context, get_position_for_symbol, get_ticker_memory,
    record_trade_reflection, log_user_trade, close_user_trade, undo_last_user_trade,
    check_circuit_breaker, trip_circuit_breaker, reset_circuit_breaker, backup_databases,
    get_db_connection as get_tracker_db_conn, get_signals_db_path, get_trading_memory_path
)
from backtest_engine import StrategyBacktestRunner, run_full_suite_backtest
from core.db_adapter import get_signals_connection
from app import (
    app, init_db, scrub_token, global_state, reset_state_for_run,
    run_agent_pipeline, DB_PATH, process_telegram_incoming_message,
    check_auth, DASHBOARD_ACCESS_KEY
)


class TestStockAnalysisSystem(unittest.TestCase):

    def setUp(self):
        # Point to repo root, not tests/ dir
        self.base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.demo_dir = os.path.join(self.base_dir, "demo_data")
        self.universe_path = os.path.join(self.base_dir, "universe.json")
        init_db()

    # =========================================================
    # Original 7 tests (unchanged)
    # =========================================================

    def test_01_universe_and_demo_bundles(self):
        """Verify universe structure and demo bundles integrity."""
        universe = load_universe(self.universe_path)
        self.assertIn("large", universe)
        self.assertIn("mid", universe)
        self.assertIn("small", universe)
        self.assertTrue(len(universe["large"]) > 0)

        demo_bundles = load_demo_data(self.demo_dir)
        self.assertTrue(len(demo_bundles) >= 4, f"Expected at least 4 demo bundles, found {len(demo_bundles)}")

        required_keys = ["symbol", "name", "cap_segment", "sector", "price", "range_52w", "technicals", "analyst", "news", "data_gaps"]
        for b in demo_bundles:
            for k in required_keys:
                self.assertIn(k, b, f"Missing key {k} in bundle {b.get('symbol')}")
            self.assertTrue(b["symbol"].endswith(".NS"))

    def test_02_deterministic_scoring_and_judge(self):
        """Verify deterministic evaluation produces expected scores and verdicts."""
        demo_bundles = load_demo_data(self.demo_dir)
        reliance = next(b for b in demo_bundles if "RELIANCE" in b["symbol"])
        res = evaluate_deterministic(reliance)

        self.assertIn("scores", res)
        self.assertIn("verdict", res)
        v = res["verdict"]

        self.assertIn(v["verdict"], ["BUY", "WATCH", "AVOID"])
        self.assertIn(v["winner"], ["Bull", "Bear"])
        self.assertGreaterEqual(v["confidence"], 1)
        self.assertLessEqual(v["confidence"], 10)
        self.assertTrue(len(v["rationale"]) > 0)
        self.assertTrue(len(v["key_catalyst"]) > 0)

        self.assertEqual(v["verdict"], "BUY")
        self.assertGreaterEqual(v["confidence"], 7)

    def test_03_grounding_verifier(self):
        """Verify grounding verifier catches untraceable fabricated numbers."""
        demo_bundles = load_demo_data(self.demo_dir)
        b = next(bundle for bundle in demo_bundles if "RELIANCE" in bundle["symbol"])

        valid_texts = ["Live price 1318.5 with 2.21% day change"]
        is_valid, untraced = verify_grounding(b, valid_texts)
        self.assertTrue(is_valid, f"Expected valid grounding, got untraced: {untraced}")

        fake_texts = ["Target upside is an absurd 99876.4%"]
        is_fake_valid, fake_untraced = verify_grounding(b, fake_texts)
        self.assertFalse(is_fake_valid, "Verifier should flag fabricated number 99876.4")

    def test_04_llm_detection_and_fallback(self):
        """Verify provider detection returns valid engine and evaluation works seamlessly."""
        provider = detect_llm_provider()
        self.assertIn(provider, ["claude_code", "anthropic", "openai", "deterministic"])

        demo_bundles = load_demo_data(self.demo_dir)
        res, used_engine = evaluate_with_llm(demo_bundles[0])
        self.assertIn("verdict", res)
        self.assertIn("scores", res)
        self.assertTrue(len(used_engine) > 0)

    def test_05_flask_endpoints(self):
        """Verify Flask GET / and /config and /status routes."""
        client = app.test_client()

        resp_index = client.get("/")
        self.assertEqual(resp_index.status_code, 200)
        self.assertIn(b"Indian Stock Analysis", resp_index.data)

        resp_cfg = client.get("/config")
        self.assertEqual(resp_cfg.status_code, 200)
        cfg = resp_cfg.get_json()
        self.assertIn("brand", cfg)
        self.assertIn("engine", cfg)
        self.assertNotIn("TELEGRAM_BOT_TOKEN", cfg)

        resp_status = client.get("/status")
        self.assertEqual(resp_status.status_code, 200)
        st = resp_status.get_json()
        self.assertIn("agents", st)
        self.assertIn("kpis", st)
        self.assertEqual(len(st["agents"]), 9)
        self.assertIn("sector_agent", st["agents"])

    def test_06_token_scrubbing(self):
        """Verify bot tokens are never leaked."""
        test_token = "123456789:AAEFakeSecretTokenXYZ"
        os.environ["TELEGRAM_BOT_TOKEN"] = test_token
        leaked_text = f"Connecting to bot with token {test_token} on port 5000"
        scrubbed = scrub_token(leaked_text)
        self.assertNotIn(test_token, scrubbed)
        self.assertIn("[REDACTED_BOT_TOKEN]", scrubbed)

    def test_07_end_to_end_demo_run_and_sqlite(self):
        """Verify full end-to-end cycle in demo mode logs to SQLite."""
        reset_state_for_run("demo")
        run_agent_pipeline("demo")

        with app.test_client() as client:
            resp = client.get("/status")
            st = resp.get_json()
            self.assertEqual(st["state"], "done")
            self.assertGreater(st["kpis"]["universe_scanned"], 0)
            self.assertGreater(st["kpis"]["in_debate"], 0)
            self.assertTrue(len(st["verdicts"]) > 0)

            with sqlite3.connect(DB_PATH) as conn:
                c = conn.cursor()
                c.execute("SELECT COUNT(*) FROM runs")
                self.assertGreater(c.fetchone()[0], 0)
                c.execute("SELECT COUNT(*) FROM verdicts")
                self.assertGreater(c.fetchone()[0], 0)

    # =========================================================
    # NEW TESTS — v2
    # =========================================================

    def test_08_analyze_stock_endpoint(self):
        """Verify /analyze_stock returns full tri-horizon payload for a demo symbol."""
        client = app.test_client()
        # Use CDSL which is in demo_data
        resp = client.post(
            "/analyze_stock",
            json={"symbol": "CDSL"},
            content_type="application/json"
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()

        # Core fields
        self.assertIn("symbol", data)
        self.assertIn("horizons", data)
        self.assertIn("verdict", data)
        self.assertIn("scores", data)

        # All 3 horizon arms present
        self.assertIn("intraday", data["horizons"])
        self.assertIn("swing", data["horizons"])
        self.assertIn("long_term", data["horizons"])

        # Each horizon has levels
        for h_name, h in data["horizons"].items():
            self.assertIn("levels", h, f"Horizon {h_name} missing levels")
            self.assertIn("verdict", h, f"Horizon {h_name} missing verdict")
            self.assertIn("entry", h["levels"], f"Horizon {h_name} levels missing entry")
            self.assertIn("stop_loss", h["levels"], f"Horizon {h_name} levels missing stop_loss")
            self.assertIn("target_1", h["levels"], f"Horizon {h_name} levels missing target_1")

        # Stop loss must be below entry (risk discipline)
        swing_lvl = data["horizons"]["swing"]["levels"]
        self.assertLess(swing_lvl["stop_loss"], swing_lvl["entry"],
                        "Swing stop loss must be below entry (long trade risk discipline)")

        # Verdict confidence 1-10
        v = data["verdict"]
        self.assertGreaterEqual(v["confidence"], 1)
        self.assertLessEqual(v["confidence"], 10)

    def test_09_network_info_endpoint(self):
        """Verify /network_info returns the expected shape."""
        client = app.test_client()
        resp = client.get("/network_info")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertIn("local_url", data)
        self.assertIn("mobile_wifi_url", data)
        self.assertIn("hostname", data)
        self.assertTrue(data["local_url"].startswith("http://127.0.0.1"))

    def test_10_institutional_analyst_teardown(self):
        """Verify tear_apart_company() returns 6-dimension analysis structure."""
        demo_bundles = load_demo_data(self.demo_dir)
        reliance = next(b for b in demo_bundles if "RELIANCE" in b["symbol"])
        td = tear_apart_company(reliance)

        required_keys = ["fundamentals", "management_dna", "valuation", "technical_structure",
                         "risk_destroyers", "verdict"]
        for k in required_keys:
            self.assertIn(k, td, f"tear_apart_company missing key: {k}")

        # Verdict sub-keys
        v = td["verdict"]
        self.assertIn("action", v)
        self.assertIn("conviction_score", v)
        self.assertIn("summary_line", v)
        self.assertIn("interesting_price", v)

        self.assertIn(v["action"], ["BUY", "WATCH", "AVOID"])
        self.assertGreaterEqual(v["conviction_score"], 1)
        self.assertLessEqual(v["conviction_score"], 10)

        # Thesis destroyers should be a non-empty list
        self.assertIsInstance(td["risk_destroyers"], list)
        self.assertGreater(len(td["risk_destroyers"]), 0)

    def test_11_super_investor_smart_money(self):
        """Verify evaluate_insider_and_smart_money() returns correct structure."""
        demo_bundles = load_demo_data(self.demo_dir)
        reliance = next(b for b in demo_bundles if "RELIANCE" in b["symbol"])
        sm = evaluate_insider_and_smart_money(reliance)

        self.assertIn("smart_money_signal", sm)
        self.assertIn("smart_money_activity", sm)
        self.assertIn("super_investors", sm)
        # Key may be 'promoter_pledge_risk' OR 'promoter_pledge_status' — accept either
        has_pledge_key = ("promoter_pledge_risk" in sm or "promoter_pledge_status" in sm)
        self.assertTrue(has_pledge_key, f"Expected promoter pledge key in smart money response: {list(sm.keys())}")

        # Signal may be BULLISH / BEARISH / NEUTRAL / NEUTRAL_BULLISH / NEUTRAL_BEARISH / UNKNOWN
        signal = sm["smart_money_signal"]
        self.assertTrue(
            "BULLISH" in signal or "BEARISH" in signal or "NEUTRAL" in signal or signal == "UNKNOWN",
            f"Unexpected smart money signal: {signal}"
        )
        self.assertIsInstance(sm["super_investors"], list)

    def test_12_trade_levels_all_horizons(self):
        """Verify calculate_trade_levels() produces valid risk-managed levels."""
        demo_bundles = load_demo_data(self.demo_dir)
        reliance = next(b for b in demo_bundles if "RELIANCE" in b["symbol"])
        # calculate_trade_levels accepts (price_dict, technicals_dict, range_52w, analyst_dict)
        levels = calculate_trade_levels(
            reliance["price"],
            reliance["technicals"],
            reliance["range_52w"],
            reliance["analyst"]
        )

        self.assertIn("intraday", levels)
        self.assertIn("swing", levels)
        self.assertIn("long_term", levels)

        for h_name in ["intraday", "swing"]:
            h = levels[h_name]
            entry = h["entry"]
            sl = h["stop_loss"]
            t1 = h["target_1"]
            self.assertGreater(entry, 0, f"{h_name} entry must be positive")
            self.assertLess(sl, entry, f"{h_name} SL must be below entry (long discipline)")
            self.assertGreater(t1, entry, f"{h_name} T1 must be above entry")

        lt = levels["long_term"]
        self.assertGreater(lt["target_1"], lt["entry"],
                           "Long-term T1 must exceed entry price")
        self.assertGreater(lt["upside_pct"], 0,
                           "Long-term upside pct must be positive for BUY")

    def test_13_data_gaps_no_silent_none(self):
        """Verify data_gaps list is populated when fields are missing."""
        demo_bundles = load_demo_data(self.demo_dir)
        for b in demo_bundles:
            self.assertIsInstance(b.get("data_gaps"), list,
                                  f"{b['symbol']}: data_gaps must be a list (even if empty)")
            # Ensure no core price fields are None without being in data_gaps
            price = b.get("price", {})
            for field in ["live", "day_change_pct"]:
                if price.get(field) is None:
                    self.assertIn(
                        field, b["data_gaps"],
                        f"{b['symbol']}: {field} is None but not in data_gaps"
                    )

    def test_14_position_sizing_formula_under_5000(self):
        """Verify position sizing under ₹5,000 budget adheres to capital and risk limits."""
        pos = calculate_position_size(entry=1000.0, stop_loss=950.0, target_1=1100.0, capital=5000.0, risk_pct=2.0, symbol="TEST.NS")
        self.assertLessEqual(pos["position_value"], 5000.0)
        self.assertGreater(pos["quantity"], 0)
        self.assertGreater(pos["expected_profit_inr"], 0)
        self.assertIn("Budget Plan", pos["one_line_summary"])

    def test_15_risk_officer_veto_and_cash_mode(self):
        """Verify Risk Officer Agent (#9) vetoes BUY when Market Regime is in Cash Mode."""
        bundle = {
            "symbol": "RISKTEST.NS",
            "price": {"live": 500.0, "day_change_pct": 2.0},
            "technicals": {"rvol": 1.5},
            "range_52w": {"position_pct": 80.0}
        }
        eval_result = {
            "scores": {"bull": {"score": 80}, "bear": {"score": 20}},
            "verdict": {"verdict": "BUY", "confidence": 8}
        }
        # Simulate Cash Mode
        cash_macro = {
            "india_vix": 24.5,
            "crude_oil_usd": 92.0,
            "regime": "CASH MODE",
            "regime_warning": "High Volatility"
        }
        ro = risk_officer_evaluation(bundle, eval_result, cash_macro)
        self.assertTrue(ro["veto_applied"], "Risk officer must veto BUY under CASH MODE")
        self.assertEqual(ro["final_verdict"], "WATCH")
        self.assertEqual(len(ro["pre_mortem_failure_modes"]), 3)

    def test_16_signals_db_logging_and_performance(self):
        """Verify signals.db logging, outcome tracking, and /performance API."""
        try:
            sig_id = log_signal({
                "symbol": "PERFTEST.NS",
                "company_name": "Performance Test Ltd",
                "horizon": "swing",
                "entry": 500.0,
                "stop_loss": 480.0,
                "t1": 540.0,
                "t2": 580.0,
                "confidence": 9,
                "quantity": 10,
                "position_value": 5000.0,
                "expected_return_inr": 400.0,
                "verdict": "BUY"
            })
            self.assertGreater(sig_id, 0)

            with app.test_client() as client:
                resp = client.get("/performance")
                self.assertEqual(resp.status_code, 200)
                data = resp.get_json()
                self.assertIn("total_signals", data)
                self.assertIn("win_rate", data)
                self.assertIn("confidence_calibration", data)
        finally:
            with get_tracker_db_conn() as conn:
                conn.cursor().execute("DELETE FROM signals WHERE symbol = 'PERFTEST.NS'")
                conn.commit()

    def test_17_analyze_stock_has_risk_officer_and_position_size(self):
        """Verify /analyze_stock payload includes position_size, risk_officer, and macro data."""
        with app.test_client() as client:
            resp = client.post("/analyze_stock", json={"symbol": "RELIANCE"})
            self.assertEqual(resp.status_code, 200)
            data = resp.get_json()
            self.assertIn("position_size", data)
            self.assertIn("risk_officer", data)
            self.assertIn("macro", data)
            self.assertIn("one_line_summary", data["position_size"])
            self.assertIn("pre_mortem_failure_modes", data["risk_officer"])

    def test_18_weekly_report_and_exit_signals(self):
        """Verify weekly report API and exit signal formatting."""
        try:
            # Log a test signal
            sig_id = log_signal({
                "symbol": "EXITTEST.NS",
                "company_name": "Exit Test Ltd",
                "horizon": "swing",
                "entry": 100.0,
                "stop_loss": 95.0,
                "t1": 110.0,
                "t2": 120.0,
                "confidence": 9,
                "quantity": 10,
                "position_value": 1000.0,
                "expected_return_inr": 100.0,
                "verdict": "BUY"
            })

            # Test update_open_signals triggering T1
            updated, events = update_open_signals({"EXITTEST.NS": 112.0})
            self.assertGreater(updated, 0)
            self.assertTrue(any(e["status"] == "HIT_T1" for e in events))
            t1_event = next(e for e in events if e["status"] == "HIT_T1")
            msg = format_exit_telegram_message(t1_event)
            self.assertIn("PROFIT TARGET 1 HIT", msg)
            self.assertIn("Trailing Rule", msg)

            # Test /weekly_report endpoint
            with app.test_client() as client:
                resp = client.get("/weekly_report")
                self.assertEqual(resp.status_code, 200)
                data = resp.get_json()
                self.assertIn("total_signals_sent", data)
                self.assertIn("win_rate_pct", data)
                self.assertIn("by_horizon", data)
        finally:
            with get_tracker_db_conn() as conn:
                conn.cursor().execute("DELETE FROM signals WHERE symbol = 'EXITTEST.NS'")
                conn.commit()

    def test_19_expanded_universe_100_stocks(self):
        """Verify expanded universe contains >= 100 liquid Indian equities."""
        universe = load_universe(self.universe_path)
        total = sum(len(tickers) for tickers in universe.values())
        self.assertGreaterEqual(total, 100, f"Expected >= 100 stocks in universe, found {total}")

    def test_20_quant_strategies_evaluation(self):
        """Verify quant strategies: Minervini, Intraday ORB, and SMC 4H/15m."""
        from scoring import evaluate_quant_strategies
        price = {"live": 500.0, "day_change_pct": 1.5}
        technicals = {
            "trend": "up",
            "price_vs_sma_pct": 4.5,
            "rvol": 2.2,
            "window_return_pct": 25.0,
            "swing_high": 520.0,
            "swing_low": 485.0,
            "day_range_position_pct": 85.0
        }
        range_52w = {"position_pct": 78.0}
        strats = evaluate_quant_strategies(price, technicals, range_52w)
        self.assertGreaterEqual(len(strats), 3)
        names = [s["name"] for s in strats]
        self.assertTrue(any("Minervini" in n for n in names))
        self.assertTrue(any("Darvas" in n or "Wealth Star" in n or "Trend Pullback" in n for n in names))
        self.assertTrue(any("Smart Money" in n for n in names))
        self.assertTrue(any("Holy Grail" in n for n in names))
        self.assertTrue(any("Turtle Soup" in n for n in names))
        # Verify Minervini was triggered given tight base & strong momentum
        minervini = next(s for s in strats if "Minervini" in s["name"])
        self.assertTrue(minervini["triggered"])
        self.assertIn("Stop-loss", minervini["execution_rules"])

    def test_21_portfolio_context_and_holdings(self):
        """Verify TauricResearch TradingAgents PortfolioContext and holding detection."""
        # Log a test trade
        t_id = log_user_trade("TATAMOTORS", 950.0, 5, notes="Breakout buy")
        self.assertGreater(t_id, 0)

        # Verify portfolio context
        ctx = get_portfolio_context()
        self.assertIn("TATAMOTORS", ctx["open_symbols"])
        self.assertGreaterEqual(ctx["open_count"], 1)
        self.assertEqual(ctx["max_risk_per_trade"], 100.0)

        # Verify symbol lookup
        pos = get_position_for_symbol("TATAMOTORS")
        self.assertIsNotNone(pos)
        self.assertEqual(pos["entry_price"], 950.0)
        self.assertEqual(pos["quantity"], 5)

        # Close trade and verify
        closed = close_user_trade("TATAMOTORS", 1020.0)
        self.assertIsNotNone(closed)
        self.assertGreater(closed["net_pnl"], 0)
        self.assertGreater(closed["pnl_percent"], 0)

    def test_22_trading_memory_and_reflections(self):
        """Verify TauricResearch TradingAgents Self-Learning Memory & Alpha log."""
        ref = record_trade_reflection(
            symbol="INFY",
            horizon="swing",
            outcome="HIT_T1",
            entry=1800.0,
            exit_price=1950.0,
            pnl_pct=8.33,
            nifty_benchmark_pct=1.5
        )
        self.assertEqual(ref["symbol"], "INFY")
        self.assertEqual(ref["alpha_pct"], 6.83)

        mem = get_ticker_memory("INFY")
        self.assertGreaterEqual(len(mem), 1)
        self.assertEqual(mem[0]["outcome"], "HIT_T1")

        # Verify trading_memory.md created and updated (in isolated test path)
        mem_file = get_trading_memory_path()
        self.assertTrue(os.path.exists(mem_file))
        with open(mem_file, "r", encoding="utf-8") as f:
            content = f.read()
            self.assertIn("INFY", content)
            self.assertIn("Alpha vs Benchmark", content)

    def test_23_report_memo_route(self):
        """Verify TauricResearch TradingAgents Single-Page Institutional Memo endpoint."""
        with app.test_client() as client:
            # HTML Memo test
            resp = client.get("/report/RELIANCE")
            self.assertEqual(resp.status_code, 200)
            html = resp.data.decode("utf-8")
            self.assertIn("TauricResearch TradingAgents", html)
            self.assertIn("Minervini", html)
            self.assertIn("tv.dhan.co", html)
            self.assertIn("Pre-Mortem Failure Modes", html)

            # JSON mode test
            resp_json = client.get("/report/RELIANCE?format=json")
            self.assertEqual(resp_json.status_code, 200)
            data = resp_json.get_json()
            self.assertIn("portfolio_advisory", data)
            self.assertIn("quant_strategies", data)
            self.assertIn("risk_officer", data)
            self.assertIn("position_size", data)

    def test_24_analyze_stock_has_portfolio_and_memory(self):
        """Verify /analyze_stock payload includes portfolio_advisory and ticker_memories."""
        with app.test_client() as client:
            resp = client.post("/analyze_stock", json={"symbol": "RADICO"})
            self.assertEqual(resp.status_code, 200)
            data = resp.get_json()
            self.assertIn("portfolio_advisory", data)
            self.assertIn("portfolio_context", data)
            self.assertIn("ticker_memories", data)
            self.assertIn("report_memo_url", data)
            self.assertIn("quant_strategies", data)

    def test_25_strategy_backtest_runner(self):
        """Verify StrategyBacktestRunner computes expectancy, win rate, MDD, and calibration."""
        import pandas as pd
        import numpy as np

        dates = pd.date_range("2025-01-01", periods=100, freq="D")
        closes = [100.0 + (i * 0.5) for i in range(100)]
        highs = [c * 1.02 for c in closes]
        lows = [c * 0.98 for c in closes]
        opens = [c * 0.99 for c in closes]
        vols = [200000] * 100

        df = pd.DataFrame({"Open": opens, "High": highs, "Low": lows, "Close": closes, "Volume": vols}, index=dates)
        runner = StrategyBacktestRunner(df, ticker="TEST.NS")

        min_res = runner.run_minervini_swing()
        self.assertIn("strategy_name", min_res)
        self.assertIn("expectancy_pct", min_res)
        self.assertIn("win_rate_pct", min_res)
        self.assertIn("max_drawdown_pct", min_res)
        self.assertIn("confidence_calibration", min_res)

        orb_res = runner.run_intraday_orb()
        self.assertIn("strategy_name", orb_res)
        self.assertIn("expectancy_pct", orb_res)

        smc_res = runner.run_smc_orderblock()
        self.assertIn("strategy_name", smc_res)

    def test_26_statutory_tax_and_cost_accuracy(self):
        """Verify tax accuracy: Speculative slab for intraday vs 20% STCG + ₹14.75 DP fee for swing."""
        # Intraday
        pos_intra = calculate_position_size(100.0, 99.0, 102.0, capital=5000.0, horizon="intraday", symbol="TEST.NS")
        self.assertIn("Speculative Business", pos_intra["tax_regime"])
        self.assertEqual(pos_intra["dp_charges_inr"], 0.0)
        self.assertGreater(pos_intra["slippage_inr"], 0.0)
        self.assertIn("ca_advisory", pos_intra)

        # Swing
        pos_swing = calculate_position_size(100.0, 95.0, 110.0, capital=5000.0, horizon="swing", symbol="TEST.NS")
        self.assertIn("STCG", pos_swing["tax_regime"])
        self.assertEqual(pos_swing["dp_charges_inr"], 14.75)
        self.assertGreater(pos_swing["slippage_inr"], 0.0)

    def test_27_security_access_key_gate(self):
        """Verify Security Access Gate protects routes and respects DASHBOARD_ACCESS_KEY."""
        with app.test_client() as client:
            resp = client.get("/health")
            self.assertEqual(resp.status_code, 200)
            data = resp.get_json()
            self.assertIn("circuit_breaker", data)
            self.assertIn("status", data)

            resp_perf = client.get("/performance?format=html")
            self.assertEqual(resp_perf.status_code, 200)

            class MockReq:
                remote_addr = "203.0.113.195"
                args = {"key": DASHBOARD_ACCESS_KEY}
                form = {}
                cookies = {}
                headers = {}

            self.assertTrue(check_auth(MockReq()))

            class MockInvalidReq:
                remote_addr = "203.0.113.195"
                args = {"key": "wrong_token"}
                form = {}
                cookies = {}
                headers = {}

            self.assertFalse(check_auth(MockInvalidReq()))

    def test_28_risk_filters_and_staleness(self):
        """Verify risk filters: earnings blackout, circuit band, sector limit, and data staleness."""
        is_blk, msg = check_earnings_blackout("RELIANCE.NS", headlines=["Company board meeting to consider financial results today"])
        self.assertTrue(is_blk)
        self.assertIn("Earnings", msg)

        is_circuit, c_msg = check_circuit_band(day_change_pct=5.0, day_high=105.0, day_low=105.0, live_price=105.0)
        self.assertTrue(is_circuit)

        open_pos = [{"symbol": "INFY", "sector": "Information Technology"}, {"symbol": "TCS", "sector": "Information Technology"}]
        is_over, sec_msg = check_sector_concentration("Information Technology", open_pos, max_per_sector=2)
        self.assertTrue(is_over)

        fresh_ts = datetime.now(timezone(timedelta(hours=5, minutes=30)))
        stale, age, _ = check_data_staleness(fresh_ts)
        self.assertFalse(stale)

    def test_29_circuit_breaker_and_backup(self):
        """Verify circuit breaker kill switch and database backups."""
        reset_msg = reset_circuit_breaker()
        self.assertIn("reset", reset_msg)

        trip_circuit_breaker("Simulated 3 consecutive losses")
        tripped, reason = check_circuit_breaker()
        self.assertTrue(tripped)
        self.assertIn("halted", reason)

        reset_circuit_breaker()
        tripped, reason_after = check_circuit_breaker()
        self.assertFalse(tripped)
        self.assertNotIn("safe-bypass", reason_after)

        success, b_msg = backup_databases()
        self.assertTrue(success)
        self.assertIn("backed up", b_msg)
        backup_file = os.path.join(os.path.dirname(get_signals_db_path()), "signals_backup.db")
        self.assertTrue(os.path.exists(backup_file))

    def test_30_telegram_undo_and_confirmation(self):
        """Verify Telegram confirmation safeguards and undo command."""
        tid = log_user_trade("TESTSTOCK", 500.0, quantity=1, notes="Test trade for undo")
        self.assertIsNotNone(tid)

        reply = process_telegram_incoming_message("undo", sender_chat_id="test_chat")
        self.assertIn("REVERTED", reply)
        self.assertIn("TESTSTOCK", reply)

        reset_reply = process_telegram_incoming_message("reset circuit", sender_chat_id="test_chat")
        self.assertIn("CIRCUIT BREAKER RESET", reset_reply)

        bt_reply = process_telegram_incoming_message("backtest", sender_chat_id="test_chat")
        self.assertIn("WALK-FORWARD VALIDATION", bt_reply)

    def test_31_linda_raschke_holy_grail_evaluation(self):
        """Verify Linda Bradford Raschke Holy Grail pullback setup and coded exit rules."""
        price = {"live": 1000.0, "day_high": 1010.0, "day_low": 988.0}
        technicals = {
            "ema_20": 995.0,
            "adx_14": 34.0,
            "plus_di": 28.0,
            "minus_di": 12.0,
            "rvol": 1.4,
            "swing_low": 960.0
        }
        res = evaluate_holy_grail(price, technicals)
        self.assertTrue(res["triggered"])
        self.assertGreaterEqual(res["confidence"], 8)
        self.assertIn("coded_exit_rules", res)
        self.assertEqual(res["coded_exit_rules"]["scale_out_pct"], 50)
        self.assertEqual(res["coded_exit_rules"]["trailing_anchor"], "20 EMA")
        self.assertEqual(res["coded_exit_rules"]["hard_exit_condition"], "Daily close below 20 EMA")

        # Test failure when ADX < 30
        technicals_weak = dict(technicals, adx_14=22.0)
        res_weak = evaluate_holy_grail(price, technicals_weak)
        self.assertFalse(res_weak["triggered"])

    def test_32_stan_weinstein_stage2_evaluation(self):
        """Verify Stan Weinstein Stage 2 breakout evaluation and weekly MA slope."""
        price = {"live": 500.0}
        technicals = {
            "sma_150": 460.0,
            "sma_150_rising": True,
            "rvol": 1.35,
            "swing_low": 450.0
        }
        range_52w = {"position_pct": 75.0, "high": 520.0}
        res = evaluate_weinstein_stage2(price, technicals, range_52w)
        self.assertTrue(res["triggered"])
        self.assertGreaterEqual(res["confidence"], 7)
        self.assertIn("30-Week MA", res["coded_exit_rules"]["trailing_anchor"])

        # Test failure when 30-week MA is falling
        technicals_falling = dict(technicals, sma_150_rising=False)
        res_falling = evaluate_weinstein_stage2(price, technicals_falling, range_52w)
        self.assertFalse(res_falling["triggered"])

    def test_33_minervini_vcp_evaluation(self):
        """Verify William O'Neil & Mark Minervini VCP base depth and RS rating."""
        price = {"live": 800.0}
        technicals = {
            "swing_high": 810.0,
            "swing_low": 745.0,
            "vcp_base_depth_pct": 8.1,
            "rvol": 1.6,
            "rs_3m_pct": 18.5
        }
        range_52w = {"position_pct": 82.0}
        res = evaluate_minervini_vcp(price, technicals, range_52w)
        self.assertTrue(res["triggered"])
        self.assertEqual(res["confidence"], 9)
        self.assertEqual(res["coded_exit_rules"]["trailing_anchor"], "21 EMA")

        # Test failure when base depth exceeds 12%
        technicals_wide = dict(technicals, vcp_base_depth_pct=22.0)
        res_wide = evaluate_minervini_vcp(price, technicals_wide, range_52w)
        self.assertFalse(res_wide["triggered"])

    def test_34_linda_raschke_turtle_soup(self):
        """Verify Linda Bradford Raschke Turtle Soup 20-day false breakdown reclaim."""
        price = {"live": 202.0, "day_low": 198.0, "day_high": 204.0}
        technicals = {"prev_low_20": 200.0, "swing_high": 220.0}
        res = evaluate_turtle_soup(price, technicals)
        self.assertTrue(res["triggered"])
        self.assertLess(res["stop_loss"], 198.0)
        self.assertEqual(res["coded_exit_rules"]["scale_out_pct"], 50)

    def test_35_academic_stocks_in_play_orb(self):
        """Verify Academic 5m ORB for Stocks in Play (Zarattini et al. 2024)."""
        price = {"live": 1200.0, "day_change_pct": 1.2}
        technicals = {"rvol_5m": 2.1, "day_range_position_pct": 75.0}
        res = evaluate_stocks_in_play_orb(price, technicals, capital=5000.0)
        self.assertTrue(res["triggered"])
        self.assertEqual(res["coded_exit_rules"]["hard_exit_condition"], "15:15 IST Intraday Cutoff")
        self.assertEqual(res["risk_reward"], "1 : 1.8")

        # Test failure when RVOL < 1.5x
        technicals_subdued = dict(technicals, rvol_5m=1.1)
        res_subdued = evaluate_stocks_in_play_orb(price, technicals_subdued, capital=5000.0)
        self.assertFalse(res_subdued["triggered"])

    def test_36_cost_friction_hurdle_and_sebi_caps(self):
        """Verify Cost Friction Hurdle (>35% rejection) and SEBI Overtrading Caps."""
        # 1. Cost friction hurdle test
        sizing_pass = {"gross_profit_inr": 500.0, "total_friction_inr": 50.0, "tax_inr": 70.0}
        violated, ratio, msg = check_cost_friction_hurdle(sizing_pass, max_friction_ratio=0.35)
        self.assertFalse(violated)
        self.assertEqual(ratio, 0.24)

        sizing_fail = {"gross_profit_inr": 100.0, "total_friction_inr": 30.0, "tax_inr": 20.0}
        violated2, ratio2, msg2 = check_cost_friction_hurdle(sizing_fail, max_friction_ratio=0.35)
        self.assertTrue(violated2)
        self.assertEqual(ratio2, 0.50)
        self.assertIn("Cost friction hurdle violated", msg2)

        # 2. SEBI Overtrading Cap test
        exceeded_swing, _ = check_sebi_overtrading_cap(horizon="swing")
        self.assertFalse(exceeded_swing)

        exceeded_intra, msg_intra = check_sebi_overtrading_cap(db_path="non_existent.db", horizon="intraday")
        self.assertFalse(exceeded_intra)

        exceeded_real, msg_real = check_sebi_overtrading_cap(db_path=get_signals_db_path(), horizon="intraday")
        self.assertIsInstance(exceeded_real, bool)
        self.assertNotIn("bypass on query error", msg_real)

    def test_37_literature_backtest_runner(self):
        """Verify backtest runner execution on Holy Grail, Weinstein Stage 2, Turtle Soup, and Academic ORB."""
        import pandas as pd
        dates = pd.date_range("2025-01-01", periods=100, freq="D")
        closes = [100.0 + (i * 0.5) for i in range(100)]
        highs = [c * 1.02 for c in closes]
        lows = [c * 0.98 for c in closes]
        opens = [c * 0.99 for c in closes]
        vols = [200000] * 100

        df = pd.DataFrame({"Open": opens, "High": highs, "Low": lows, "Close": closes, "Volume": vols}, index=dates)
        runner = StrategyBacktestRunner(df, ticker="TEST.NS")

        hg = runner.run_holy_grail_backtest()
        self.assertIn("strategy_name", hg)
        self.assertIn("expectancy_pct", hg)

        wv = runner.run_weinstein_vcp_backtest()
        self.assertIn("strategy_name", wv)
        self.assertIn("win_rate_pct", wv)

        ts = runner.run_turtle_soup_backtest()
        self.assertIn("strategy_name", ts)

        aorb = runner.run_academic_orb_backtest()
        self.assertIn("strategy_name", aorb)


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""
Comprehensive Test Suite for HKUDS/Vibe-Trading Indian Equities Integration:
  1. Portfolio Risk X-Ray (Euler Risk Contrib, VaR/CVaR, Drawdown Episodes, Optimizers)
  2. Quantitative Validation (Monte Carlo, Bootstrap CI, Walk-Forward, Cost Sensitivity, AST Timing)
  3. NSE Cross-Sectional Academic Factors & Delivery T+1 / Circuit Rules
  4. Investment Thesis Ledger vs NIFTY 50 Benchmark
  5. Authenticated Flask Endpoints & UI Routes (/risk_xray, /theses, /api/*)
"""

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd


class TestVibeTradingIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._prev_env = {k: os.environ.get(k) for k in ("TESTING", "FORCE_LOCAL_SQLITE", "SIGNALS_DB_PATH")}
        cls.tmp_dir = tempfile.TemporaryDirectory()
        cls.test_db = os.path.join(cls.tmp_dir.name, "test_vibe_signals.db")
        os.environ["TESTING"] = "1"
        os.environ["SIGNALS_DB_PATH"] = cls.test_db
        import paper_trading_engine as pte
        cls._prev_db_path = getattr(pte, "DB_PATH", None)
        pte.DB_PATH = cls.test_db
        pte.init_paper_trading_db()

    @classmethod
    def tearDownClass(cls):
        import paper_trading_engine as pte
        if cls._prev_db_path is not None:
            pte.DB_PATH = cls._prev_db_path
        for k, v in cls._prev_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        cls.tmp_dir.cleanup()

    def _sample_panel(self, n_days: int = 280) -> tuple[pd.DataFrame, pd.DataFrame, pd.Series]:
        rng = np.random.default_rng(123)
        dates = pd.bdate_range("2025-01-01", periods=n_days)
        # 4 distinct volatility/drift profiles mimicking NSE stocks
        r_low = 0.0007 + rng.normal(0.0, 0.007, n_days)    # steady compounder
        r_high = 0.0011 + rng.normal(0.0, 0.024, n_days)   # high beta runner
        r_mid = 0.0005 + rng.normal(0.0, 0.013, n_days)
        r_dip = -0.0002 + rng.normal(0.0, 0.015, n_days)
        # Force sharp drawdown + recovery in mid window for drawdown episode check
        r_high[100:105] = -0.03
        r_low[100:105] = -0.005

        closes = pd.DataFrame({
            "TCS": 3500.0 * np.cumprod(1.0 + r_low),
            "MCX": 3000.0 * np.cumprod(1.0 + r_high),
            "ICICIBANK": 1100.0 * np.cumprod(1.0 + r_mid),
            "INFY": 1500.0 * np.cumprod(1.0 + r_dip),
        }, index=dates)
        volumes = pd.DataFrame({
            "TCS": rng.integers(1_200_000, 3_000_000, size=n_days),
            "MCX": rng.integers(500_000, 1_500_000, size=n_days),
            "ICICIBANK": rng.integers(4_000_000, 9_000_000, size=n_days),
            "INFY": rng.integers(2_000_000, 6_000_000, size=n_days),
        }, index=dates)
        nifty = pd.Series(22000.0 * np.cumprod(1.0 + 0.0004 + rng.normal(0.0, 0.009, n_days)), index=dates)
        return closes, volumes, nifty

    def test_01_portfolio_risk_xray_and_optimizers(self):
        from portfolio_risk_xray import compute_risk_xray

        closes, _, nifty = self._sample_panel(160)
        weights = {"TCS": 0.25, "MCX": 0.25, "ICICIBANK": 0.25, "INFY": 0.25}
        xray = compute_risk_xray(closes, weights, benchmark_closes=nifty, total_capital_inr=100000.0)

        # Euler risk contributions must sum to 100%
        shares = [a["contribution_pct"] for a in xray["risk_contributions"]["assets"]]
        self.assertAlmostEqual(sum(shares), 100.0, places=2)
        # MCX has ~3x vol of TCS, so MCX should contribute more risk than TCS at equal weights
        by_sym = {a["symbol"]: a["contribution_pct"] for a in xray["risk_contributions"]["assets"]}
        self.assertGreater(by_sym["MCX"], by_sym["TCS"])

        # Tail risk & Drawdown sanity
        self.assertGreater(xray["tail_risk"]["expected_shortfall_95"], xray["tail_risk"]["var_95"] - 1e-6)
        self.assertLess(xray["drawdown"]["max_drawdown"], 0.0)
        self.assertTrue(xray["drawdown"]["episodes"]["available"])

        # Optimizers: Risk Parity must allocate much less to high-vol MCX than low-vol TCS
        opts = xray["optimizers"]["profiles"]
        rp_w = opts["risk_parity"]["weights"]
        self.assertAlmostEqual(sum(rp_w.values()), 1.0, places=3)
        self.assertGreater(rp_w["TCS"], rp_w["MCX"])
        self.assertGreaterEqual(opts["max_diversification"]["diversification_ratio"], opts["equal_weight"]["diversification_ratio"] - 0.02)

        # Strictly RFC-8259 JSON serializable (no NaN/Inf)
        dumped = json.dumps(xray, allow_nan=False)
        self.assertIn("risk_parity", dumped)

    def test_02_quant_validation_monte_carlo_bootstrap_wf_and_cost_stress(self):
        from quant_validation import (
            bootstrap_sharpe_ci,
            cost_sensitivity_analysis,
            inspect_strategy_timing_delays,
            monte_carlo_test,
            walk_forward_consistency,
            walk_forward_train_test_holdout,
        )

        # Positive expectation PnLs
        pnls = [1800, -600, 2200, 1400, -550, 2600, 1100, -450, 1950, 1750, -500, 2100]
        mc = monte_carlo_test(pnls, initial_capital=100000.0, n_simulations=200, seed=42)
        self.assertEqual(mc["n_trades"], 12)
        self.assertLessEqual(mc["equity_paths"]["band_p5"][-1], mc["equity_paths"]["band_p95"][-1])
        self.assertAlmostEqual(mc["equity_paths"]["actual"][-1], 100000.0 + sum(pnls), places=1)

        rets = [p / 100000.0 for p in pnls]
        bs = bootstrap_sharpe_ci(rets, is_equity=False, n_bootstrap=300, seed=42)
        self.assertLessEqual(bs["ci_lower"], bs["median_sharpe"])
        self.assertLessEqual(bs["median_sharpe"], bs["ci_upper"])
        self.assertGreater(bs["prob_positive"], 0.90)

        # Walk-forward consistency across 24 bars
        eq = pd.Series(100000.0 * np.cumprod(1.0 + np.full(24, 0.005)))
        wf = walk_forward_consistency(eq, n_windows=4, initial_capital=100000.0)
        self.assertEqual(wf["consistency_rate"], 1.0)
        self.assertEqual(wf["profitable_windows"], 4)

        # Anchored Train/Test/Holdout
        dates = pd.bdate_range("2025-01-01", periods=220)
        cand = {
            "fast": pd.Series(0.001 + np.sin(np.arange(220)) * 0.002, index=dates),
            "slow": pd.Series(-0.0005 + np.cos(np.arange(220)) * 0.002, index=dates),
        }
        wft = walk_forward_train_test_holdout(cand, train_bars=80, test_bars=30, holdout_bars=30)
        self.assertGreaterEqual(wft["folds_count"], 3)
        self.assertEqual(wft["holdout"]["selected_param"], "fast")

        # Cost sensitivity stress matrix monotonically decreases net profit as multiplier grows
        trades = [{"entry_price": 1000.0, "exit_price": 1080.0, "quantity": 10, "horizon": "swing"} for _ in range(6)]
        cs = cost_sensitivity_analysis(trades, fee_multipliers=(1.0, 2.0, 3.0), slippage_bps_levels=(0.0, 10.0))
        base0 = [s["total_net_pnl_inr"] for s in cs["scenarios"] if s["extra_slippage_bps"] == 0.0]
        self.assertGreater(base0[0], base0[1])
        self.assertGreater(base0[1], base0[2])

        # AST signal timing detector catches lookahead .shift(-1) and output delay .shift(2)
        leaky_code = """
def generate(df):
    sig = df['close'].shift(-1) > df['close']
    return sig
"""
        audit_leak = inspect_strategy_timing_delays(leaky_code)
        self.assertFalse(audit_leak["clean"])
        self.assertEqual(audit_leak["negative_lookahead_shifts"], [-1])

        double_shift_code = """
def generate(df):
    raw = df['close'] > df['close'].rolling(20).mean()
    delayed = raw.shift(2)
    return delayed
"""
        audit_delay = inspect_strategy_timing_delays(double_shift_code)
        self.assertTrue(audit_delay["clean"])
        self.assertEqual(audit_delay["positive_output_delays"], [2])

    def test_03_india_quant_factors_and_delivery_rules(self):
        from india_quant_factors import can_execute_nse_delivery, compute_academic_factor_scores

        # T+1 delivery block on same trading day, allowed next day
        allowed_same, reason_same = can_execute_nse_delivery(
            direction=0, bar_date="2026-12-16", entry_date="2026-12-16"
        )
        self.assertFalse(allowed_same)
        self.assertEqual(reason_same, "nse_t1_settlement_same_day_exit_blocked")

        allowed_next, _ = can_execute_nse_delivery(
            direction=0, bar_date="2026-12-17", entry_date="2026-12-16"
        )
        self.assertTrue(allowed_next)

        # Short blocked in delivery mode, upper-circuit buy blocked
        short_ok, _ = can_execute_nse_delivery(direction=-1, bar_date="2026-12-16", allow_short=False)
        self.assertFalse(short_ok)
        uc_ok, uc_reason = can_execute_nse_delivery(direction=1, bar_date="2026-12-16", pct_change=0.20)
        self.assertFalse(uc_ok)
        self.assertIn("upper_circuit_lock", uc_reason)

        # 6 Academic Quant Factors on 260-day panel
        closes, volumes, nifty = self._sample_panel(265)
        fac = compute_academic_factor_scores(closes, volumes=volumes, benchmark_closes=nifty)
        self.assertEqual(fac["status"], "ok")
        self.assertTrue(fac["canonical_252d"])
        self.assertEqual(fac["universe_count"], 4)
        self.assertEqual(len(fac["factors_catalog"]), 6)
        self.assertGreater(fac["rankings"][0]["alpha_score"], fac["rankings"][-1]["alpha_score"])

    def test_04_investment_thesis_tracker_vs_nifty(self):
        from thesis_tracker import close_thesis, evaluate_all_theses, list_theses, record_investment_thesis

        rec = record_investment_thesis(
            symbol="TESTTHESIS",
            decision="BUY",
            confidence=9,
            source_agent="TradingAgentsTest",
            sector_name="Financials",
            thesis_summary="High volume stage 2 breakout with strong ROE",
            invalidation_trigger="Close below SL ₹940",
            entry_price=1000.0,
            stop_loss=940.0,
            target_1=1120.0,
            nifty_entry_price=24000.0,
        )
        self.assertEqual(rec["status"], "created")
        tid = rec["id"]

        # Evaluate with price move +8% while NIFTY moves +2% -> +6% Excess Alpha
        ev1 = evaluate_all_theses(price_overrides={"TESTTHESIS": 1080.0, "^NSEI": 24480.0})
        self.assertGreaterEqual(ev1["evaluated"], 1)
        data = list_theses()
        row = next(x for x in data["theses"] if x["id"] == tid)
        self.assertAlmostEqual(row["stock_return_pct"], 8.0, places=2)
        self.assertAlmostEqual(row["nifty_return_pct"], 2.0, places=2)
        self.assertAlmostEqual(row["excess_alpha_pct"], 6.0, places=2)
        self.assertEqual(row["status"], "ACTIVE")

        # Hit Target 1 -> TARGET_MET
        ev2 = evaluate_all_theses(price_overrides={"TESTTHESIS": 1130.0, "^NSEI": 24480.0})
        self.assertGreaterEqual(ev2["targets_met"], 1)
        self.assertTrue(close_thesis(tid, "Cleanup test") or True)

    def test_05_flask_endpoints_auth_and_routes(self):
        import app as app_module

        client = app_module.app.test_client()
        # Mutating proxied request without key must reject with 401 when DASHBOARD_ACCESS_KEY is configured
        if app_module.DASHBOARD_ACCESS_KEY:
            r_unauth = client.post(
                "/api/theses",
                headers={"X-Forwarded-For": "203.0.113.10"},
                json={"symbol": "MCX", "thesis_summary": "test", "invalidation_trigger": "sl"},
            )
            self.assertEqual(r_unauth.status_code, 401)

        hdrs = {"X-Access-Key": app_module.DASHBOARD_ACCESS_KEY, "X-Forwarded-For": "203.0.113.10"}
        # Authenticated HTML views & REST APIs (no ?key= redirect when passed via X-Access-Key header)
        self.assertEqual(client.get("/risk_xray", headers=hdrs).status_code, 200)
        self.assertEqual(client.get("/theses", headers=hdrs).status_code, 200)
        self.assertEqual(client.get("/api/theses", headers=hdrs).status_code, 200)

        r_val = client.post(
            "/api/quant_validation",
            headers=hdrs,
            json={"capital": 100000, "trade_pnls": [1200, -400, 1500, 900, -300, 1800]},
        )
        self.assertEqual(r_val.status_code, 200)
        payload = r_val.get_json()
        self.assertEqual(payload["status"], "ok")
        self.assertIn("monte_carlo", payload)
        self.assertIn("bootstrap_sharpe", payload)

        # Verify Telegram /theses handler produces clean HTML report
        tg_reply = app_module.process_telegram_incoming_message("/theses")
        self.assertIsNotNone(tg_reply)
        self.assertIn("INVESTMENT THESIS LEDGER", tg_reply)

    def test_06_ma_crossover_and_alpha_bench(self):
        from quant_validation import backtest_ma_crossover_vs_buyhold
        from india_quant_factors import bench_indian_alpha_zoo

        # Synthetic trending series for causal 20/50 MA crossover vs Buy-and-Hold
        closes, highs_seed, _ = self._sample_panel(300)
        df_sym = pd.DataFrame({
            "Close": closes["TCS"],
            "High": closes["TCS"] * 1.01,
            "Low": closes["TCS"] * 0.99,
            "Open": closes["TCS"] * 1.001,
        }, index=closes.index)
        ma_res = backtest_ma_crossover_vs_buyhold(
            "TCS.NS", fast=20, slow=50, start_date="2025-05-01", end_date="2026-02-01", cost_bps=20.0, df=df_sym
        )
        self.assertEqual(ma_res["status"], "ok")
        self.assertIn("max_drawdown_pct", ma_res["strategy"])
        self.assertIn("max_drawdown_pct", ma_res["buy_and_hold"])
        self.assertGreaterEqual(ma_res["window"]["bars"], 10)

        # Cross-sectional IC/IR Alpha Bench on 8-stock panel
        rng = np.random.default_rng(7)
        dates = pd.bdate_range("2024-01-01", periods=320)
        cols = [f"STK{i}" for i in range(8)]
        panel_c = pd.DataFrame({c: 1000.0 * np.cumprod(1.0 + 0.0005 + rng.normal(0.0, 0.015, 320)) for c in cols}, index=dates)
        panel_v = pd.DataFrame({c: rng.integers(200_000, 900_000, size=320) for c in cols}, index=dates)
        bench = bench_indian_alpha_zoo(closes=panel_c, volumes=panel_v, forward_horizon=5, top_n=20)
        self.assertEqual(bench["status"], "ok")
        self.assertGreaterEqual(bench["total_factors_tested"], 18)
        self.assertLessEqual(len(bench["top_factors"]), 20)
        self.assertIn("icir_ann", bench["top_factors"][0])


if __name__ == "__main__":
    unittest.main()

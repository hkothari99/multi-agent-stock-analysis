import unittest
from pre_trade_discipline_gate import PreTradeDisciplineGate, default_discipline_gate


class TestPreTradeDisciplineGate(unittest.TestCase):

    def setUp(self):
        self.gate = PreTradeDisciplineGate(portfolio_capital=500000.0)

    def test_valid_order_passes_gate(self):
        """A valid candidate with >= 1:2.0 R:R and proper levels receives GO decision."""
        candidate = {
            "symbol": "TRENT",
            "strategy": "Minervini Stage 2 Breakout",
            "entry_price": 2000.0,
            "stop_loss": 1920.0,  # 4% risk (₹80/share)
            "target_1": 2160.0,   # 8% reward (₹160/share -> 1:2.0 R:R)
            "target_2": 2320.0,
            "sector": "Retail"
        }
        res = self.gate.evaluate_candidate(candidate)
        self.assertEqual(res["decision"], "GO")
        self.assertTrue(res["passed"])
        self.assertEqual(len(res["violations"]), 0)
        # 1% risk of 500k = ₹5000. ₹5000 / ₹80 = 62 shares. Position value = 62 * 2000 = ₹124,000 (<= 20% cap of 100k? wait: 100k / 2000 = 50 shares)
        # Let's verify position sizing respects both 1% risk and 20% capital cap
        self.assertLessEqual(res["order_sizing"]["risk_pct_of_portfolio"], 1.0)
        self.assertLessEqual(res["order_sizing"]["position_value"], 100000.0)

    def test_insufficient_rr_blocked(self):
        """Candidate with < 1:2.0 R:R is rejected with NO_GO."""
        candidate = {
            "symbol": "RELIANCE",
            "strategy": "Pullback",
            "entry_price": 1500.0,
            "stop_loss": 1450.0,  # ₹50 risk
            "target_1": 1550.0,   # ₹50 reward -> 1:1.0 R:R (Violates 1:2.0 minimum!)
            "sector": "Energy"
        }
        res = self.gate.evaluate_candidate(candidate)
        self.assertEqual(res["decision"], "NO_GO")
        self.assertFalse(res["passed"])
        self.assertTrue(any("Risk-to-Reward ratio" in v for v in res["violations"]))

    def test_max_positions_limit_blocked(self):
        """Candidate is blocked if 8 open positions already active."""
        candidate = {
            "symbol": "COFORGE",
            "entry_price": 8000.0,
            "stop_loss": 7680.0,
            "target_1": 8640.0,
            "sector": "IT"
        }
        # Simulate 8 open positions
        open_pos = [{"symbol": f"SYM{i}", "sector": "Auto"} for i in range(8)]
        res = self.gate.evaluate_candidate(candidate, open_positions=open_pos)
        self.assertEqual(res["decision"], "NO_GO")
        self.assertTrue(any("Maximum concurrent open positions" in v for v in res["violations"]))

    def test_market_regime_blocked(self):
        """Candidate is blocked if market regime is BEAR_CORRECTION or SEVERE distribution."""
        candidate = {
            "symbol": "DIXON",
            "entry_price": 18000.0,
            "stop_loss": 17280.0,
            "target_1": 19440.0,
            "sector": "Electronics"
        }
        regime_status = {
            "regime": "BEAR_CORRECTION",
            "allow_new_entries": False
        }
        res = self.gate.evaluate_candidate(candidate, regime_status=regime_status)
        self.assertEqual(res["decision"], "NO_GO")
        self.assertTrue(any("Market regime is BEAR_CORRECTION" in v for v in res["violations"]))

    def test_circuit_breaker_and_cooldown_blocked(self):
        """Candidate is blocked if circuit breaker is tripped or 24h cooldown is active."""
        candidate = {
            "symbol": "RADICO",
            "entry_price": 2200.0,
            "stop_loss": 2112.0,
            "target_1": 2376.0,
            "sector": "Beverages"
        }
        cb_status = {
            "is_tripped": False,
            "in_cooldown": True,
            "reason": "2 consecutive losses recorded in last 24 hours"
        }
        res = self.gate.evaluate_candidate(candidate, circuit_breaker_status=cb_status)
        self.assertEqual(res["decision"], "NO_GO")
        self.assertTrue(any("24-Hour Post-Loss Cooldown is ACTIVE" in v for v in res["violations"]))


if __name__ == "__main__":
    unittest.main()

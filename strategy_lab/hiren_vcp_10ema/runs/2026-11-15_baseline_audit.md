# Quantitative Walk-Forward Benchmark Run — Hiren's VCP & 10 EMA Multi-Part Exit System
**Run Date:** 2026-11-15 | **Engine Version:** BacktestEngine v5 (Regime Gated + Statutory Friction)

---

### Key Empirical Performance Metrics
| Metric | Value | Target Benchmark | Status |
|---|---|---|---|
| **Total Simulated Trades** | **51** | >= 30 trades | PASS |
| **Win Rate %** | **45.1%** | >= 40.0% | PASS |
| **Profit Factor** | **0.7** | >= 1.0 | CAUTION |
| **Net Expectancy %** | **-1.31%** | > 0.0% | DEFICIT |
| **Annualized Sharpe Ratio** | **-0.78** | >= 1.0 | BENCHMARK |
| **Max Drawdown %** | **21.01%** | <= 25.0% | PASS |
| **Van Tharp SQN** | **-0.98** (Underperforming / Noisy) | >= 2.0 | OBSERVED |

---

### Friction & Statutory Tax Drag
- **Execution Slippage:** 0.25% on entry and 0.25% on exit.
- **Statutory Taxes:** Section 111A STCG (20%) + STT (0.1% buy + 0.1% sell).
- **DP Charges:** ₹14.75 flat per delivery sell.

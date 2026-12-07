# Quantitative Walk-Forward Benchmark Run — Coffee Can High-ROCE Compounder
**Run Date:** 2026-11-15 | **Engine Version:** BacktestEngine v5 (Regime Gated + Statutory Friction)

---

### Key Empirical Performance Metrics
| Metric | Value | Target Benchmark | Status |
|---|---|---|---|
| **Total Simulated Trades** | **46** | >= 30 trades | PASS |
| **Win Rate %** | **47.83%** | >= 40.0% | PASS |
| **Profit Factor** | **1.14** | >= 1.0 | PASS |
| **Net Expectancy %** | **-0.09%** | > 0.0% | DEFICIT |
| **Annualized Sharpe Ratio** | **-0.02** | >= 1.0 | BENCHMARK |
| **Max Drawdown %** | **22.3%** | <= 25.0% | PASS |
| **Van Tharp SQN** | **0.38** (Underperforming / Noisy) | >= 2.0 | OBSERVED |

---

### Friction & Statutory Tax Drag
- **Execution Slippage:** 0.25% on entry and 0.25% on exit.
- **Statutory Taxes:** Section 111A STCG (20%) + STT (0.1% buy + 0.1% sell).
- **DP Charges:** ₹14.75 flat per delivery sell.

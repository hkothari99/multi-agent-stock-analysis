# Quantitative Walk-Forward Benchmark Run — 52-Week High Momentum Breakout
**Run Date:** 2026-11-15 | **Engine Version:** BacktestEngine v5 (Regime Gated + Statutory Friction)

---

### Key Empirical Performance Metrics
| Metric | Value | Target Benchmark | Status |
|---|---|---|---|
| **Total Simulated Trades** | **130** | >= 30 trades | PASS |
| **Win Rate %** | **23.08%** | >= 40.0% | NEEDS_OPTIMIZATION |
| **Profit Factor** | **0.39** | >= 1.0 | CAUTION |
| **Net Expectancy %** | **-1.27%** | > 0.0% | DEFICIT |
| **Annualized Sharpe Ratio** | **-3.48** | >= 1.0 | BENCHMARK |
| **Max Drawdown %** | **16.62%** | <= 25.0% | PASS |
| **Van Tharp SQN** | **-4.65** (Underperforming / Noisy) | >= 2.0 | OBSERVED |

---

### Friction & Statutory Tax Drag
- **Execution Slippage:** 0.25% on entry and 0.25% on exit.
- **Statutory Taxes:** Section 111A STCG (20%) + STT (0.1% buy + 0.1% sell).
- **DP Charges:** ₹14.75 flat per delivery sell.

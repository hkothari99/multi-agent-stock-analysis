# Quantitative Walk-Forward Benchmark Run — Williams %R Oversold Bounce (Larry Williams)
**Run Date:** 2026-11-15 | **Engine Version:** BacktestEngine v5 (Regime Gated + Statutory Friction)

---

### Key Empirical Performance Metrics
| Metric | Value | Target Benchmark | Status |
|---|---|---|---|
| **Total Simulated Trades** | **192** | >= 30 trades | PASS |
| **Win Rate %** | **38.54%** | >= 40.0% | NEEDS_OPTIMIZATION |
| **Profit Factor** | **0.62** | >= 1.0 | CAUTION |
| **Net Expectancy %** | **-0.86%** | > 0.0% | DEFICIT |
| **Annualized Sharpe Ratio** | **-1.44** | >= 1.0 | BENCHMARK |
| **Max Drawdown %** | **34.55%** | <= 25.0% | HIGH_DD |
| **Van Tharp SQN** | **-2.78** (Underperforming / Noisy) | >= 2.0 | OBSERVED |

---

### Friction & Statutory Tax Drag
- **Execution Slippage:** 0.25% on entry and 0.25% on exit.
- **Statutory Taxes:** Section 111A STCG (20%) + STT (0.1% buy + 0.1% sell).
- **DP Charges:** ₹14.75 flat per delivery sell.

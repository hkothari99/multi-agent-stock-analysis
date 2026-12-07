# Strategy Postmortem & Discontinuation Audit

## Strategy Identification
- **Strategy Name:** [Strategy Name]
- **Date Decommissioned / Paused:** YYYY-MM-DD
- **Lead Researcher / Reviewer:** Trading Desk Audit
- **Decision:** [PAUSED / DISCONTINUED / REFECTORED]

---

## 1. Empirical Backtest & Forward Testing Summary
- **Total Trades Evaluated:** N
- **Empirical Win Rate:** XX.X% (Benchmark minimum: $\ge 40.0\%$)
- **Profit Factor:** X.XX (Benchmark minimum: $\ge 1.0$)
- **Net Expectancy:** X.XX% per trade
- **Sharpe Ratio:** X.XX | **Max Drawdown:** XX.X%
- **Statutory Friction Drag:** XX.X% (Impact of STT, DP charges, and slippage)

---

## 2. Root Cause Analysis of Underperformance
- **Structural Drag:** Why did the edge fail? (e.g. False breakout rate too high in Indian rangebound midcaps).
- **Friction Asymmetry:** Did small average win size fail to overcome Dhan ₹14.75 DP fee + 0.25% slippage?
- **Regime Sensitivity:** Did the strategy bleed heavily in sideways or correcting markets?

---

## 3. Recommendations & Salvage Potential
- What modifications (e.g. higher RVOL threshold, tighter regime gating, longer holding period) would be required to revive this strategy?
- Alternative strategies currently outperforming in this category.

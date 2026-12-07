# Strategy Specification: RSI Oversold 200-SMA Bluechip Bounce
> **Status:** Active / Empirical Baseline Established  
> **Target Horizon:** Mean-Reversion Swing (3–12 Days)  
> **Source / Literature:** Larry Connors & Quantitative Mean Reversion Literature

---

## 1. Executive Summary & Core Edge
- **Concept:** Exploits temporary institutional liquidity panics in highest-quality largecap equities trading above their secular 200 SMA.
- **Edge Type:** Quantitative Systematic Rules
- **Benchmark Historical Win Rate:** **46.48%** across 71 historical walk-forward trades.

---

## 2. Qualifying Universe & Liquidity Filters
- **Universe:** Nifty 50 & Nifty Next 50 Bluechips
- **Liquidity Floor:** Daily Turnover >= ₹10 Crore; Daily Volume >= 100,000 shares.
- **Price Floor:** Share price >= ₹50 (No penny stocks).

---

## 3. Setup Pre-Conditions (Watchlist Filter)
1. **Regime Gate:** Nifty 50 (^NSEI) must be trading above its 200-day Simple Moving Average (Bull Regime).
2. **Setup Rules:** RSI(14) <= 30.0 (or RSI(2) <= 10) while daily Close >= 200 SMA (secular bull trend intact).

---

## 4. Entry Trigger & Execution
- **Trigger:** RSI(14) <= 30.0 (or RSI(2) <= 10) while daily Close >= 200 SMA (secular bull trend intact).
- **Execution:** Dhan CNC delivery with attached GTT Super-Order triggers.

---

## 5. Stop-Loss & Risk Invariants
- **Initial Stop-Loss:** Initial stop-loss set at -3.5% below entry or prior 5-day swing low.
- **Position Sizing:** Position risk strictly capped at 1.0% of portfolio capital.
- **Minimum R:R Ratio:** Minimum 1:2.0 Risk-to-Reward ratio required.

---

## 6. Exit Mechanics & Target Scaling
- **Target Mechanics:** Exit at Target 1 (+4.5% to +6.0%) or when RSI(14) crosses back above 55.0. Time stop: 10 trading days.
- **Breakeven Ratchet:** Advance Stop-Loss to Breakeven (+0.3% friction allowance) upon Target 1 execution.

---

## 7. Known Failure Modes
- Low-volume false breakouts in choppy sideways regimes.
- Quarterly corporate earnings announcements within 5 days of entry.

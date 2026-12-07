# Strategy Specification: Hiren's VCP & 10 EMA Multi-Part Exit System
> **Status:** Active / Empirical Baseline Established  
> **Target Horizon:** High-Beta Growth Momentum Swing (5–25 Days)  
> **Source / Literature:** Hiren & Mark Minervini Volatility Contraction Pattern

---

## 1. Executive Summary & Core Edge
- **Concept:** Captures explosive breakout expansion out of progressive volume dry-up contractions with systematic 3-part scale-outs.
- **Edge Type:** Quantitative Systematic Rules
- **Benchmark Historical Win Rate:** **45.1%** across 51 historical walk-forward trades.

---

## 2. Qualifying Universe & Liquidity Filters
- **Universe:** Nifty 500 High-Beta Growth Leaders
- **Liquidity Floor:** Daily Turnover >= ₹10 Crore; Daily Volume >= 100,000 shares.
- **Price Floor:** Share price >= ₹50 (No penny stocks).

---

## 3. Setup Pre-Conditions (Watchlist Filter)
1. **Regime Gate:** Nifty 50 (^NSEI) must be trading above its 200-day Simple Moving Average (Bull Regime).
2. **Setup Rules:** VCP base depth <= 12%, RVOL >= 1.30x on breakout day, Close > 20-day high and 50 SMA > 200 SMA.

---

## 4. Entry Trigger & Execution
- **Trigger:** VCP base depth <= 12%, RVOL >= 1.30x on breakout day, Close > 20-day high and 50 SMA > 200 SMA.
- **Execution:** Dhan CNC delivery with attached GTT Super-Order triggers.

---

## 5. Stop-Loss & Risk Invariants
- **Initial Stop-Loss:** Hard SL capped at -3.5% below pivot candle low.
- **Position Sizing:** Position risk strictly capped at 1.0% of portfolio capital.
- **Minimum R:R Ratio:** Minimum 1:2.0 Risk-to-Reward ratio required.

---

## 6. Exit Mechanics & Target Scaling
- **Target Mechanics:** 3-Part Scale Out: 33% at +6.0% (T1), 33% at +12.0% (T2), remaining 34% trailed along rising 10 EMA.
- **Breakeven Ratchet:** Advance Stop-Loss to Breakeven (+0.3% friction allowance) upon Target 1 execution.

---

## 7. Known Failure Modes
- Low-volume false breakouts in choppy sideways regimes.
- Quarterly corporate earnings announcements within 5 days of entry.

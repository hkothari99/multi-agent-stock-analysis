# Strategy Specification: 52-Week High Momentum Breakout
> **Status:** Active / Empirical Baseline Established  
> **Target Horizon:** Momentum Breakout Swing (5–25 Days)  
> **Source / Literature:** George & Hwang (2004) / Academic 52-Week High Anomaly

---

## 1. Executive Summary & Core Edge
- **Concept:** Captures psychological unanchoring and institutional buying when a leading stock breaks out to new all-time / 52-week highs.
- **Edge Type:** Quantitative Systematic Rules
- **Benchmark Historical Win Rate:** **23.08%** across 130 historical walk-forward trades.

---

## 2. Qualifying Universe & Liquidity Filters
- **Universe:** Nifty 200 Universe
- **Liquidity Floor:** Daily Turnover >= ₹10 Crore; Daily Volume >= 100,000 shares.
- **Price Floor:** Share price >= ₹50 (No penny stocks).

---

## 3. Setup Pre-Conditions (Watchlist Filter)
1. **Regime Gate:** Nifty 50 (^NSEI) must be trading above its 200-day Simple Moving Average (Bull Regime).
2. **Setup Rules:** Close within 3.0% of 52-week high; 12-month momentum >= 35%; Daily Volume >= 1.50x 20-day avg; Price > 50 SMA > 200 SMA; RSI 50-80.

---

## 4. Entry Trigger & Execution
- **Trigger:** Close within 3.0% of 52-week high; 12-month momentum >= 35%; Daily Volume >= 1.50x 20-day avg; Price > 50 SMA > 200 SMA; RSI 50-80.
- **Execution:** Dhan CNC delivery with attached GTT Super-Order triggers.

---

## 5. Stop-Loss & Risk Invariants
- **Initial Stop-Loss:** Initial SL at -4.0% below breakout candle low.
- **Position Sizing:** Position risk strictly capped at 1.0% of portfolio capital.
- **Minimum R:R Ratio:** Minimum 1:2.0 Risk-to-Reward ratio required.

---

## 6. Exit Mechanics & Target Scaling
- **Target Mechanics:** Scale out 50% at +8.0% (T1); trail remaining half along rising 20 EMA until close below EMA.
- **Breakeven Ratchet:** Advance Stop-Loss to Breakeven (+0.3% friction allowance) upon Target 1 execution.

---

## 7. Known Failure Modes
- Low-volume false breakouts in choppy sideways regimes.
- Quarterly corporate earnings announcements within 5 days of entry.

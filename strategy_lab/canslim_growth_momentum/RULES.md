# Strategy Specification: O'Neil CANSLIM NSE Growth Momentum
> **Status:** Active / Empirical Baseline Established  
> **Target Horizon:** Momentum Swing (5–30 Days)  
> **Source / Literature:** William J. O'Neil (Investor's Business Daily)

---

## 1. Executive Summary & Core Edge
- **Concept:** Multi-dimensional growth model combining earnings/revenue acceleration, new highs, institutional sponsorship, and market direction.
- **Edge Type:** Quantitative Systematic Rules
- **Benchmark Historical Win Rate:** **20.63%** across 378 historical walk-forward trades.

---

## 2. Qualifying Universe & Liquidity Filters
- **Universe:** Nifty 500 Growth Universe
- **Liquidity Floor:** Daily Turnover >= ₹10 Crore; Daily Volume >= 100,000 shares.
- **Price Floor:** Share price >= ₹50 (No penny stocks).

---

## 3. Setup Pre-Conditions (Watchlist Filter)
1. **Regime Gate:** Nifty 50 (^NSEI) must be trading above its 200-day Simple Moving Average (Bull Regime).
2. **Setup Rules:** At least 5 of 7 CANSLIM parameters satisfied; Price within 5% of 52-week high; Volume expansion >= 1.4x; Nifty above 200 SMA.

---

## 4. Entry Trigger & Execution
- **Trigger:** At least 5 of 7 CANSLIM parameters satisfied; Price within 5% of 52-week high; Volume expansion >= 1.4x; Nifty above 200 SMA.
- **Execution:** Dhan CNC delivery with attached GTT Super-Order triggers.

---

## 5. Stop-Loss & Risk Invariants
- **Initial Stop-Loss:** Strict O'Neil 7% hard stop loss rule (adapted to -4.0% for swing).
- **Position Sizing:** Position risk strictly capped at 1.0% of portfolio capital.
- **Minimum R:R Ratio:** Minimum 1:2.0 Risk-to-Reward ratio required.

---

## 6. Exit Mechanics & Target Scaling
- **Target Mechanics:** Sell half at +10% to +15%; trail remaining runner along 50-day moving average.
- **Breakeven Ratchet:** Advance Stop-Loss to Breakeven (+0.3% friction allowance) upon Target 1 execution.

---

## 7. Known Failure Modes
- Low-volume false breakouts in choppy sideways regimes.
- Quarterly corporate earnings announcements within 5 days of entry.

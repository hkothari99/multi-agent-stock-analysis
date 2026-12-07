# Strategy Specification: Classical Setups (PEAD, Bollinger Squeeze, RSI Divergence)
> **Status:** Active / Empirical Baseline Established  
> **Target Horizon:** Event & Volatility Swing (3–15 Days)  
> **Source / Literature:** John Bollinger & Post-Earnings Announcement Drift Literature

---

## 1. Executive Summary & Core Edge
- **Concept:** Exploits volatility compression expansion (Bollinger Band Squeeze) and institutional underreaction to earnings beats.
- **Edge Type:** Quantitative Systematic Rules
- **Benchmark Historical Win Rate:** **37.91%** across 430 historical walk-forward trades.

---

## 2. Qualifying Universe & Liquidity Filters
- **Universe:** Nifty 200 Equities
- **Liquidity Floor:** Daily Turnover >= ₹10 Crore; Daily Volume >= 100,000 shares.
- **Price Floor:** Share price >= ₹50 (No penny stocks).

---

## 3. Setup Pre-Conditions (Watchlist Filter)
1. **Regime Gate:** Nifty 50 (^NSEI) must be trading above its 200-day Simple Moving Average (Bull Regime).
2. **Setup Rules:** Bollinger Bandwidth <= 0.08 (squeeze) followed by upper band breakout with RVOL >= 1.3x OR Bullish RSI divergence at 50 EMA.

---

## 4. Entry Trigger & Execution
- **Trigger:** Bollinger Bandwidth <= 0.08 (squeeze) followed by upper band breakout with RVOL >= 1.3x OR Bullish RSI divergence at 50 EMA.
- **Execution:** Dhan CNC delivery with attached GTT Super-Order triggers.

---

## 5. Stop-Loss & Risk Invariants
- **Initial Stop-Loss:** Stop loss below middle Bollinger Band (20 SMA) or -3.0%.
- **Position Sizing:** Position risk strictly capped at 1.0% of portfolio capital.
- **Minimum R:R Ratio:** Minimum 1:2.0 Risk-to-Reward ratio required.

---

## 6. Exit Mechanics & Target Scaling
- **Target Mechanics:** Exit on target +6% or when daily candle closes back inside Bollinger upper band.
- **Breakeven Ratchet:** Advance Stop-Loss to Breakeven (+0.3% friction allowance) upon Target 1 execution.

---

## 7. Known Failure Modes
- Low-volume false breakouts in choppy sideways regimes.
- Quarterly corporate earnings announcements within 5 days of entry.

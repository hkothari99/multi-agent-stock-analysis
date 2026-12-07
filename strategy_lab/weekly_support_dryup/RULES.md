# Strategy Specification: Weekly Support Retest & Volume Dry-Up Engine
> **Status:** Active / Empirical Baseline Established  
> **Target Horizon:** Support Swing (1–4 Weeks)  
> **Source / Literature:** Richard Wyckoff & Institutional Volume Spread Analysis (VSA)

---

## 1. Executive Summary & Core Edge
- **Concept:** Detects institutional absorption at prior weekly breakout levels accompanied by severe volume drying up (< 0.70x).
- **Edge Type:** Quantitative Systematic Rules
- **Benchmark Historical Win Rate:** **41.79%** across 134 historical walk-forward trades.

---

## 2. Qualifying Universe & Liquidity Filters
- **Universe:** Nifty MidCap 150 & Nifty 100
- **Liquidity Floor:** Daily Turnover >= ₹10 Crore; Daily Volume >= 100,000 shares.
- **Price Floor:** Share price >= ₹50 (No penny stocks).

---

## 3. Setup Pre-Conditions (Watchlist Filter)
1. **Regime Gate:** Nifty 50 (^NSEI) must be trading above its 200-day Simple Moving Average (Bull Regime).
2. **Setup Rules:** Price within 2.5% of prior weekly high (PWH) or 50 SMA; Daily volume <= 0.70x of 20-day average; Bullish reversal wick.

---

## 4. Entry Trigger & Execution
- **Trigger:** Price within 2.5% of prior weekly high (PWH) or 50 SMA; Daily volume <= 0.70x of 20-day average; Bullish reversal wick.
- **Execution:** Dhan CNC delivery with attached GTT Super-Order triggers.

---

## 5. Stop-Loss & Risk Invariants
- **Initial Stop-Loss:** Stop loss 1% below weekly support level.
- **Position Sizing:** Position risk strictly capped at 1.0% of portfolio capital.
- **Minimum R:R Ratio:** Minimum 1:2.0 Risk-to-Reward ratio required.

---

## 6. Exit Mechanics & Target Scaling
- **Target Mechanics:** Target 1 at +7.0%, Target 2 at +14.0%. Move SL to Breakeven once T1 achieved.
- **Breakeven Ratchet:** Advance Stop-Loss to Breakeven (+0.3% friction allowance) upon Target 1 execution.

---

## 7. Known Failure Modes
- Low-volume false breakouts in choppy sideways regimes.
- Quarterly corporate earnings announcements within 5 days of entry.

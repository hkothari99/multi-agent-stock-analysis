# Strategy Specification: Williams %R Oversold Bounce (Larry Williams)
> **Status:** Active / Empirical Baseline Established  
> **Target Horizon:** Mean-Reversion Swing (3–12 Days)  
> **Source / Literature:** Larry Williams ('Long-Term Secrets to Short-Term Trading')

---

## 1. Executive Summary & Core Edge
- **Concept:** Momentum exhaustion reversal identifying precise exhaustion turns in strong ongoing trends.
- **Edge Type:** Quantitative Systematic Rules
- **Benchmark Historical Win Rate:** **38.54%** across 192 historical walk-forward trades.

---

## 2. Qualifying Universe & Liquidity Filters
- **Universe:** Nifty 200 Liquid Stocks
- **Liquidity Floor:** Daily Turnover >= ₹10 Crore; Daily Volume >= 100,000 shares.
- **Price Floor:** Share price >= ₹50 (No penny stocks).

---

## 3. Setup Pre-Conditions (Watchlist Filter)
1. **Regime Gate:** Nifty 50 (^NSEI) must be trading above its 200-day Simple Moving Average (Bull Regime).
2. **Setup Rules:** Williams %R(14) crossing from below -80 to above -80; Price >= 200 SMA * 0.98; RSI between 28 and 58; Volume >= 0.65x 10-day avg.

---

## 4. Entry Trigger & Execution
- **Trigger:** Williams %R(14) crossing from below -80 to above -80; Price >= 200 SMA * 0.98; RSI between 28 and 58; Volume >= 0.65x 10-day avg.
- **Execution:** Dhan CNC delivery with attached GTT Super-Order triggers.

---

## 5. Stop-Loss & Risk Invariants
- **Initial Stop-Loss:** Stop loss at lowest low of prior 14 bars (-3.0% to -4.0%).
- **Position Sizing:** Position risk strictly capped at 1.0% of portfolio capital.
- **Minimum R:R Ratio:** Minimum 1:2.0 Risk-to-Reward ratio required.

---

## 6. Exit Mechanics & Target Scaling
- **Target Mechanics:** Target at +2R (+6% to +8%) or upon Williams %R reaching overbought zone (> -20).
- **Breakeven Ratchet:** Advance Stop-Loss to Breakeven (+0.3% friction allowance) upon Target 1 execution.

---

## 7. Known Failure Modes
- Low-volume false breakouts in choppy sideways regimes.
- Quarterly corporate earnings announcements within 5 days of entry.

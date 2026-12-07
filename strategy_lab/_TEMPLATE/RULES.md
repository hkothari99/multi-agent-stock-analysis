# Strategy Specification: [Strategy Name]
> **Status:** Research / Incubating / Approved / Discontinued  
> **Target Horizon:** Swing (3–15 Days) / Positional (10–30 Days) / Long-Term (6–24 Months)  
> **Source / Reference:** [Author / Book / Paper / Quantitative Concept]

---

## 1. Executive Summary & Core Edge
- **Concept:** Describe the underlying structural market inefficiency or behavioural bias being exploited.
- **Edge Type:** Momentum Breakout / Mean-Reversion Pullback / Volume Dry-Up Accumulation / Institutional Fundamental Compounding.
- **Market Suitability:** Bull Market / Sideways Range / High Volatility / Liquidity Regime.

---

## 2. Qualifying Universe & Liquidity Filters
- **Index Membership:** Nifty 50 / Nifty 100 / Nifty 200 / Liquid SmallCap.
- **Liquidity Floor:** Average Daily Turnover $\ge$ ₹10 Crore; minimum daily traded volume $\ge$ 100,000 shares.
- **Price Floor:** Share price $\ge$ ₹50 (eliminates illiquid penny stocks).

---

## 3. Setup Pre-Conditions (Watchlist Filter)
1. **Regime Gate:** Nifty 50 benchmark above 200 SMA (for long breakouts) or Nifty A/D ratio $\ge 0.70$.
2. **Trend Alignment:** Price > 50 SMA > 200 SMA (or designated trend baseline).
3. **Consolidation / Base:** Tight range contraction (Base Depth $\le 12.0\%$).

---

## 4. Entry Trigger (Execution Invariant)
- **Exact Trigger:** Candle close strictly above breakout level OR confirmed rejection tail at dynamic EMA support.
- **Volume Expansion:** Relative Volume ($\text{RVOL}$) $\ge 1.30\times$ 20-day moving average volume.
- **Execution Order Type:** Dhan GTT Limit Buy / CNC Market on 15:15 IST confirmation.

---

## 5. Stop-Loss & Risk Management
- **Initial Stop-Loss:** Placed at setup bar low or structural swing pivot (max $3.5\%$ risk for swing).
- **Position Sizing:** `Shares = (Portfolio Capital * 0.01) / (Entry - Initial Stop)`. Max allocation $12.5\%$ per trade.
- **Minimum R:R Ratio:** $1:2.0$ minimum required to qualify order.

---

## 6. Exit Mechanics & Target Scaling
- **Target 1 (T1):** Scale out $50\%$ of position at $+1\text{R}$ or predetermined percentage gain.
- **Breakeven Ratchet:** On T1 execution, immediately advance Stop-Loss to `Entry + 0.3%` (covers STT and statutory friction).
- **Target 2 (T2) / Runner:** Trail remaining $50\%$ along rising 10 EMA / 20 EMA until a daily close violates the moving average.
- **Time Stop:** If position fails to show positive progress after 15 trading days, close manually for capital reallocation.

---

## 7. Known Failure Modes & When NOT to Trade
- **Choppy Regimes:** Whipsaw losses when Nifty is rangebound between 50 SMA and 200 SMA.
- **Earnings Season:** Do NOT enter $< 5$ trading days prior to quarterly corporate earnings announcement.
- **Low Liquidity Gap-Downs:** High slippage risk during broader macro panics.

# Risk Limits & Execution Policy — NSE Trading Desk
> **Governance Notice**: This is an immutable, user-owned configuration file. All autonomous agents (Risk Manager, Strategist, Execution Trader, Scanner, Paper Trading Engine) must read and enforce these limits deterministically. Agents are strictly prohibited from altering or overriding these thresholds.

---

## 1. Capital Allocation & Per-Trade Risk

| Parameter | Limit | Enforcement Mechanism |
|---|---|---|
| **Max Risk per Trade** | **1.0%** of Portfolio Capital | Strict position sizing: `Shares = (Portfolio * 0.01) / (Entry - SL)` |
| **Minimum R:R Ratio** | **1:2.0** | Signals with `(T1 - Entry) / (Entry - SL) < 2.0` are rejected |
| **Max Single Position Size** | **12.5%** of Portfolio Equity | Hard allocation ceiling (maximum 8 equal-weight slots) |
| **Default Allocation (Paper)** | **₹10,000** per trade | Standard baseline in forward testing |
| **Max Concurrent Open Swings** | **8 Positions** | Once 8 slots are filled, no new entries until a position is closed |
| **Max Sector Concentration** | **25.0%** of Portfolio Equity | Maximum 2 positions in any single Nifty sector (e.g. IT, Auto, Pharma) |

---

## 2. Market Regime Gating (Macro Filter)

| Metric | Condition | Permitted Actions |
|---|---|---|
| **Nifty 50 vs 200 SMA** | `Close >= SMA200 * 0.98` (**Bull Regime**) | Full speed: All 30 strategies active |
| **Nifty 50 vs 200 SMA** | `Close < SMA200 * 0.98` (**Bear/Correction**) | **VETO on all Breakouts** (52W High, Minervini VCP, Darvas, Thakkar). Only Mean-Reversion (RSI Oversold, Williams %R, Coffee Can) permitted |
| **Nifty Breadth (A/D Ratio)** | `A/D < 0.70` (**Weak Breadth**) | Half position sizing (`0.5%` portfolio risk) |
| **Daily Drawdown Circuit Breaker** | Realized loss `> 2.5%` in a single day | **Trading Freeze**: Kill-switch halts all new buys until next trading day |

---

## 3. Strategy-Specific Execution Thresholds

### Swing Momentum & Breakout
- **Minervini Stage 2 VCP**:
  - Price > SMA50 > SMA200 (Stage 2 confirmed).
  - VCP Base Depth $\le 12.0\%$, RVOL $\ge 1.25\times$.
  - Initial SL capped at $-3.5\%$. Partial profit at $+6.0\%$ (T1) and $+12.0\%$ (T2).
- **Hiren VCP & 10 EMA**:
  - Consolidation depth $\le 12.0\%$, RVOL $\ge 1.30\times$.
  - SL capped at $-3.5\%$.
  - 3-Part Exit: 33% at $+6\%$, 33% at $+12\%$, 34% trailed along rising 10 EMA.
- **52-Week High Breakout**:
  - Within $3.0\%$ of 52-week high with $\ge 35\%$ 12-month momentum.
  - RVOL $\ge 1.50\times$ 20-day average. Price strictly above 50 SMA and 200 SMA.
- **Vijay Thakkar Trend Breakout**:
  - RVOL $\ge 1.20\times$. 20 EMA > 50 EMA > 200 SMA.
  - Breakout candle closes in top 25% of day range.
- **Priyank Sharma 2-Week Inside Bar / Fakeout**:
  - RVOL $\ge 1.30\times$ on breakout day.
  - `inside_bar_weekly = False` default (requires explicit confirmed multi-week range compression).

### Mean Reversion & Pullbacks
- **Linda Raschke Holy Grail (20 EMA)**:
  - $\text{ADX}(14) \ge 32.0$, $+\text{DI} > -\text{DI}$.
  - Price touches or comes within $2.0\%$ of rising 20 EMA.
  - Scale out 50% at $+1\text{R}$, ratchet remaining stop to Breakeven, trail 20 EMA.
- **Larry Williams %R Bounce**:
  - Williams %R(14) crossing up from below $-80$ to above $-80$.
  - $\text{RSI}(14)$ between $28$ and $58$.
  - Price strictly above 200 SMA (regime gated).
- **RSI Oversold 200-SMA Bluechip Bounce**:
  - Nifty 50 or Large-Cap universe only.
  - $\text{RSI}(14) \le 30.0$ while price remains above 200 SMA.

### Long-Term Compounders
- **Coffee Can (High ROCE)**:
  - 10-year ROCE $> 15\%$, 10-year Revenue Growth $> 10\%$.
  - Entry on $-5\%$ to $-10\%$ pullback to 50/100 EMA. Minimum 12-month horizon.
- **Quality Compounder (GARP)**:
  - Debt/Equity $< 0.5$, Operating Margin $> 18\%$.
  - Entry on support dry-up near 200 SMA.

---

## 4. Execution, Slippage & Statutory Friction Schedule

All trades are modeled with realistic Dhan / NSE delivery friction:

```
Gross Return (%)
  - Slippage Margin: 0.25% (Delivery swing) / 0.10% (Intraday)
  - STT (Securities Transaction Tax): 0.10% on Buy + 0.10% on Sell (Delivery)
  - Exchange Turnover Charges: 0.00345% + GST (18%)
  - SEBI Turnover Fee: 0.0001%
  - Stamp Duty: 0.015% on Buy
  - DP Charges: Flat ₹14.75 per scrip on Delivery Sell (Dhan + CDSL + GST)
  - STCG Tax (Section 111A): 20% on net positive gains
------------------------------------------------------------------------
= Net In-Hand Realized P&L (INR / %)
```

---

## 5. Order Execution Standard (Dhan GTT Super-Orders)

- **Zero Naked Orders**: Every entry must immediately attach a GTT Stop-Loss and GTT Target trigger.
- **Breakeven Ratchet**: Once Target 1 is achieved, the Stop-Loss trigger for the remaining position must be adjusted to `Entry Price + 0.3%` (covering statutory friction).
- **Time Stop**: Swing positions that fail to show positive momentum within 15 trading days are systematically evaluated for capital reallocation.

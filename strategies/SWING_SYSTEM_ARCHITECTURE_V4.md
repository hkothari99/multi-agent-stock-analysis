# Advanced Swing Trading Strategies & Master AI System Architecture (v4)
## Comprehensive Technical Manual & Autonomous Agent Execution Blueprint

### 1. Executive Summary & Macro Market Regime Architecture
Swing trading captures short-to-medium-term price momentum (holding duration: 3 trading days to 4 weeks) while filtering out intraday noise and avoiding multi-year capital stagnation.

Institutional markets operate in distinct macro regimes. Capital allocation and strategy selection must strictly adhere to the **Macro Market Regime Triage**:

```mermaid
flowchart TD
    MacroCheck["Macro Regime Triage (Benchmark Nifty 50 / 500)"]
    MacroCheck -->|Index > 50 EMA & Rising 200 EMA| BullRegime["BULL MARKET REGIME: Deploy Breakout, VCP, CRS Momentum, 3 Green Lights, 3:15 PM Delivery"]
    MacroCheck -->|Index Crisscrossing 20/50 EMAs| ChoppyRegime["CHOPPY / RANGE-BOUND REGIME: Deploy 20 EMA Support ('Trend Short'), 44 SMA, Shakeout / Bear Trap; Avoid ATH Breakouts"]
    MacroCheck -->|Index < 200 EMA & Falling 50 EMA| BearRegime["BEAR MARKET REGIME: Deploy Short Swings via SLBM/Futures, 2-Week Inside Bar Fakeouts, Capital Preservation"]

    BullRegime --> RiskFilter["Institutional Risk Gate (1% Max Liquid Risk, R:R >= 1:2, Pre-Earnings Blackout)"]
    ChoppyRegime --> RiskFilter
    BearRegime --> RiskFilter
    RiskFilter --> Execution["Dhan Super Orders / MTF 4x / Trailing SL Execution"]
```

#### Primary System Directives
1. **Core Universe & Liquidity Filtering**:
   - Primary Universe: Nifty 100 / Nifty 150 equity universe or stocks with Market Capitalization $\ge \text{₹20,000 Crore}$ (Mega-Caps: $\ge \text{₹1,00,000 Crore}$).
   - Liquidity Threshold: Average Daily Turnover (ADTV) $\ge \text{₹10 Crore}$; stock price $\ge \text{₹10.00}$.
   - Fundamental Quality Filter: Quarterly Sales & Earnings growth showing strong outperformance ($>20\%$ to $1000\%+$ Y-o-Y / Q-o-Q), institutional sponsorship, or defined industry catalysts.
2. **Dynamic Position Sizing Formula**:
   $$\text{Position Size \%} = \frac{100}{\text{Stop-Loss \%}} \quad \text{capped at 1\% Total Account Equity Risk}$$
3. **Execution Safeguards & Circuit Protections**:
   - Max Portfolio Heat: Total open risk across all active swing trades MUST NOT exceed $4.0\%$ of total account equity.
   - Circuit Band Protection: Avoid opening new positions in stocks locked in upper/lower 5% circuits without continuous liquid depth.
   - Execution Kill-Switch: Halt all trading operations if daily portfolio drawdown reaches $3.0\%$ or overall account drawdown reaches $10.0\%$.

---

### 2. Master Taxonomy of Sixteen (16) Core Swing Strategies

| Strategy | Market Condition | Timeframe | Entry Trigger | Primary Stop-Loss | Target Protocol | Win Rate / Edge |
|---|---|---|---|---|---|---|
| **1. Relative Strength (ScanX + CRS)** | Bull / Uptrend | Daily | 20/50/200 EMA + CRS outperformance | 20 EMA / 50 EMA Crossover | Partial 60% @ 6-11%, trail 40% | High Win Rate (60-65%) |
| **2. BullTrack 3 Green Lights** | Bull / Recovery | Daily | 21 EMA + VWAP bounce + Vol expansion | 3% Swing Low or $1.5\times\text{ATR}$ | 1:2 R:R (50% exit, 50% trail 9 EMA) | High R:R (1:2+) |
| **3. Bhanushali 44 SMA** | Trend Pullback | Daily | Green candle bounce at 44 SMA | Low of confirmation candle | 1:2 & 1:3 R:R | High Simplicity (50-55%) |
| **4. Thakkar Trend Breakout** | Structural Trend | Daily / Weekly | Daily close > Swing High | Entry candle low or swing low | 1:2 to 1:3 R:R | Trend Riding (45-50%) |
| **5. Trend Short (20 EMA)** | Bear / Choppy | Daily | 20/50 Squeeze + 1-3% day gain | Just below 20 EMA (2-3%) | Quick 4-7% profit target | High Win Rate in Bear (70%) |
| **6. Himanshu 5 Entry Leader** | Leader Trend | Daily | 5 Styles (Pivot, Shakeout, Gap, etc.) | Dynamic: $100 / \text{SL}\%$ | Multi-bagger trailing | High Asymmetry (50%) |
| **7. MTF Crowd Trap** | Range / Trap | Wk / Daily / 15m | 15m MSS after Weekly Fakeout | Above/Below extreme wick | 1:1 Partial, Target 2 PWL/PWH | High R:R (1:2 to 1:4) |
| **8. 2-Week Inside Bar** | Compression | Wk / 1-Hour | 1-Hour close past structure level | Low of 1-Hour structure | 1.5R Partial, Target 2 Liquidity Pool | Clean Structure (55%) |
| **9. 3:15 PM Delivery** | Momentum | Daily (3:15 PM) | High Delivery + 20/50 EMA + SuperTrend | Entry candle low or 3% | 1:2 R:R (6% Target) | High Liquidity (60%) |
| **10. Support Retest Dry-Up** | Reversal / Value | Weekly / Daily | 10 EMA Weekly close + Vol dry-up | Below Weekly Support | Trail via Weekly 10 EMA | High Safety (55%) |
| **11. Animesh KISS (55 EMA)** | Trend / Swing | Wk / 1H / 4H | HA Candle + 55 EMA High + MACD | 55 EMA Low Band | 1:3 to 1:4 R:R (Fri Exit) | Systematic (55%) |
| **12. Trendline Pullback** | Trend Pullback | Daily / Weekly | Rejection candle at trendline | Below swing low | 1:2 R:R to S/R barrier | Simple Execution (50-55%) |
| **13. Donchian 20 / ATR** | Systematic | 4-Hour | 20-candle high close (>200 EMA) | $2.5 \times \text{ATR}(14)$ | Trail Breakeven 1:1, hold 1:5+ | Backtested 1.84 Profit Factor |
| **14. Minervini VCP** | Institutional Base | Daily | Final contraction high breakout + Vol | Low of final contraction (3-5%) | Measured move / Stage 2 trail | High Asymmetry (40-50%) |
| **15. Hiren VCP 10 EMA** | High-Beta Trend | Daily | GTT limit order above pivot high | Previous Day Low | 4R Exit (1/3), Trail 10 EMA (2/3) | Asymmetric Compounder |
| **16. Classical (PEAD/Pairs/RSI)** | Special Event | Daily / 4H | Event drift, Divergence, Squeeze | Structural Support / Resistance | 1:2 R:R or Mean Reversion | Specialized Edge |
| **17. Bharat Trader RS Zero-Line** | Benchmark Relative Strength | Daily | RS(N) > 0 vs Nifty + RSI > 50 + SuperTrend Green | Consolidation base support low | 1:2 R:R (Exit 5 EMA / 21 EMA) | Benchmark Outperformance |

---

### 3. Programmatic JSON Schema for AI Agents
Autonomous agents emit the following structured payload upon qualifying swing setups:

```json
{
  "timestamp": "2026-11-13T15:15:00Z",
  "symbol": "BAJAJ-AUTO.NS",
  "strategy_id": "STRAT_HIMANSHU_VCP_PIVOT",
  "timeframe": "DAILY",
  "universe_qualified": true,
  "market_cap_cr": 245000,
  "relative_strength_score": 88.5,
  "technical_parameters": {
    "close_price": 8950.0,
    "ema_20": 8720.0,
    "ema_50": 8410.0,
    "ema_200": 7600.0,
    "adx_14": 26.4,
    "vcp_contraction_count": 3,
    "final_contraction_depth_pct": 3.2
  },
  "trade_execution": {
    "action": "BUY_SUPER_ORDER",
    "entry_price": 8960.0,
    "stop_loss_price": 8670.0,
    "stop_loss_pct": 3.24,
    "target_1_price": 9540.0,
    "target_2_price": 10120.0,
    "calculated_position_size_pct": 30.8,
    "allocated_capital_amount": 308000.0,
    "max_account_risk_pct": 1.0
  }
}
```

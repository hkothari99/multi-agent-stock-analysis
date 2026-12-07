# Advanced Swing Trading Strategies & Master AI System Architecture (v3)
## Comprehensive Technical Manual & Autonomous Agent Execution Blueprint

### 1. Executive Summary & Core Directives
Swing trading represents a systematic quantitative approach to capturing short-to-medium-term price momentum (holding periods spanning 3 trading days to 4 weeks) while filtering out intraday high-frequency noise and avoiding multi-year capital stagnation. 

To automate and systematically execute swing trading across Indian equity (NSE/BSE) and derivative markets, an AI quantitative agent must operate on a deterministic, rule-based, four-stage state engine.

```mermaid
flowchart TD
    Universe["Market Universe: Nifty 100 / 200 / 500 (Market Cap >= ₹20,000 Cr)"]
    --> Stage1["Stage 1: Screener Engine (ScanX / Delivery / MA Alignment / SuperTrend)"]
    Stage1 --> Stage2["Stage 2: Multi-Timeframe Validation (Weekly Context -> Daily Structure -> Lower TF Trigger)"]
    Stage2 --> Stage3["Stage 3: Derivative & Benchmark Confirmation (CRS vs Nifty 50 / F&O Open Interest Build-Up)"]
    Stage3 --> Stage4["Stage 4: Execution Engine (Dhan Super Orders / MTF 4x / Trailing SL & Dynamic Sizing)"]
    Stage4 --> RiskGate{"Risk & Governance Gate (1% Liquid Account Risk Cap, R:R >= 1:2, Pre-Earnings Blackout)"}
    RiskGate -- Passed --> BrokerExecution["Dhan API / NSE Execution"]
    RiskGate -- Rejected --> Quarantine["Audit Log & Signal Quarantine"]
```

#### Primary System Directives
1. **Universe Filtering**: Restrict default long swing trading to liquid, high-market-cap equities ($\text{Market Capitalisation} \ge \text{₹20,000 Crore}$ or Nifty 100/200) to ensure high institutional participation, tight bid-ask spreads, and zero illiquid circuit manipulation.
2. **Absolute Risk Cap**: No single trade shall risk more than $0.5\% \text{ to } 1.0\%$ of total liquid account equity.
3. **Minimum Risk-to-Reward Ratio (R:R)**: Enforce a baseline minimum R:R of $1:2$ for all breakout and pullback setups, increasing to $1:3$ for trend-following and momentum expansion models.
4. **Attribution & Grounding**: Every tactical parameter in this manual is derived directly from empirical trading documentation, broker specifications (Dhan/ScanX), professional masterclasses (Siddharth Bhanushali, Animesh K, Priyank Sharma, Abhijit Paul, Pro Trading School, Rahul Katekar), and technical literature.

---

### 2. Strategy Modules Overview

| Strategy Module | Core Edge & Indicator Stack | Timeframe | Best Market State | Primary Failure Mode |
|---|---|---|---|---|
| **Module 1: 3:15 PM High-Delivery & Trend Alignment** | Delivery $\% \ge 60\% + 20/50$ EMA Bullish Stack + SuperTrend Green & Flat/Rising | Daily / 3:15 PM | Institutional Accumulation | High delivery on down candles (distribution trap) |
| **Module 2: ScanX CRS Momentum** | $\text{Price} > 20 > 50 > 200\text{ EMA} + \text{ADX} \ge 20 + \text{CRS vs Nifty}$ | Daily (5–20 Days) | Strong Trend Expansion | Index reversal / Momentum exhaustion |
| **Module 3: Weekly Support Retest & Volume Dry-Up** | Weekly S/R Retest + Volume $< 20\text{ MA (Dry-Up)} + 10\text{ EMA Reclaim}$ | Weekly / Daily (1–4 Weeks) | Value Dip in Mega-Caps | S/R breakdown on heavy selling volume |
| **Module 4: Multi-Timeframe Crowd Trap & MSS** | Fade PWH/PWL breakout traps + 15m Market Structure Shift (MSS) | Weekly / Daily / 15m | High-Volatility Liquidity Traps | Unstoppable runaway breakout without pullback |
| **Module 5: Siddharth Bhanushali 44 SMA Pullback** | 44 SMA Rising Slope ($\ge 6\text{ bars}$) + Green Reversal Candle + 6-Point Checklist | Daily / Weekly (5–20 Days) | Steady Structural Uptrend | Sideways whipsaw below flat 44 SMA |
| **Module 6: Heikin-Ashi 55 EMA Channel (KISS)** | Weekly HA Trend + 55 EMA High/Low Channel + Dhan Signal MA + MACD | 1H / 4H / Weekly (5–20 Days) | Clean Directional Swings | Range-bound channel chop |
| **Module 7: Trendline Pullback & Top-Down Alignment** | 2–3 Point Trendline Touch + Confirmation Candle + Weekly Top-Down Check | Daily / Weekly (3–15 Days) | Structured Trend Continuation | Premature entry without confirmation candle |

---

### 3. Institutional Risk Governance & Execution Math

#### 1. The 1% Account Risk Rule & Dynamic Position Sizing Formula
Never risk more than $1\%$ of total account capital $C$ on a single trade. The exact share quantity $N$ is calculated as:
$$N = \left\lfloor \frac{C \times \text{Risk Percentage}}{\text{Entry Price} - \text{Stop-Loss Price}} \right\rfloor$$

Where:
- $C$: Total liquid portfolio capital (e.g., ₹10,00,000)
- $\text{Risk Percentage}$: $0.01$ (or $0.005$ for higher volatility assets)
- $\text{Entry Price} - \text{Stop-Loss Price}$: Absolute monetary risk per share

#### 2. Mathematical Expectancy Formula
$$\text{Expectancy } E = (P_{\text{win}} \times \text{Avg Win}) - (P_{\text{loss}} \times \text{Avg Loss}) - \text{Friction}$$
A system with a $40\%$ win rate and a $1:2.5$ R:R delivers an expectancy of:
$$E = (0.40 \times 2.5\text{R}) - (0.60 \times 1.0\text{R}) = 1.00\text{R} - 0.60\text{R} = +0.40\text{R per trade}$$

#### 3. Overnight Gap & Pre-Event Risk Governance
- **Pre-Earnings Blackout**: Automatically block new positions and halve existing risk 24 hours prior to scheduled quarterly earnings releases.
- **Circuit Band Protection**: Never trade equities with tighter than $\pm 10\%$ circuit bands.
- **Margin Trading Facility (MTF)**: Allow up to 4x MTF leverage strictly on Nifty 100 constituents with confirmed CRS outperformance and trailing stops.

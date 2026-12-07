# Data Requirements: [Strategy Name]

## 1. Required Price & Technical Inputs
- **Timeframe:** Daily EOD (End of Day) OHLCV.
- **Minimum History:** 252 trading days (1 full calendar year) to compute 200 SMA, 52W High/Low, and rolling volatility.
- **Indicators Required:**
  - `SMA20`, `SMA50`, `SMA150`, `SMA200`
  - `EMA8`, `EMA10`, `EMA20`, `EMA55`
  - `RSI(14)`
  - `ADX(14)`, `Plus_DI`, `Minus_DI`
  - `RVOL` (Volume vs 20-day rolling average)
  - `SuperTrend(10, 3)`
  - `ATR(14)`

## 2. Fundamental & External Data Bundles (Optional / Strategy-Dependent)
- **ROCE:** Return on Capital Employed (10-year median $\ge 15\%$).
- **Revenue CAGR:** 10-year annual sales growth rate ($\ge 10\%$).
- **Debt-to-Equity:** Long-term leverage $< 0.5$.
- **Institutional Delivery:** NSE Delivery percentage $> 40\%$ on trigger day.

## 3. Benchmark Data
- **Ticker:** `^NSEI` (Nifty 50 Index).
- **Benchmark Series:** 200-day rolling simple moving average for macro regime gating.

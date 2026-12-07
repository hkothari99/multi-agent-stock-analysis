# Data Requirements: Classical Setups (PEAD, Bollinger Squeeze, RSI Divergence)

## Required Market Inputs
- **Timeframe:** Daily EOD (End of Day) OHLCV.
- **Lookback:** Minimum 252 bars (1 year) for moving averages and volatility normalization.
- **Required Indicators:**
  - `SMA20`, `SMA50`, `SMA150`, `SMA200`
  - `EMA8`, `EMA10`, `EMA20`
  - `RSI(14)`, `RVOL`
  - `SuperTrend(10, 3)`
  - Benchmark: `^NSEI` 200 SMA series

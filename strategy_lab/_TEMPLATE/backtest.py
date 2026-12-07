"""
Standalone Backtest Runner Template for Strategy Lab
"""

import os
import sys
import logging
import pandas as pd
import yfinance as yf

# Add repository root to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from backtest_engine import StrategyBacktestRunner, SlippageModel, CommissionModel

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")


def run_benchmark(ticker: str = "RELIANCE.NS", period: str = "2y"):
    """Fetches ticker data and runs standalone strategy backtest."""
    logging.info(f"Downloading history for {ticker} (Period: {period})...")
    df = yf.Ticker(ticker).history(period=period)
    if df.empty or len(df) < 50:
        logging.error(f"Insufficient historical data for {ticker}")
        return

    nifty = yf.Ticker("^NSEI").history(period=period)
    runner = StrategyBacktestRunner(historical_df=df, ticker=ticker, benchmark_df=nifty)

    # Replace with specific strategy method call
    result = runner.run_minervini_swing()
    print("=" * 60)
    print(f"STRATEGY BACKTEST RESULTS: {result.get('strategy_name')}")
    print(f"Ticker: {ticker} | Trades: {result.get('total_trades')}")
    print(f"Gross Win Rate: {result.get('gross_win_rate_pct')}% | Net Win Rate: {result.get('net_win_rate_pct')}%")
    print(f"Gross Expectancy: {result.get('gross_expectancy_pct')}% | Net Expectancy: {result.get('net_expectancy_pct')}%")
    print(f"Profit Factor: {result.get('profit_factor')} | Sharpe: {result.get('sharpe_ratio')}")
    print(f"Max Drawdown: {result.get('max_drawdown_pct')}% | Friction Drag: {result.get('friction_drag_pct')}%")
    print("=" * 60)


if __name__ == "__main__":
    ticker = sys.argv[1] if len(sys.argv) > 1 else "RELIANCE.NS"
    run_benchmark(ticker)

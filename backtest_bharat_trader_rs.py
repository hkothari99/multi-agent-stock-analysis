"""
Historical Backtesting Engine for Benchmark Relative Strength (RS) Zero-Line Strategy (Bharat Trader)
File: backtest_bharat_trader_rs.py

Tests:
1. Model A: Ultra-Short Term Exit (Daily close below 5 EMA)
2. Model B: Standard Swing Exit (Daily close below 21 EMA)
3. Evaluates Win Rate, Profit Factor, Total Trades, Average Holding Period, and Max Drawdown across a liquid universe.
"""

import math
import warnings
from datetime import datetime
import pandas as pd
import numpy as np

warnings.filterwarnings("ignore")
import yfinance as yf

# Liquid Universe across Mega, Large, and High-Growth Mid Caps
UNIVERSE = [
    "RELIANCE.NS", "TCS.NS", "ICICIBANK.NS", "BHARTIARTL.NS", "LT.NS",
    "TVSMOTOR.NS", "MCX.NS", "MOTILALOFS.NS", "CDSL.NS", "TRENT.NS",
    "TITAN.NS", "HAL.NS", "BEL.NS", "DIXON.NS", "BAJAJ-AUTO.NS"
]


def calculate_supertrend(df: pd.DataFrame, period=10, multiplier=3.0) -> pd.Series:
    """Calculates SuperTrend(10, 3) and returns True for Green (Bullish), False for Red."""
    high = df["High"]
    low = df["Low"]
    close = df["Close"]

    # ATR
    tr1 = high - low
    tr2 = (high - close.shift(1)).abs()
    tr3 = (low - close.shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = tr.rolling(period).mean()

    hl2 = (high + low) / 2.0
    upperband = hl2 + (multiplier * atr)
    lowerband = hl2 - (multiplier * atr)

    supertrend = pd.Series(True, index=df.index)
    in_uptrend = True

    for i in range(1, len(df)):
        c_close = close.iloc[i]
        p_close = close.iloc[i - 1]

        if c_close > upperband.iloc[i - 1]:
            in_uptrend = True
        elif c_close < lowerband.iloc[i - 1]:
            in_uptrend = False
        else:
            in_uptrend = supertrend.iloc[i - 1]

        supertrend.iloc[i] = in_uptrend

    return supertrend


def calculate_rsi(series: pd.Series, period=14) -> pd.Series:
    delta = series.diff()
    gain = delta.where(delta > 0, 0.0)
    loss = -delta.where(delta < 0, 0.0)
    avg_gain = gain.rolling(period).mean()
    avg_loss = loss.rolling(period).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    return rsi.fillna(50.0)


def run_backtest():
    print("=" * 115)
    print("HISTORICAL BACKTEST: BHARAT TRADER BENCHMARK RS ZERO-LINE STRATEGY (2025 - 2026)")
    print("=" * 115)

    # 1. Fetch Nifty 50 Benchmark Data
    print("Fetching Nifty 50 (^NSEI) historical benchmark data...")
    nifty = yf.Ticker("^NSEI").history(period="2y")
    if nifty.empty:
        print("Failed to fetch Nifty data")
        return

    nifty_close = nifty["Close"]

    # 2. Run Backtest across Universe for both Exit Models
    trades_model_a = []  # Ultra-Short (5 EMA Exit)
    trades_model_b = []  # Standard Swing (21 EMA Exit)

    # Standard lookback N bars for RS calculation (e.g., 24 to 65 bars)
    N_BARS = 30

    for ticker in UNIVERSE:
        try:
            stock = yf.Ticker(ticker).history(period="2y")
            if stock.empty or len(stock) < 100:
                continue

            # Align timestamps
            common_idx = stock.index.intersection(nifty.index)
            s_df = stock.loc[common_idx].copy()
            n_close = nifty_close.loc[common_idx]

            # Indicators
            s_df["EMA_5"] = s_df["Close"].ewm(span=5, adjust=False).mean()
            s_df["EMA_21"] = s_df["Close"].ewm(span=21, adjust=False).mean()
            s_df["RSI_14"] = calculate_rsi(s_df["Close"], 14)
            s_df["SuperTrend_Green"] = calculate_supertrend(s_df, 10, 3.0)

            # Benchmark Relative Strength Zero-Line: RS(N) = Stock_Ret(N) - Nifty_Ret(N)
            s_ret_n = (s_df["Close"] - s_df["Close"].shift(N_BARS)) / s_df["Close"].shift(N_BARS) * 100.0
            n_ret_n = (n_close - n_close.shift(N_BARS)) / n_close.shift(N_BARS) * 100.0
            s_df["RS_Zero_Line"] = s_ret_n - n_ret_n
            s_df["Prev_RS"] = s_df["RS_Zero_Line"].shift(1)

            # Recent Consolidation Base Low (lowest of last 10 days)
            s_df["Base_Low_10"] = s_df["Low"].rolling(10).min()

            # Entry condition:
            # 1. RS crosses above 0 (or is > 0 and expanding)
            # 2. RSI(14) > 50
            # 3. SuperTrend is Green
            # 4. Close > Open (bullish candle confirmation)
            s_df["Entry_Signal"] = (
                (s_df["RS_Zero_Line"] > 0.0) &
                (s_df["Prev_RS"] <= 0.0) &  # Zero-Line Crossover
                (s_df["RSI_14"] > 50.0) &
                (s_df["SuperTrend_Green"] == True) &
                (s_df["Close"] >= s_df["Open"])
            )

            # Secondary Pullback Entry: RS > 0, SuperTrend Green, RSI > 50, price tests 21 EMA
            s_df["Pullback_Add"] = (
                (s_df["RS_Zero_Line"] > 2.0) &
                (s_df["RSI_14"] > 50.0) &
                (s_df["SuperTrend_Green"] == True) &
                ((s_df["Low"] <= s_df["EMA_21"] * 1.01) & (s_df["Close"] >= s_df["EMA_21"] * 0.99)) &
                (s_df["Close"] > s_df["Open"])
            )

            s_df["Combined_Entry"] = s_df["Entry_Signal"] | s_df["Pullback_Add"]

            # Simulate Model A (5 EMA Exit)
            pos_a = None
            for i in range(N_BARS + 15, len(s_df)):
                row = s_df.iloc[i]
                dt = s_df.index[i]

                if pos_a is None:
                    if row["Combined_Entry"]:
                        entry_p = row["Close"]
                        sl_p = max(row["Base_Low_10"] * 0.99, entry_p * 0.94)  # 6% max risk
                        pos_a = {
                            "ticker": ticker,
                            "entry_date": dt,
                            "entry_price": entry_p,
                            "stop_loss": sl_p,
                            "t1": entry_p + (2.0 * (entry_p - sl_p)),
                            "bars": 0
                        }
                else:
                    pos_a["bars"] += 1
                    c_low = row["Low"]
                    c_close = row["Close"]
                    c_ema5 = row["EMA_5"]

                    # Exit conditions: Hit SL, or Daily Close < 5 EMA
                    hit_sl = c_low <= pos_a["stop_loss"]
                    close_below_5ema = c_close < c_ema5

                    if hit_sl:
                        exit_p = pos_a["stop_loss"]
                        pnl = ((exit_p - pos_a["entry_price"]) / pos_a["entry_price"]) * 100.0
                        trades_model_a.append({**pos_a, "exit_date": dt, "exit_price": exit_p, "pnl": pnl, "reason": "Stop Loss"})
                        pos_a = None
                    elif close_below_5ema and pos_a["bars"] >= 2:
                        exit_p = c_close
                        pnl = ((exit_p - pos_a["entry_price"]) / pos_a["entry_price"]) * 100.0
                        trades_model_a.append({**pos_a, "exit_date": dt, "exit_price": exit_p, "pnl": pnl, "reason": "5 EMA Close"})
                        pos_a = None

            # Simulate Model B (21 EMA Exit - Standard Swing)
            pos_b = None
            for i in range(N_BARS + 15, len(s_df)):
                row = s_df.iloc[i]
                dt = s_df.index[i]

                if pos_b is None:
                    if row["Combined_Entry"]:
                        entry_p = row["Close"]
                        sl_p = max(row["Base_Low_10"] * 0.99, entry_p * 0.94)
                        pos_b = {
                            "ticker": ticker,
                            "entry_date": dt,
                            "entry_price": entry_p,
                            "stop_loss": sl_p,
                            "t1": entry_p + (2.0 * (entry_p - sl_p)),
                            "bars": 0
                        }
                else:
                    pos_b["bars"] += 1
                    c_low = row["Low"]
                    c_close = row["Close"]
                    c_ema21 = row["EMA_21"]

                    # Exit conditions: Hit SL, or Daily Close < 21 EMA
                    hit_sl = c_low <= pos_b["stop_loss"]
                    close_below_21ema = c_close < c_ema21

                    if hit_sl:
                        exit_p = pos_b["stop_loss"]
                        pnl = ((exit_p - pos_b["entry_price"]) / pos_b["entry_price"]) * 100.0
                        trades_model_b.append({**pos_b, "exit_date": dt, "exit_price": exit_p, "pnl": pnl, "reason": "Stop Loss"})
                        pos_b = None
                    elif close_below_21ema and pos_b["bars"] >= 3:
                        exit_p = c_close
                        pnl = ((exit_p - pos_b["entry_price"]) / pos_b["entry_price"]) * 100.0
                        trades_model_b.append({**pos_b, "exit_date": dt, "exit_price": exit_p, "pnl": pnl, "reason": "21 EMA Close"})
                        pos_b = None

        except Exception as e:
            print(f"Error backtesting {ticker}: {e}")

    # 3. Compute Metrics for Model A & Model B
    def compute_stats(trades, name):
        if not trades:
            return None
        df_tr = pd.DataFrame(trades)
        wins = df_tr[df_tr["pnl"] > 0]
        losses = df_tr[df_tr["pnl"] <= 0]

        total_trades = len(df_tr)
        win_rate = (len(wins) / total_trades) * 100.0
        avg_win = wins["pnl"].mean() if not wins.empty else 0.0
        avg_loss = abs(losses["pnl"].mean()) if not losses.empty else 0.0
        gross_profit = wins["pnl"].sum() if not wins.empty else 0.0
        gross_loss = abs(losses["pnl"].sum()) if not losses.empty else 1.0
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else gross_profit
        avg_holding = df_tr["bars"].mean()
        avg_trade_pnl = df_tr["pnl"].mean()

        print(f"\n=======================================================")
        print(f"RESULTS: {name}")
        print(f"=======================================================")
        print(f"Total Completed Trades : {total_trades}")
        print(f"Win Rate               : {win_rate:.2f}% ({len(wins)} Wins / {len(losses)} Losses)")
        print(f"Profit Factor          : {profit_factor:.2f}")
        print(f"Average Return / Trade : {avg_trade_pnl:+.2f}%")
        print(f"Average Win Size       : +{avg_win:.2f}%")
        print(f"Average Loss Size      : -{avg_loss:.2f}%")
        print(f"Win-to-Loss Ratio      : {avg_win / avg_loss:.2f} : 1" if avg_loss > 0 else "N/A")
        print(f"Average Holding Period : {avg_holding:.1f} Trading Days")

        return {
            "name": name,
            "total_trades": total_trades,
            "win_rate": win_rate,
            "profit_factor": profit_factor,
            "avg_trade_pnl": avg_trade_pnl,
            "avg_win": avg_win,
            "avg_loss": avg_loss,
            "avg_holding": avg_holding,
            "trades_df": df_tr
        }

    stats_a = compute_stats(trades_model_a, "MODEL A: ULTRA-SHORT TERM EXIT (5 EMA CLOSE)")
    stats_b = compute_stats(trades_model_b, "MODEL B: STANDARD SWING EXIT (21 EMA CLOSE)")

    return stats_a, stats_b


if __name__ == "__main__":
    run_backtest()

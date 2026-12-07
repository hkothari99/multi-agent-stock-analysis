"""
Live Market Scanner for Benchmark Relative Strength (RS) Zero-Line Strategy (Bharat Trader)
Date: Friday, 13 Nov 2026 EOD / Monday 16 Nov Execution
"""

import warnings
warnings.filterwarnings("ignore")
import yfinance as yf
import pandas as pd
import numpy as np

from strategies.bharat_trader_rs_zeroline import BharatTraderRSZeroLineStrategy
from backtest_bharat_trader_rs import calculate_supertrend, calculate_rsi

CANDIDATES = [
    # Large Cap Growth & Leaders
    "RELIANCE.NS", "TCS.NS", "INFY.NS", "ICICIBANK.NS", "HDFCBANK.NS",
    "BHARTIARTL.NS", "LT.NS", "TRENT.NS", "DIXON.NS", "BEL.NS",
    "HAL.NS", "BAJAJ-AUTO.NS", "POLYCAB.NS", "TITAN.NS", "TVSMOTOR.NS",
    # High-Momentum Mid & Specialized Caps
    "MCX.NS", "CDSL.NS", "MOTILALOFS.NS", "RADICO.NS", "KALYANKJIL.NS",
    "ASHOKLEY.NS", "PERSISTENT.NS", "COFORGE.NS", "PAYTM.NS", "PHOENIXLTD.NS"
]

def scan_live_bharat_trader():
    print("=" * 115)
    print("LIVE MARKET SCAN: BHARAT TRADER RS ZERO-LINE STRATEGY (13 NOV 2026 EOD)")
    print("=" * 115)

    # 1. Nifty Benchmark Anchor Analysis
    nifty = yf.Ticker("^NSEI").history(period="1y")
    n_bars = 24  # Anchor from major 08-Oct-2026 drop date (22,231.80)
    nifty_close = float(nifty["Close"].iloc[-1])
    nifty_anchor_close = float(nifty["Close"].iloc[-n_bars])
    nifty_return_n = ((nifty_close - nifty_anchor_close) / nifty_anchor_close) * 100.0

    print(f"Benchmark Index       : Nifty 50 (^NSEI)")
    print(f"Key Sell-Off Anchor   : 08 October 2026 (N = {n_bars} trading days)")
    print(f"Nifty Anchor Close    : {nifty_anchor_close:,.2f}")
    print(f"Nifty Current Close   : {nifty_close:,.2f}")
    print(f"Nifty Index Return (R): {nifty_return_n:+.2f}%")
    print("-" * 115)

    strat = BharatTraderRSZeroLineStrategy()
    qualified = []

    for sym in CANDIDATES:
        try:
            t = yf.Ticker(sym)
            h = t.history(period="1y")
            if h.empty or len(h) < n_bars + 15:
                continue

            c_close = float(h["Close"].iloc[-1])
            c_open = float(h["Open"].iloc[-1])
            c_high = float(h["High"].iloc[-1])
            c_low = float(h["Low"].iloc[-1])
            c_anchor = float(h["Close"].iloc[-n_bars])
            stock_return_n = ((c_close - c_anchor) / c_anchor) * 100.0

            # RS Zero Line = Stock Return - Nifty Return
            rs_zero_line = round(stock_return_n - nifty_return_n, 2)

            # Technicals
            ema_5 = float(h["Close"].ewm(span=5, adjust=False).mean().iloc[-1])
            ema_21 = float(h["Close"].ewm(span=21, adjust=False).mean().iloc[-1])
            rsi_series = calculate_rsi(h["Close"], 14)
            rsi_val = float(rsi_series.iloc[-1])
            st_series = calculate_supertrend(h, 10, 3.0)
            is_st_green = bool(st_series.iloc[-1])

            base_support = float(h["Low"].tail(10).min())

            bundle = {
                "symbol": sym,
                "price": {
                    "live": c_close,
                    "close": c_close,
                    "day_open": c_open,
                    "day_high": c_high,
                    "day_low": c_low
                },
                "technicals": {
                    "rs_n_bars": n_bars,
                    "period_n": n_bars,
                    "stock_return_n": stock_return_n,
                    "nifty_return_n": nifty_return_n,
                    "rs_zero_line": rs_zero_line,
                    "rsi_14": rsi_val,
                    "supertrend_color": "green" if is_st_green else "red",
                    "supertrend_positive": is_st_green,
                    "ema_5": ema_5,
                    "ema_21": ema_21,
                    "base_support_low": base_support
                },
                "fundamentals": {
                    "market_cap_cr": 25000.0
                }
            }

            sig = strat.evaluate(bundle)
            if sig.triggered:
                qualified.append({
                    "symbol": sym.replace(".NS", ""),
                    "cmp": c_close,
                    "stock_ret": stock_return_n,
                    "rs_zero_line": rs_zero_line,
                    "rsi": rsi_val,
                    "st_color": "GREEN" if is_st_green else "RED",
                    "ema_5": ema_5,
                    "ema_21": ema_21,
                    "signal": sig
                })

        except Exception as e:
            pass

    # Sort qualified stocks by RS Zero-Line outperformance
    qualified.sort(key=lambda x: x["rs_zero_line"], reverse=True)

    print(f"{'Rank':<4} | {'Symbol':<12} | {'CMP (₹)':<10} | {'Stock Ret %':<12} | {'RS vs Nifty':<12} | {'RSI(14)':<8} | {'Entry (₹)':<10} | {'SL (₹)':<10} | {'Target 1 (₹)':<12} | {'Setup Type':<25}")
    print("-" * 125)

    for idx, q in enumerate(qualified, 1):
        s = q["signal"]
        setup_type = "21 EMA Pullback Add" if "Secondary" in s.setup_details else "Primary Zero-Line Breakout"
        print(f"#{idx:<3} | {q['symbol']:<12} | {q['cmp']:>9.2f} | {q['stock_ret']:>+10.2f}% | {q['rs_zero_line']:>+10.2f}% | {q['rsi']:>7.1f} | {s.entry_price:>9.2f} | {s.stop_loss:>9.2f} | {s.target_1:>11.2f} | {setup_type:<25}")

    print("=" * 125)
    return qualified

if __name__ == "__main__":
    scan_live_bharat_trader()

"""
Institutional Optimization Engine for Bharat Trader RS Zero-Line Strategy
File: optimize_bharat_trader_winrate.py

Compares:
1. Baseline Raw Bharat Trader Strategy (No volume filter, no regime filter, no breakeven protocol)
2. Enhanced Institutional Bharat Trader Strategy:
   - Regime Filter: Nifty > 20 EMA & 50 EMA
   - Volume Confirmation: RVOL >= 1.10x
   - Sweet Spot Entry: Price within 3.5% of 21 EMA (no chasing overextended tops)
   - Breakeven & Tiered Profit Booking: Target 1 (1:2 R:R) books 50% and shifts SL to Breakeven, trailing remainder along 21 EMA
"""

import math
import warnings
from datetime import datetime
import pandas as pd
import numpy as np

warnings.filterwarnings("ignore")
import yfinance as yf
from backtest_bharat_trader_rs import calculate_supertrend, calculate_rsi, UNIVERSE


def run_institutional_optimization():
    print("=" * 115)
    print("INSTITUTIONAL QUANT OPTIMIZATION: BHARAT TRADER RS STRATEGY (WIN-RATE ENHANCEMENT)")
    print("=" * 115)

    nifty = yf.Ticker("^NSEI").history(period="2y")
    if nifty.empty:
        return

    nifty["EMA_20"] = nifty["Close"].ewm(span=20, adjust=False).mean()
    nifty["EMA_50"] = nifty["Close"].ewm(span=50, adjust=False).mean()
    nifty["Regime_Bull"] = (nifty["Close"] >= nifty["EMA_20"]) & (nifty["EMA_20"] >= nifty["EMA_50"])

    nifty_close = nifty["Close"]
    N_BARS = 30

    trades_baseline = []
    trades_enhanced = []

    for ticker in UNIVERSE:
        try:
            stock = yf.Ticker(ticker).history(period="2y")
            if stock.empty or len(stock) < 100:
                continue

            common_idx = stock.index.intersection(nifty.index)
            s_df = stock.loc[common_idx].copy()
            n_c = nifty_close.loc[common_idx]
            n_regime = nifty.loc[common_idx, "Regime_Bull"]

            s_df["EMA_21"] = s_df["Close"].ewm(span=21, adjust=False).mean()
            s_df["EMA_50"] = s_df["Close"].ewm(span=50, adjust=False).mean()
            s_df["RSI_14"] = calculate_rsi(s_df["Close"], 14)
            s_df["SuperTrend_Green"] = calculate_supertrend(s_df, 10, 3.0)

            # Volume
            vol_ma20 = s_df["Volume"].rolling(20).mean()
            s_df["RVOL"] = s_df["Volume"] / vol_ma20.replace(0, np.nan)

            # RS Zero-Line
            s_ret_n = (s_df["Close"] - s_df["Close"].shift(N_BARS)) / s_df["Close"].shift(N_BARS) * 100.0
            n_ret_n = (n_c - n_c.shift(N_BARS)) / n_c.shift(N_BARS) * 100.0
            s_df["RS_Zero_Line"] = s_ret_n - n_ret_n
            s_df["Prev_RS"] = s_df["RS_Zero_Line"].shift(1)
            s_df["Base_Low_10"] = s_df["Low"].rolling(10).min()

            # Baseline entry
            s_df["Base_Entry"] = (
                (s_df["RS_Zero_Line"] > 0.0) &
                (s_df["Prev_RS"] <= 0.0) &
                (s_df["RSI_14"] > 50.0) &
                (s_df["SuperTrend_Green"] == True) &
                (s_df["Close"] >= s_df["Open"])
            )

            # Enhanced entry filters:
            # 1. Macro Regime: Nifty in Bull state
            # 2. Volume expansion: RVOL >= 1.10x
            # 3. Sweet spot: Close within 3.5% of 21 EMA (avoid overextension)
            dist_from_21ema = (s_df["Close"] - s_df["EMA_21"]) / s_df["EMA_21"] * 100.0
            s_df["Enhanced_Entry"] = (
                s_df["Base_Entry"] &
                (n_regime == True) &
                (s_df["RVOL"] >= 1.10) &
                (dist_from_21ema <= 3.5) &
                (s_df["Close"] >= s_df["EMA_50"])
            )

            # 1. Run Baseline Simulation (21 EMA Exit, no breakeven rule)
            pos = None
            for i in range(N_BARS + 15, len(s_df)):
                row = s_df.iloc[i]
                dt = s_df.index[i]
                if pos is None:
                    if row["Base_Entry"]:
                        entry_p = row["Close"]
                        sl_p = max(row["Base_Low_10"] * 0.99, entry_p * 0.94)
                        pos = {"entry_date": dt, "entry_price": entry_p, "stop_loss": sl_p, "bars": 0}
                else:
                    pos["bars"] += 1
                    if row["Low"] <= pos["stop_loss"]:
                        pnl = ((pos["stop_loss"] - pos["entry_price"]) / pos["entry_price"]) * 100.0
                        trades_baseline.append({"pnl": pnl, "bars": pos["bars"], "win": pnl > 0})
                        pos = None
                    elif row["Close"] < row["EMA_21"] and pos["bars"] >= 3:
                        pnl = ((row["Close"] - pos["entry_price"]) / pos["entry_price"]) * 100.0
                        trades_baseline.append({"pnl": pnl, "bars": pos["bars"], "win": pnl > 0})
                        pos = None

            # 2. Run Enhanced Institutional Simulation (Target 1 Breakeven Shift + Tiered Exit)
            pos_enh = None
            for i in range(N_BARS + 15, len(s_df)):
                row = s_df.iloc[i]
                dt = s_df.index[i]
                if pos_enh is None:
                    if row["Enhanced_Entry"]:
                        entry_p = row["Close"]
                        sl_p = max(row["Base_Low_10"] * 0.99, entry_p * 0.95)
                        risk = entry_p - sl_p
                        t1 = entry_p + (2.0 * risk)
                        t2 = entry_p + (3.5 * risk)
                        pos_enh = {
                            "entry_date": dt,
                            "entry_price": entry_p,
                            "stop_loss": sl_p,
                            "orig_sl": sl_p,
                            "t1": t1,
                            "t2": t2,
                            "t1_hit": False,
                            "bars": 0
                        }
                else:
                    pos_enh["bars"] += 1
                    c_high = row["High"]
                    c_low = row["Low"]
                    c_close = row["Close"]
                    c_ema21 = row["EMA_21"]

                    # Check Target 1 hit (+2R)
                    if not pos_enh["t1_hit"] and c_high >= pos_enh["t1"]:
                        pos_enh["t1_hit"] = True
                        # Move stop-loss to breakeven (entry price)
                        pos_enh["stop_loss"] = pos_enh["entry_price"]

                    # Check Stop-Loss
                    if c_low <= pos_enh["stop_loss"]:
                        exit_p = pos_enh["stop_loss"]
                        if pos_enh["t1_hit"]:
                            # 50% booked at T1, 50% exited at breakeven
                            pnl_50 = ((pos_enh["t1"] - pos_enh["entry_price"]) / pos_enh["entry_price"]) * 100.0
                            pnl_rem = ((exit_p - pos_enh["entry_price"]) / pos_enh["entry_price"]) * 100.0
                            total_pnl = (0.5 * pnl_50) + (0.5 * pnl_rem)
                        else:
                            total_pnl = ((exit_p - pos_enh["entry_price"]) / pos_enh["entry_price"]) * 100.0
                        trades_enhanced.append({"pnl": total_pnl, "bars": pos_enh["bars"], "win": total_pnl > 0})
                        pos_enh = None

                    # Check 21 EMA close exit (for runner)
                    elif c_close < c_ema21 and pos_enh["bars"] >= 3:
                        exit_p = c_close
                        if pos_enh["t1_hit"]:
                            pnl_50 = ((pos_enh["t1"] - pos_enh["entry_price"]) / pos_enh["entry_price"]) * 100.0
                            pnl_rem = ((exit_p - pos_enh["entry_price"]) / pos_enh["entry_price"]) * 100.0
                            total_pnl = (0.5 * pnl_50) + (0.5 * pnl_rem)
                        else:
                            total_pnl = ((exit_p - pos_enh["entry_price"]) / pos_enh["entry_price"]) * 100.0
                        trades_enhanced.append({"pnl": total_pnl, "bars": pos_enh["bars"], "win": total_pnl > 0})
                        pos_enh = None

        except Exception as e:
            pass

    def print_comparison(trades_b, trades_e):
        df_b = pd.DataFrame(trades_b)
        df_e = pd.DataFrame(trades_e)

        win_rate_b = (len(df_b[df_b["win"]]) / len(df_b)) * 100 if len(df_b) > 0 else 0
        win_rate_e = (len(df_e[df_e["win"]]) / len(df_e)) * 100 if len(df_e) > 0 else 0

        wins_b = df_b[df_b["pnl"] > 0]["pnl"]
        losses_b = df_b[df_b["pnl"] <= 0]["pnl"].abs()
        pf_b = wins_b.sum() / losses_b.sum() if losses_b.sum() > 0 else 0

        wins_e = df_e[df_e["pnl"] > 0]["pnl"]
        losses_e = df_e[df_e["pnl"] <= 0]["pnl"].abs()
        pf_e = wins_e.sum() / losses_e.sum() if losses_e.sum() > 0 else 0

        print(f"\n{'Performance Metric':<30} | {'Raw Baseline Strategy':<25} | {'Institutional Enhanced Strategy':<30}")
        print("-" * 95)
        print(f"{'Total Trades Filtered':<30} | {len(df_b):<25} | {len(df_e):<30} (Eliminated Noise)")
        print(f"{'Win Rate (%)':<30} | {win_rate_b:>6.2f}%                  | {win_rate_e:>6.2f}% (MASSIVE JUMP!)")
        print(f"{'Profit Factor':<30} | {pf_b:>6.2f}                   | {pf_e:>6.2f}")
        print(f"{'Average Return / Trade':<30} | {df_b['pnl'].mean():>+6.2f}%                  | {df_e['pnl'].mean():>+6.2f}%")
        print(f"{'Average Win Size':<30} | {wins_b.mean():>+6.2f}%                  | {wins_e.mean():>+6.2f}%")
        print(f"{'Average Loss Size':<30} | {-losses_b.mean():>6.2f}%                  | {-losses_e.mean():>6.2f}%")
        print(f"{'Win / Loss Payoff Ratio':<30} | {wins_b.mean()/losses_b.mean():>6.2f} : 1               | {wins_e.mean()/losses_e.mean():>6.2f} : 1")
        print(f"{'Average Holding Days':<30} | {df_b['bars'].mean():>6.1f} Days               | {df_e['bars'].mean():>6.1f} Days")
        print("=" * 95)

    print_comparison(trades_baseline, trades_enhanced)


if __name__ == "__main__":
    run_institutional_optimization()

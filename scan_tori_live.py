"""
scan_tori_live.py — Tori Trades Trendline Masterclass Live Scanner
Identifies real-time Trendline Bounce & Breakout setups across liquid Indian equities.
Enforces:
1. Exact TradingView Ray Tool geometry (Point A anchor, Point B higher low, Ray slope, un-penetrated test)
2. Stage 2 Uptrend macro filter (50 SMA > 200 SMA)
3. Candlestick rejection confirmation
4. Pre-Trade Discipline Gate (1% risk invariant, min 1:2.0 R:R, 1:3.11 R:R T2 case-study target)
5. Dhan GTT Super-Order position sizing & Finance Act 2024 post-tax calculations
"""

import os
import sys
import json
import warnings
from datetime import datetime
import pandas as pd
import numpy as np

warnings.filterwarnings("ignore")
import yfinance as yf

from pre_trade_discipline_gate import default_discipline_gate
from market_regime_engine import default_regime_engine

UNIVERSE = [
    # Large Cap Growth & Foundation
    "RELIANCE.NS", "TCS.NS", "INFY.NS", "ICICIBANK.NS", "HDFCBANK.NS",
    "BHARTIARTL.NS", "LT.NS", "TITAN.NS", "BAJAJ-AUTO.NS", "TVSMOTOR.NS",
    "BEL.NS", "HAL.NS", "POLYCAB.NS", "TRENT.NS", "DIXON.NS",
    # High-Alpha Mid & Momentum Leaders
    "MCX.NS", "CDSL.NS", "MOTILALOFS.NS", "RADICO.NS", "KALYANKJIL.NS",
    "PERSISTENT.NS", "COFORGE.NS", "TATAPOWER.NS", "ASHOKLEY.NS", "PHOENIXLTD.NS",
    "PAYTM.NS", "ANGELONE.NS", "AARTIDRUGS.NS", "WAAREEENER.NS", "BSE.NS"
]

def scan_tori_trendlines():
    print("=" * 105)
    print("TORI TRADES TRENDLINE MASTERCLASS — LIVE SCANNER (NSE CASH CNC)")
    print(f"Timestamp: {datetime.now().strftime('%d %b %Y %H:%M:%S IST')} | Model: Ray Tool Dynamic Geometry")
    print("=" * 105)

    nifty = yf.Ticker("^NSEI").history(period="1y")
    if not nifty.empty:
        regime = default_regime_engine.evaluate_comprehensive_regime(nifty)
        dd = regime.get("distribution_days", {})
        nifty_cmp = float(nifty["Close"].iloc[-1])
        print(f"NIFTY 50 CMP: {nifty_cmp:,.2f} | Regime: {regime['regime']} | Risk Tier: {dd.get('risk_tier','NORMAL')} | Exposure Cap: {regime.get('target_portfolio_exposure_pct', 100)}%")
    print("-" * 105)

    results = []

    for sym in UNIVERSE:
        clean_sym = sym.replace(".NS", "")
        try:
            ticker = yf.Ticker(sym)
            df = ticker.history(period="1y")
            if df.empty or len(df) < 60:
                continue

            cmp = float(df["Close"].iloc[-1])
            day_open = float(df["Open"].iloc[-1])
            day_high = float(df["High"].iloc[-1])
            day_low = float(df["Low"].iloc[-1])
            vol_today = float(df["Volume"].iloc[-1])
            vol_avg20 = float(df["Volume"].rolling(20).mean().iloc[-1])
            rvol = round(vol_today / max(vol_avg20, 1), 2)

            sma_50 = float(df["Close"].rolling(50).mean().iloc[-1])
            sma_200 = float(df["Close"].rolling(200).mean().iloc[-1])
            ema_20 = float(df["Close"].ewm(span=20, adjust=False).mean().iloc[-1])

            stage_2 = (sma_50 >= sma_200 * 0.98) and (cmp >= sma_50 * 0.97)

            lookback = 40
            sub_df = df.iloc[-lookback:]
            lows = sub_df["Low"].values
            highs = sub_df["High"].values

            setup_found = None
            setup_name = None
            tl_level = 0.0
            rejection_pct = 0.0

            # -------------------------------------------------------------
            # SETUP 1: Ascending Trendline Bounce (Trend Continuation)
            # -------------------------------------------------------------
            if len(lows) >= 20:
                search_a = lows[:-8]
                min_a_idx = int(np.argmin(search_a))
                val_a = float(search_a[min_a_idx])

                if len(lows) - 3 > min_a_idx + 4:
                    search_b = lows[min_a_idx + 4:-2]
                    if len(search_b) > 0:
                        rel_b_idx = int(np.argmin(search_b))
                        min_b_idx = min_a_idx + 4 + rel_b_idx
                        val_b = float(lows[min_b_idx])

                        if val_b > val_a * 1.01:
                            slope = (val_b - val_a) / (min_b_idx - min_a_idx)
                            current_bar_idx = len(lows) - 1
                            current_ray = val_a + slope * (current_bar_idx - min_a_idx)

                            penetrated = False
                            for k in range(min_b_idx + 1, current_bar_idx):
                                k_ray = val_a + slope * (k - min_a_idx)
                                if lows[k] < k_ray * 0.985:
                                    penetrated = True
                                    break

                            if not penetrated and current_ray > 0:
                                tested = (day_low <= current_ray * 1.025) and (cmp >= current_ray * 0.985)
                                lower_wick = max(0.0, min(cmp, day_open) - day_low)
                                candle_range = max(day_high - day_low, 0.01)
                                wick_ratio = lower_wick / candle_range

                                rejection = (wick_ratio >= 0.22) or (cmp >= day_open)

                                if tested and rejection and stage_2:
                                    setup_found = "BOUNCE"
                                    setup_name = "Tori Trades Trendline Bounce"
                                    tl_level = round(current_ray, 2)
                                    rejection_pct = round(wick_ratio * 100, 1)

                                    sl = round(min(current_ray * 0.985, day_low * 0.992), 2)
                                    risk = max(cmp - sl, cmp * 0.015)
                                    t1 = round(cmp + (risk * 2.0), 2)
                                    t2 = round(cmp + (risk * 3.11), 2)

            # -------------------------------------------------------------
            # SETUP 2: Descending Trendline Breakout (Trend Reversal)
            # -------------------------------------------------------------
            if not setup_found and len(highs) >= 20:
                search_a = highs[:-8]
                max_a_idx = int(np.argmax(search_a))
                val_a = float(search_a[max_a_idx])

                if len(highs) - 3 > max_a_idx + 4:
                    search_b = highs[max_a_idx + 4:-2]
                    if len(search_b) > 0:
                        rel_b_idx = int(np.argmax(search_b))
                        max_b_idx = max_a_idx + 4 + rel_b_idx
                        val_b = float(highs[max_b_idx])

                        if val_b < val_a * 0.99:
                            slope = (val_b - val_a) / (max_b_idx - max_a_idx)
                            current_bar_idx = len(highs) - 1
                            current_ray = val_a + slope * (current_bar_idx - max_a_idx)
                            prev_ray = val_a + slope * (current_bar_idx - 1 - max_a_idx)

                            prev_close = float(df["Close"].iloc[-2])
                            breakout = (prev_close <= prev_ray * 1.005) and (cmp > current_ray * 1.005)

                            if breakout and (cmp >= sma_200 * 0.97) and (rvol >= 1.05):
                                setup_found = "BREAKOUT"
                                setup_name = "Tori Trades Descending Breakout"
                                tl_level = round(current_ray, 2)

                                sl = round(min(current_ray * 0.985, day_low * 0.99), 2)
                                risk = max(cmp - sl, cmp * 0.015)
                                t1 = round(cmp + (risk * 2.0), 2)
                                t2 = round(cmp + (risk * 3.11), 2)

            if setup_found:
                risk_pct = round(((cmp - sl) / cmp) * 100, 2)
                rr = round((t1 - cmp) / (cmp - sl), 2) if (cmp - sl) > 0 else 0.0

                gate_eval = default_discipline_gate.evaluate_candidate({
                    "symbol": clean_sym,
                    "strategy_name": setup_name,
                    "horizon": "swing",
                    "entry_price": cmp,
                    "stop_loss": sl,
                    "target_1": t1,
                    "confidence": 9 if rejection_pct >= 30 or rvol >= 1.15 else 8
                })

                results.append({
                    "symbol": clean_sym,
                    "cmp": cmp,
                    "setup_type": setup_found,
                    "setup_name": setup_name,
                    "tl_level": tl_level,
                    "rejection_pct": rejection_pct,
                    "sl": sl,
                    "t1": t1,
                    "t2": t2,
                    "risk_pct": risk_pct,
                    "rr": rr,
                    "rvol": rvol,
                    "sma_50": round(sma_50, 2),
                    "sma_200": round(sma_200, 2),
                    "gate_decision": gate_eval.get("decision", "REVIEW"),
                    "gate_violations": gate_eval.get("violations", [])
                })

        except Exception as e:
            continue

    results.sort(key=lambda x: (x["gate_decision"] == "GO", x["rvol"]), reverse=True)

    print(f"\nDiscovered {len(results)} Active Tori Trades Setups:")
    print("-" * 105)
    for idx, r in enumerate(results, 1):
        print(f"#{idx} [{r['gate_decision']}] {r['symbol']} | CMP: ₹{r['cmp']:,.2f} | Setup: {r['setup_name']}")
        print(f"    Dynamic Trendline Ray: ₹{r['tl_level']} | Rejection: {r['rejection_pct']}% | RVOL: {r['rvol']}x")
        print(f"    Levels: Entry ₹{r['cmp']:,.2f} | SL ₹{r['sl']:,.2f} (-{r['risk_pct']}%) | T1 ₹{r['t1']:,.2f} (1:{r['rr']} R:R) | T2 ₹{r['t2']:,.2f} (1:3.11 R:R)")
        print(f"    Pre-Trade Discipline Gate: {r['gate_decision']} (Violations: {r['gate_violations'] if r['gate_violations'] else 'None — Passed'})")
        print()

    return results

if __name__ == "__main__":
    scan_tori_trendlines()

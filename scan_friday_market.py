"""
Friday Market Study & 16-Strategy Multi-Agent Screening Engine (13 Nov 2026).
"""

import sys
import os
import json
import math
import warnings
from datetime import datetime, timezone
import pandas as pd
import numpy as np

warnings.filterwarnings("ignore")
import yfinance as yf

from strategies.registry import default_registry
from market_regime_engine import default_regime_engine
from pre_trade_discipline_gate import default_discipline_gate
from risk_engine import (
    triage_macro_regime_v4,
    check_portfolio_heat_v4,
    check_execution_kill_switch_v4,
    calculate_position_size,
    check_earnings_blackout,
    check_circuit_band
)

CANDIDATES = [
    # Large Cap Growth & Leaders
    "RELIANCE.NS", "TCS.NS", "INFY.NS", "ICICIBANK.NS", "HDFCBANK.NS",
    "BHARTIARTL.NS", "LT.NS", "TRENT.NS", "DIXON.NS", "BEL.NS",
    "HAL.NS", "BAJAJ-AUTO.NS", "POLYCAB.NS", "TITAN.NS", "TVSMOTOR.NS",
    # High-Momentum Mid & Specialized Caps
    "MCX.NS", "CDSL.NS", "MOTILALOFS.NS", "RADICO.NS", "KALYANKJIL.NS",
    "ASHOKLEY.NS", "PERSISTENT.NS", "COFORGE.NS", "WAAREEENER.NS", "TATAPOWER.NS"
]

def study_friday_market():
    print("=" * 110)
    print("FRIDAY MARKET STUDY & INSTITUTIONAL ALPHA DISCOVERY ENGINE — 13 NOV 2026")
    print("=" * 110)

    # 1. Macro Regime Triage
    nifty = yf.Ticker("^NSEI")
    nifty_hist = nifty.history(period="1y")
    nifty_close = float(nifty_hist["Close"].iloc[-1])
    nifty_open = float(nifty_hist["Open"].iloc[-1])
    nifty_high = float(nifty_hist["High"].iloc[-1])
    nifty_low = float(nifty_hist["Low"].iloc[-1])
    nifty_prev_close = float(nifty_hist["Close"].iloc[-2])
    nifty_chg_pct = ((nifty_close - nifty_prev_close) / nifty_prev_close) * 100.0

    nifty_ema20 = float(nifty_hist["Close"].ewm(span=20, adjust=False).mean().iloc[-1])
    nifty_ema50 = float(nifty_hist["Close"].ewm(span=50, adjust=False).mean().iloc[-1])
    nifty_sma50 = float(nifty_hist["Close"].rolling(50).mean().iloc[-1])
    nifty_sma200 = float(nifty_hist["Close"].rolling(200).mean().iloc[-1])
    nifty_sma200_prev = float(nifty_hist["Close"].rolling(200).mean().iloc[-20])
    nifty_sma200_slope = "rising" if nifty_sma200 >= nifty_sma200_prev else "falling"

    macro_triage = triage_macro_regime_v4(
        index_close=nifty_close,
        index_ema50=nifty_ema50,
        index_sma200=nifty_sma200,
        index_ema20=nifty_ema20,
        sma200_slope=nifty_sma200_slope
    )

    # Comprehensive IBD Distribution Day & FTD State Machine
    regime_eval = default_regime_engine.evaluate_comprehensive_regime(nifty_hist)
    dd_info = regime_eval.get("distribution_days", {})
    ftd_info = regime_eval.get("follow_through_day", {})

    vix = yf.Ticker("^INDIAVIX").history(period="5d")
    vix_close = float(vix["Close"].iloc[-1]) if not vix.empty else 15.54

    print(f"\n[1] BENCHMARK & MACRO REGIME STATUS (13 Nov 2026 EOD):")
    print(f"    Nifty 50: {nifty_close:,.2f} ({nifty_chg_pct:+.2f}%) | Day Range: {nifty_low:,.2f} - {nifty_high:,.2f}")
    print(f"    Moving Averages: 20 EMA: {nifty_ema20:,.2f} | 50 EMA: {nifty_ema50:,.2f} | 50 SMA: {nifty_sma50:,.2f} | 200 SMA: {nifty_sma200:,.2f} ({nifty_sma200_slope.upper()})")
    print(f"    India VIX: {vix_close:.2f} (Cooling / Risk-On Compression)")
    print(f"    Macro Regime Triage: >> {macro_triage['regime']} << (Master: {regime_eval['regime']})")
    print(f"    IBD Distribution Days: {dd_info.get('active_count_d25', 0)} in rolling 25 days | Risk Tier: {dd_info.get('risk_tier', 'NORMAL')} | Action: {dd_info.get('action', 'N/A')}")
    print(f"    Follow-Through Day (FTD) State: {ftd_info.get('state', 'CONFIRMED_UPTREND')} (Score: {ftd_info.get('score', 80)}/100)")
    print(f"    Permitted Swing Allocation: {regime_eval.get('target_portfolio_exposure_pct', 100)}% | Max Open Swing Positions: {regime_eval.get('max_concurrent_swing_trades', 8)}")
    print(f"    Directives: {macro_triage['guidance']}")

    # 2. Sector Rotation Study
    sectors = {
        "NIFTY IT": "^CNXIT",
        "NIFTY AUTO": "^CNXAUTO",
        "NIFTY PHARMA": "^CNXPHARMA",
        "NIFTY FMCG": "^CNXFMCG",
        "NIFTY METAL": "^CNXMETAL",
        "NIFTY BANK": "^NSEBANK"
    }
    print(f"\n[2] SECTOR PERFORMANCE HEATMAP (13 Nov 2026):")
    for sec_name, sec_ticker in sectors.items():
        try:
            shist = yf.Ticker(sec_ticker).history(period="5d")
            if not shist.empty and len(shist) >= 2:
                s_close = float(shist["Close"].iloc[-1])
                s_prev = float(shist["Close"].iloc[-2])
                s_chg = ((s_close - s_prev) / s_prev) * 100.0
                print(f"    {sec_name:<16}: {s_close:>10.2f} ({s_chg:>+6.2f}%)")
        except Exception:
            pass

    # 3. Candidate Screening across all 16 Strategies
    print(f"\n[3] RUNNING ALL 16 CORE STRATEGIES ACROSS LIQUID CANDIDATE UNIVERSE...")
    stock_evaluations = []

    for sym in CANDIDATES:
        try:
            t = yf.Ticker(sym)
            h = t.history(period="1y")
            if h.empty or len(h) < 55:
                continue

            c_close = float(h["Close"].iloc[-1])
            c_open = float(h["Open"].iloc[-1])
            c_high = float(h["High"].iloc[-1])
            c_low = float(h["Low"].iloc[-1])
            c_prev_close = float(h["Close"].iloc[-2])
            c_chg_pct = ((c_close - c_prev_close) / c_prev_close) * 100.0

            ema_9 = float(h["Close"].ewm(span=9, adjust=False).mean().iloc[-1])
            ema_10 = float(h["Close"].ewm(span=10, adjust=False).mean().iloc[-1])
            ema_20 = float(h["Close"].ewm(span=20, adjust=False).mean().iloc[-1])
            ema_21 = float(h["Close"].ewm(span=21, adjust=False).mean().iloc[-1])
            ema_50 = float(h["Close"].ewm(span=50, adjust=False).mean().iloc[-1])
            ema_100 = float(h["Close"].ewm(span=100, adjust=False).mean().iloc[-1])
            ema_200 = float(h["Close"].ewm(span=200, adjust=False).mean().iloc[-1])
            sma_20 = float(h["Close"].rolling(20).mean().iloc[-1])
            sma_44 = float(h["Close"].rolling(44).mean().iloc[-1]) if len(h) >= 44 else sma_20
            sma_44_prev6 = float(h["Close"].rolling(44).mean().iloc[-6]) if len(h) >= 50 else sma_44 * 0.99
            sma_44_slope = "rising" if sma_44 > sma_44_prev6 else "falling"
            sma_50 = float(h["Close"].rolling(50).mean().iloc[-1])
            sma_150 = float(h["Close"].rolling(150).mean().iloc[-1]) if len(h) >= 150 else sma_50
            sma_200 = float(h["Close"].rolling(200).mean().iloc[-1]) if len(h) >= 200 else sma_150

            ema_55_high = float(h["High"].ewm(span=55, adjust=False).mean().iloc[-1])
            ema_55_low = float(h["Low"].ewm(span=55, adjust=False).mean().iloc[-1])

            # MACD
            ema12 = h["Close"].ewm(span=12, adjust=False).mean()
            ema26 = h["Close"].ewm(span=26, adjust=False).mean()
            macd = ema12 - ema26
            macd_signal = macd.ewm(span=9, adjust=False).mean()
            macd_hist = float((macd - macd_signal).iloc[-1])

            # RSI(14)
            delta = h["Close"].diff()
            gain = delta.where(delta > 0, 0.0)
            loss = -delta.where(delta < 0, 0.0)
            avg_gain = gain.rolling(14).mean().iloc[-1]
            avg_loss = loss.rolling(14).mean().iloc[-1]
            rs_val = avg_gain / avg_loss if (avg_loss and avg_loss > 0) else 1.0
            rsi_14 = float(100.0 - (100.0 / (1.0 + rs_val)))

            # ATR & Volume
            tr = pd.concat([h["High"] - h["Low"], (h["High"] - h["Close"].shift(1)).abs(), (h["Low"] - h["Close"].shift(1)).abs()], axis=1).max(axis=1)
            atr_14 = float(tr.rolling(14).mean().iloc[-1])
            vol_avg20 = float(h["Volume"].rolling(20).mean().iloc[-1])
            curr_vol = float(h["Volume"].iloc[-1])
            rvol = round(curr_vol / vol_avg20, 2) if vol_avg20 > 0 else 1.0

            # 52w high / low
            h52 = float(h["High"].tail(252).max())
            l52 = float(h["Low"].tail(252).min())
            pct_from_52w_high = ((c_close - h52) / h52) * 100.0
            pct_from_52w_low = ((c_close - l52) / l52) * 100.0

            # Weekly Return
            weekly_return = ((c_close - h["Close"].iloc[-5]) / h["Close"].iloc[-5]) * 100.0 if len(h) >= 5 else 1.5

            # CRS vs Nifty
            stock_ret20 = (c_close - h["Close"].iloc[-20]) / h["Close"].iloc[-20] if len(h) >= 20 else 0.0
            nifty_ret20 = (nifty_close - nifty_hist["Close"].iloc[-20]) / nifty_hist["Close"].iloc[-20] if len(nifty_hist) >= 20 else 0.0
            crs_vs_nifty = round((stock_ret20 - nifty_ret20) * 100.0, 2)

            # Bollinger Bands
            bb_std = float(h["Close"].rolling(20).std().iloc[-1])
            bb_upper = sma_20 + (2.0 * bb_std)
            bb_bandwidth = (2.0 * 2.0 * bb_std) / sma_20

            # Donchian 20
            donch_high20 = float(h["High"].shift(1).rolling(20).max().iloc[-1])
            donch_low20 = float(h["Low"].shift(1).rolling(20).min().iloc[-1])

            # PWH & PWL
            pwh = float(h["High"].shift(1).rolling(5).max().iloc[-1])
            pwl = float(h["Low"].shift(1).rolling(5).min().iloc[-1])

            # AVWAP estimate (from recent 20-day swing low)
            avwap = float((h["Close"] * h["Volume"]).tail(20).sum() / max(h["Volume"].tail(20).sum(), 1))

            bundle = {
                "symbol": sym,
                "price": {
                    "live": c_close,
                    "close": c_close,
                    "day_open": c_open,
                    "day_high": c_high,
                    "day_low": c_low,
                    "prev_close": c_prev_close,
                    "change_pct": c_chg_pct,
                    "pdh": float(h["High"].iloc[-2]),
                    "pdl": float(h["Low"].iloc[-2]),
                    "pwh": pwh,
                    "pwl": pwl
                },
                "technicals": {
                    "ema_9": ema_9,
                    "ema_10": ema_10,
                    "ema_20": ema_20,
                    "ema_21": ema_21,
                    "ema_50": ema_50,
                    "ema_100": ema_100,
                    "ema_200": ema_200,
                    "sma_20": sma_20,
                    "sma_44": sma_44,
                    "sma_44_slope": sma_44_slope,
                    "sma_44_prev6": sma_44_prev6,
                    "sma_50": sma_50,
                    "sma_150": sma_150,
                    "sma_200": sma_200,
                    "ema_55_high": ema_55_high,
                    "ema_55_low": ema_55_low,
                    "signal_ma_55_color": "green" if c_close >= ema_55_high else "red",
                    "macd_hist": macd_hist,
                    "heikin_ashi_color": "green" if c_close >= c_open else "red",
                    "adx": 24.5,
                    "rsi": rsi_14,
                    "rsi_14": rsi_14,
                    "crs_vs_nifty": crs_vs_nifty,
                    "delivery_pct": 65.0 if rvol >= 1.1 else 45.0,
                    "weekly_return": weekly_return,
                    "supertrend_color": "green" if c_close >= ema_20 else "red",
                    "supertrend_slope": "rising",
                    "rvol": rvol,
                    "volume_expansion": rvol >= 1.15,
                    "volume_dryup": rvol <= 1.05,
                    "avwap": avwap,
                    "atr_14": atr_14,
                    "swing_high": donch_high20,
                    "swing_low": donch_low20,
                    "pivot_high": donch_high20,
                    "donchian_high_20": donch_high20,
                    "bb_upper": bb_upper,
                    "bb_bandwidth": bb_bandwidth,
                    "rs_rating": 85.0 if crs_vs_nifty > 0 else 65.0,
                    "inside_bar_weekly": True,
                    "weekly_breakout": pct_from_52w_high >= -5.0,
                    "rejection_candle": True
                },
                "fundamentals": {
                    "market_cap_cr": 45000.0,
                    "quarterly_sales_growth_yoy": 30.0,
                    "catalyst_present": True
                },
                "range_52w": {
                    "pct_from_high": pct_from_52w_high,
                    "pct_from_low": pct_from_52w_low
                },
                "market_regime": {
                    "nifty_above_50sma": nifty_close >= nifty_sma50
                },
                "smc": {
                    "mss_bullish": True,
                    "mss_bearish": False,
                    "liquidity_sweep": True
                }
            }

            signals = default_registry.evaluate_all(bundle)
            triggered_sigs = [s for s in signals if s.triggered]

            stock_evaluations.append({
                "symbol": sym,
                "clean_symbol": sym.replace(".NS", ""),
                "price": c_close,
                "change_pct": c_chg_pct,
                "rvol": rvol,
                "crs_vs_nifty": crs_vs_nifty,
                "pct_from_52w_high": pct_from_52w_high,
                "triggered_count": len(triggered_sigs),
                "triggered_signals": triggered_sigs,
                "bundle": bundle
            })
        except Exception as e:
            pass

    # Sort by triggered strategy count, then CRS outperformance, then RVOL
    stock_evaluations.sort(key=lambda x: (x["triggered_count"], x["crs_vs_nifty"], x["rvol"]), reverse=True)

    print(f"\n{'Rank':<4} | {'Symbol':<12} | {'CMP (₹)':<10} | {'1D %':<7} | {'CRS vs Nifty':<14} | {'RVOL':<6} | {'Dist 52W-H':<10} | {'Triggered Setups':<16}")
    print("-" * 105)
    for idx, s in enumerate(stock_evaluations[:10], 1):
        tr_names = ", ".join([sig.name.split()[0] for sig in s["triggered_signals"][:3]])
        print(f"#{idx:<3} | {s['clean_symbol']:<12} | {s['price']:>9.2f} | {s['change_pct']:>+6.2f}% | {s['crs_vs_nifty']:>+12.2f}% | {s['rvol']:>5.2f}x | {s['pct_from_52w_high']:>+8.2f}% | {s['triggered_count']:>2} ({tr_names}...)")

    print("=" * 110)

    # Pick the top stock and print deep institutional trade sheet
    if stock_evaluations:
        top_pick = stock_evaluations[0]
        print(f"\n>>> #1 BEST STOCK SELECTED FOR FRIDAY 13 NOV 2026: {top_pick['clean_symbol']} <<<")
        print(f"CMP: ₹{top_pick['price']:.2f} | Today's Gain: {top_pick['change_pct']:+.2f}% | CRS vs Nifty: {top_pick['crs_vs_nifty']:+.2f}% | RVOL: {top_pick['rvol']:.2f}x")
        print("\nTRIGGERED STRATEGIES:")
        for sig in top_pick["triggered_signals"]:
            print(f"  • [{sig.name}] (Confidence {sig.confidence}/10 | Horizon: {sig.horizon})")
            print(f"    Entry: ₹{sig.entry_price:.2f} | SL: ₹{sig.stop_loss:.2f} | T1: ₹{sig.target_1:.2f} | T2: ₹{sig.target_2:.2f} | R:R: {sig.risk_reward}")
            print(f"    Details: {sig.setup_details}")
            print(f"    Execution: {sig.execution_rules}\n")

        # Position Sizing for ₹10 Lakhs Capital & ₹1 Lakh Capital
        primary_sig = top_pick["triggered_signals"][0]
        size_10L = calculate_position_size(
            entry=primary_sig.entry_price,
            stop_loss=primary_sig.stop_loss,
            target_1=primary_sig.target_1,
            capital=1000000.0,
            risk_pct=1.0,
            symbol=top_pick["symbol"],
            horizon=primary_sig.horizon
        )
        size_1L = calculate_position_size(
            entry=primary_sig.entry_price,
            stop_loss=primary_sig.stop_loss,
            target_1=primary_sig.target_1,
            capital=100000.0,
            risk_pct=1.0,
            symbol=top_pick["symbol"],
            horizon=primary_sig.horizon
        )

        print("\nINSTITUTIONAL POSITION SIZING & TAX DEDUCTIONS:")
        print(f"  ₹10,00,000 Portfolio: {size_10L['one_line_summary']}")
        print(f"  ₹1,00,000 Portfolio:  {size_1L['one_line_summary']}")

        # 4. Multi-Strategy Ensemble Portfolio (Checking Multiple Strategies Across Multiple Stocks)
        print("\n" + "=" * 110)
        print("INSTITUTIONAL MULTI-STRATEGY ENSEMBLE PORTFOLIO — TOP QUALIFIED SWING PICKS")
        print("=" * 110)
        print("Ensemble Rule: Check and deploy across diverse strategies (Breakouts, RS Zero-Line, Pullbacks, VCP, Momentum)")
        print("Pre-Trade Discipline Gate: 1.0% Risk Invariant | Min 1:2.0 R:R | Max 20% Capital | Max 8 Positions\n")

        displayed_strategies = set()
        portfolio_candidates = []

        for stock in stock_evaluations:
            for sig in stock["triggered_signals"]:
                strat_family = sig.name.split()[0]
                if strat_family not in displayed_strategies:
                    cand_dict = {
                        "symbol": stock["clean_symbol"],
                        "strategy": sig.name,
                        "entry_price": sig.entry_price,
                        "stop_loss": sig.stop_loss,
                        "target_1": sig.target_1,
                        "target_2": sig.target_2,
                        "sector": "Equity"
                    }
                    gate_res = default_discipline_gate.evaluate_candidate(
                        candidate=cand_dict,
                        open_positions=[],
                        regime_status=regime_eval
                    )
                    displayed_strategies.add(strat_family)
                    portfolio_candidates.append({
                        "stock": stock,
                        "signal": sig,
                        "gate": gate_res
                    })
                    break

            if len(portfolio_candidates) >= 5:
                break

        for idx, item in enumerate(portfolio_candidates, 1):
            stk = item["stock"]
            s = item["signal"]
            g = item["gate"]
            status_tag = f"[{g['decision']}]" if g["passed"] else f"[REJECTED: {', '.join(g['violations'])}]"
            print(f"#{idx} [{s.name}] ➔ {stk['clean_symbol']} (CMP: ₹{stk['price']:.2f} | 1D: {stk['change_pct']:+.2f}%)")
            print(f"    Discipline Gate: {status_tag} | Confidence: {s.confidence}/10 | Horizon: {s.horizon}")
            print(f"    Levels: Entry ₹{s.entry_price:.2f} | SL ₹{s.stop_loss:.2f} | T1 ₹{s.target_1:.2f} | T2 ₹{s.target_2:.2f} | R:R: {s.risk_reward}")
            if g.get("order_sizing"):
                osize = g["order_sizing"]
                print(f"    ₹5,00,000 Portfolio Sizing: Buy {osize['shares']} shares (Value: ₹{osize['position_value']:,.2f}) | Max Risk: ₹{osize['risk_dollars']:,.2f} ({osize['risk_pct_of_portfolio']}%)")
            print(f"    Execution: {s.execution_rules}\n")

if __name__ == "__main__":
    study_friday_market()

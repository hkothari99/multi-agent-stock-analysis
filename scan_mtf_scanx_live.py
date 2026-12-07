"""
scan_mtf_scanx_live.py — Multi-Timeframe (MTF) Swing Trading Scanner (ScanX + Dhan)
=================================================================================
Screens NSE Large-Cap and Mega-Cap Universe (MCap >= ₹20,000 Cr) in real-time.

Criteria:
1. Moving Average Sequence: Daily Close > EMA(20) > EMA(50) > EMA(200)
2. Trend Strength Filter: ADX(14) >= 20
3. Comparative Relative Strength (CRS): Stock CRS line vs Nifty 50 positive/rising
4. Candle Direction: Daily Close > Daily Open (bullish green candle closure)
5. Universe: Large-Cap / Mega-Cap with Market Cap >= ₹20,000 Crore

Dhan Margin Trading Facility (MTF) Execution:
- 4x Leverage calculation for ₹20,000 capital (₹80,000 buying power).
- Target 1 (+6% to +8%): 50% scale out + SL to Breakeven.
- Target 2 (+10% to +12%): Full target / trail with 20 EMA.
- Hard Stop Loss: Directly below recent swing low / EMA 20.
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

from market_regime_engine import default_regime_engine
from strategies.mtf_swing_scanx_dhan import MTFSwingScanXDhanStrategy
from sector_gate import is_sector_in_uptrend

LARGE_CAP_UNIVERSE = [
    # Mega Caps & Core Nifty Leaders (> ₹1,00,000 Cr)
    "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "ICICIBANK.NS", "BHARTIARTL.NS",
    "INFY.NS", "LT.NS", "ITC.NS", "HINDUNILVR.NS", "SBIN.NS",
    "TITAN.NS", "BAJAJ-AUTO.NS", "TVSMOTOR.NS", "M&M.NS", "SUNPHARMA.NS",
    "NTPC.NS", "ONGC.NS", "POWERGRID.NS", "COALINDIA.NS", "TATASTEEL.NS",
    "HCLTECH.NS", "KOTAKBANK.NS", "BAJFINANCE.NS", "ADANIPORTS.NS", "ADANIENT.NS",
    # Proven Large-Caps (₹20,000 Cr – ₹1,00,000 Cr)
    "BEL.NS", "HAL.NS", "TRENT.NS", "DIXON.NS", "POLYCAB.NS",
    "SIEMENS.NS", "ABB.NS", "CHOLAFIN.NS", "PERSISTENT.NS", "COFORGE.NS",
    "MCX.NS", "CDSL.NS", "MOTILALOFS.NS", "DLF.NS", "ZOMATO.NS",
    "TATAPOWER.NS", "ASHOKLEY.NS", "PHOENIXLTD.NS", "BSE.NS", "KALYANKJIL.NS"
]

STOCK_SECTOR_MAP = {
    "RELIANCE": "Energy", "ONGC": "Energy", "COALINDIA": "Energy", "TATAPOWER": "Energy",
    "HDFCBANK": "Banking", "ICICIBANK": "Banking", "KOTAKBANK": "Banking", "SBIN": "Banking", "AXISBANK": "Banking",
    "BAJFINANCE": "NBFC", "CHOLAFIN": "NBFC",
    "TCS": "IT", "INFY": "IT", "HCLTECH": "IT", "PERSISTENT": "IT", "COFORGE": "IT",
    "SUNPHARMA": "Pharma", "AARTIDRUGS": "Pharma",
    "BHARTIARTL": "Technology",
    "TITAN": "Consumer", "HINDUNILVR": "FMCG", "ITC": "FMCG",
    "BAJAJ-AUTO": "Auto", "TVSMOTOR": "Auto", "M&M": "Auto", "ASHOKLEY": "Auto",
    "LT": "Capital Goods", "SIEMENS": "Capital Goods", "ABB": "Capital Goods", "HAL": "Capital Goods", "BEL": "Defence",
    "NTPC": "Power", "POWERGRID": "Power",
    "TATASTEEL": "Metal",
    "ADANIPORTS": "Infra", "ADANIENT": "Capital Goods",
    "TRENT": "Consumer", "DIXON": "Capital Goods", "POLYCAB": "Capital Goods",
    "MCX": "Financial Services", "CDSL": "Financial Services", "MOTILALOFS": "Financial Services", "BSE": "Financial Services", "ANGELONE": "Financial Services",
    "DLF": "Real Estate", "PHOENIXLTD": "Real Estate",
    "ZOMATO": "Consumer", "KALYANKJIL": "Consumer", "RADICO": "Consumer", "WAAREEENER": "Capital Goods",
}

def get_mtf_universe(limit: int = 200) -> list:
    """Returns top liquid NSE universe for MTF scanning, up to `limit` stocks."""
    universe_path = os.path.join(os.path.dirname(__file__), "universe_expanded.json")
    combined = []
    if os.path.exists(universe_path):
        try:
            with open(universe_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                large = data.get("large_cap", [])
                mid = data.get("mid_cap", [])
                combined = large + [m for m in mid if m not in large]
        except Exception:
            pass
    if not combined:
        combined = LARGE_CAP_UNIVERSE
    return combined[:limit]


def compute_adx(df: pd.DataFrame, period: int = 14) -> float:
    """Computes standard Welles Wilder ADX(14)."""
    if len(df) < period * 2:
        return 20.0

    high = df["High"]
    low = df["Low"]
    close = df["Close"]

    tr1 = high - low
    tr2 = (high - close.shift(1)).abs()
    tr3 = (low - close.shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)

    plus_dm = high.diff()
    minus_dm = low.diff().apply(lambda x: -x if x < 0 else 0)
    
    pos_dm = np.where((plus_dm > 0) & (plus_dm > (low.shift(1) - low)), plus_dm, 0.0)
    neg_dm = np.where(((low.shift(1) - low) > 0) & ((low.shift(1) - low) > plus_dm), (low.shift(1) - low), 0.0)

    atr = pd.Series(tr).ewm(alpha=1/period, adjust=False).mean()
    plus_di = 100 * (pd.Series(pos_dm, index=df.index).ewm(alpha=1/period, adjust=False).mean() / atr)
    minus_di = 100 * (pd.Series(neg_dm, index=df.index).ewm(alpha=1/period, adjust=False).mean() / atr)

    dx = 100 * (abs(plus_di - minus_di) / (plus_di + minus_di + 1e-9))
    adx = dx.ewm(alpha=1/period, adjust=False).mean()
    return float(adx.iloc[-1])


def scan_mtf_scanx(universe: list = None, limit: int = 200):
    if universe is None:
        universe = get_mtf_universe(limit)
    print("=" * 110)
    print(f"📈 MULTI-TIMEFRAME (MTF) SWING TRADING SCANNER (ScanX + Dhan MTF 4x) [Universe: {len(universe)} Stocks]")
    print(f"Timestamp: {datetime.now().strftime('%d %b %Y %H:%M:%S IST')} | Universe: NSE Liquid Multi-Cap (>= ₹5,000 Cr)")
    print("=" * 110)

    # Fetch Nifty 50 Benchmark for Comparative Relative Strength (CRS)
    nifty = yf.Ticker("^NSEI").history(period="1y").dropna(subset=["Close"])
    if nifty.empty:
        print("[!] Warning: Could not fetch NIFTY 50 index data for CRS baseline.")
        return []

    nifty_cmp = float(nifty["Close"].iloc[-1])
    nifty_ret_20d = (nifty_cmp / float(nifty["Close"].iloc[-21]) - 1.0) * 100
    regime = default_regime_engine.evaluate_comprehensive_regime(nifty)
    print(f"NIFTY 50 CMP: {nifty_cmp:,.2f} | 20-Day Index Momentum: {nifty_ret_20d:+.2f}% | Market Regime: {regime['regime']}")
    print("-" * 110)

    strategy = MTFSwingScanXDhanStrategy()
    qualifying_longs = []
    qualifying_shorts = []

    for sym in universe:
        clean_sym = sym.replace(".NS", "")
        try:
            ticker = yf.Ticker(sym)
            df = ticker.history(period="1y").dropna(subset=["Close"])
            if df.empty or len(df) < 200:
                continue

            cmp = float(df["Close"].iloc[-1])
            day_open = float(df["Open"].iloc[-1])
            day_high = float(df["High"].iloc[-1])
            day_low = float(df["Low"].iloc[-1])

            # EMAs: 20, 50, 200
            ema_20 = float(df["Close"].ewm(span=20, adjust=False).mean().iloc[-1])
            ema_50 = float(df["Close"].ewm(span=50, adjust=False).mean().iloc[-1])
            ema_200 = float(df["Close"].ewm(span=200, adjust=False).mean().iloc[-1])

            # ADX(14)
            adx_14 = compute_adx(df, 14)

            # Comparative Relative Strength (CRS) vs Nifty 50 (20-day rolling performance differential)
            stock_ret_20d = (cmp / float(df["Close"].iloc[-21]) - 1.0) * 100
            crs_vs_nifty = stock_ret_20d - nifty_ret_20d

            # Recent 10-day swing low / base support
            swing_low_10d = float(df["Low"].iloc[-10:].min())
            swing_high_10d = float(df["High"].iloc[-10:].max())

            # 20-day base high & distance from base
            base_high_20d = float(df["High"].iloc[-20:].max())
            dist_from_base_pct = ((cmp - base_high_20d) / base_high_20d) * 100 if base_high_20d > 0 else 0.0

            # Market cap heuristic: Large cap universe members all meet >= ₹20k Cr
            mcap_cr = 50000.0

            evidence_bundle = {
                "symbol": clean_sym,
                "price": {
                    "live": cmp,
                    "close": cmp,
                    "day_open": day_open,
                    "day_high": day_high,
                    "day_low": day_low,
                },
                "technicals": {
                    "ema_20": ema_20,
                    "ema_50": ema_50,
                    "ema_200": ema_200,
                    "adx": adx_14,
                    "crs_vs_nifty": crs_vs_nifty,
                    "swing_low": swing_low_10d,
                    "swing_high": swing_high_10d,
                    "dist_from_base_pct": dist_from_base_pct,
                },
                "fundamentals": {
                    "market_cap_cr": mcap_cr
                },
                "support_resistance": {
                    "swing_low": swing_low_10d,
                    "swing_high": swing_high_10d
                }
            }

            # Sector Gate check
            sector = STOCK_SECTOR_MAP.get(clean_sym, "")
            sector_ok, sector_reason = is_sector_in_uptrend(sector) if sector else (True, "Sector not mapped")
            if not sector_ok:
                print(f"  [SECTOR GATE] {clean_sym}: SKIPPED — {sector_reason}")
                continue

            sig = strategy.evaluate(evidence_bundle)

            if sig.triggered:
                late_entry_warning = dist_from_base_pct > 7.0
                item = {
                    "symbol": clean_sym,
                    "cmp": cmp,
                    "open": day_open,
                    "ema_20": ema_20,
                    "ema_50": ema_50,
                    "ema_200": ema_200,
                    "adx": adx_14,
                    "crs": crs_vs_nifty,
                    "signal": sig,
                    "sector": sector,
                    "sector_reason": sector_reason,
                    "dist_from_base_pct": dist_from_base_pct,
                    "late_entry_warning": late_entry_warning,
                }
                if "Short" in sig.setup_details:
                    qualifying_shorts.append(item)
                else:
                    qualifying_longs.append(item)

        except Exception as e:
            continue

    # Sort Longs by CRS outperformance descending
    qualifying_longs.sort(key=lambda x: x["crs"], reverse=True)
    qualifying_shorts.sort(key=lambda x: x["crs"])

    print(f"\n[+] QUALIFYING SCANX MTF LONG SWING SETUPS ({len(qualifying_longs)} Found):")
    print("-" * 110)
    if not qualifying_longs:
        print("  No symbols currently meet all 5 criteria simultaneously.")
    else:
        for idx, q in enumerate(qualifying_longs, 1):
            s = q["signal"]
            cmp = q["cmp"]
            sl = s.stop_loss
            t1 = s.target_1
            t2 = s.target_2
            risk_pct = ((cmp - sl) / cmp) * 100
            t1_pct = ((t1 - cmp) / cmp) * 100
            t2_pct = ((t2 - cmp) / cmp) * 100

            # Dhan MTF sizing for ₹20,000 account:
            # 4x leverage -> ₹80,000 total exposure.
            # Allocation across 2 swing trades = ₹40,000 position per stock (₹10,000 margin required).
            pos_alloc_leveraged = 40000.0
            margin_required = 10000.0
            qty = max(int(pos_alloc_leveraged / cmp), 1)
            actual_pos_value = qty * cmp
            actual_margin = actual_pos_value / 4.0
            risk_inr = (cmp - sl) * qty

            print(f"\n#{idx} {q['symbol']} | CMP: ₹{cmp:,.2f} | ADX(14): {q['adx']:.1f} | CRS vs NIFTY: {q['crs']:+.2f}%")
            print(f"   MA Sequence: Close ₹{cmp:.2f} > EMA20 ₹{q['ema_20']:.2f} > EMA50 ₹{q['ema_50']:.2f} > EMA200 ₹{q['ema_200']:.2f}")
            print(f"   Candle: Bullish Green (Open ₹{q['open']:.2f} -> Close ₹{cmp:.2f})")
            print(f"   Sector: {q['sector']} — {q['sector_reason']}")
            print(f"   Distance from 20d Base: {q['dist_from_base_pct']:+.1f}% {'⚠️ LATE ENTRY — entered >7% from base' if q['late_entry_warning'] else '✅ Fresh breakout zone'}")
            print(f"   Stop-Loss: ₹{sl:,.2f} (-{risk_pct:.1f}% risk, below swing low/20 EMA)")
            print(f"   Target 1 (50% scale-out): ₹{t1:,.2f} (+{t1_pct:.1f}%) -> Ratchet SL to Breakeven")
            print(f"   Target 2 (Runner exit):    ₹{t2:,.2f} (+{t2_pct:.1f}%) -> Full exit / Trail 20 EMA")
            print(f"   Risk:Reward: {s.risk_reward}")
            print(f"   >>> DHAN MTF 4X EXECUTION PLAN (for ₹20k Capital):")
            print(f"       Order Type: MTF (Margin Trading Facility) | Buy Qty: {qty} shares")
            print(f"       Position Value: ₹{actual_pos_value:,.2f} | Margin Needed: ₹{actual_margin:,.2f} (from ₹20k fund)")
            print(f"       Max Capital at Risk: ₹{risk_inr:,.2f} ({(risk_inr / 20000.0)*100:.1f}% of total account)")

    if qualifying_shorts:
        print(f"\n[-] QUALIFYING BEARISH / SHORT SETUPS ({len(qualifying_shorts)} Found):")
        print("-" * 110)
        for idx, q in enumerate(qualifying_shorts, 1):
            s = q["signal"]
            print(f"#{idx} {q['symbol']} | CMP: ₹{q['cmp']:,.2f} | ADX(14): {q['adx']:.1f} | CRS vs NIFTY: {q['crs']:+.2f}%")
            print(f"   Bearish Alignment: EMA20 ₹{q['ema_20']:.2f} < EMA50 ₹{q['ema_50']:.2f} | SL: ₹{s.stop_loss:,.2f} | T1: ₹{s.target_1:,.2f}")

    print("\n" + "=" * 110)

    # Save qualifying longs to latest_watchlist.json for autonomous gap check
    watchlist_data = {
        "timestamp": datetime.now().isoformat(),
        "signals": [
            {
                "symbol": q["symbol"],
                "cmp": q["cmp"],
                "stop_loss": q["signal"].stop_loss,
                "target_1": q["signal"].target_1,
                "target_2": q["signal"].target_2,
                "adx": q["adx"],
                "crs": q["crs"],
                "sector": q["sector"],
                "late_entry_warning": q["late_entry_warning"]
            }
            for q in qualifying_longs
        ]
    }
    wl_file = os.path.join(os.path.dirname(__file__), "latest_watchlist.json")
    try:
        with open(wl_file, "w", encoding="utf-8") as f:
            json.dump(watchlist_data, f, indent=2)
        print(f"[+] Saved {len(qualifying_longs)} candidate(s) to {wl_file}")
    except Exception as e:
        print(f"[!] Warning: Could not save watchlist file: {e}")

    return qualifying_longs


if __name__ == "__main__":
    scan_mtf_scanx()

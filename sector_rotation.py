"""
Real-Time Sector Rotation & Institutional Flow Heatmap Engine (sector_rotation.py)
Tracks top-down macro money velocity across 12 NSE sectoral indices.
Calculates 20-day Mansfield Relative Strength (MRS) vs Nifty 50 and provides
Sector Tailwind Filters for Bull/Bear scoring (+15 for Leading, -20 for Lagging).
"""

import os
import json
import time
import logging
import tempfile
from typing import Dict, Any, List, Optional, Tuple
import pandas as pd
import numpy as np
import yfinance as yf

logger = logging.getLogger("sector_rotation")

CACHE_FILE = os.path.join(os.getenv("DATA_DIR", tempfile.gettempdir()), "sector_rotation_cache.json")
CACHE_TTL_SECONDS = 900  # 15 minutes cache

BENCHMARK_SYMBOL = "^NSEI"  # Nifty 50 Index

# 12 Core NSE Sectoral Indices and Fallback Sector ETFs
SECTOR_UNIVERSE: Dict[str, Dict[str, str]] = {
    "NIFTY BANK": {
        "symbol": "^NSEBANK",
        "fallback": "BANKBEES.NS",
        "description": "Private & Public Banking",
        "icon": "🏦"
    },
    "NIFTY IT": {
        "symbol": "^CNXIT",
        "fallback": "ITBEES.NS",
        "description": "Information Technology & Software",
        "icon": "💻"
    },
    "NIFTY AUTO": {
        "symbol": "^CNXAUTO",
        "fallback": "AUTOBEES.NS",
        "description": "Automotive OEMs & Auto Ancillaries",
        "icon": "🚗"
    },
    "NIFTY PHARMA": {
        "symbol": "^CNXPHARMA",
        "fallback": "PHARMABEES.NS",
        "description": "Pharmaceuticals & Healthcare",
        "icon": "💊"
    },
    "NIFTY METAL": {
        "symbol": "^CNXMETAL",
        "fallback": "TATASTEEL.NS",
        "description": "Steel, Aluminum & Mining",
        "icon": "⛏️"
    },
    "NIFTY FMCG": {
        "symbol": "^CNXFMCG",
        "fallback": "FMCG.NS",
        "description": "Fast-Moving Consumer Goods",
        "icon": "🛒"
    },
    "NIFTY REALTY": {
        "symbol": "^CNXREALTY",
        "fallback": "DLF.NS",
        "description": "Real Estate & Urban Infrastructure",
        "icon": "🏢"
    },
    "NIFTY PSU BANK": {
        "symbol": "^CNXPSUBANK",
        "fallback": "PSUBNKBEES.NS",
        "description": "Public Sector Banks",
        "icon": "🏛️"
    },
    "NIFTY ENERGY": {
        "symbol": "^CNXENERGY",
        "fallback": "RELIANCE.NS",
        "description": "Oil, Gas, Refining & Power",
        "icon": "⚡"
    },
    "NIFTY INFRA": {
        "symbol": "^CNXINFRA",
        "fallback": "LT.NS",
        "description": "Capital Goods, Engineering & Infra",
        "icon": "🏗️"
    },
    "NIFTY FIN SERVICE": {
        "symbol": "^CNXFIN",
        "fallback": "HDFCBANK.NS",
        "description": "Financial Services, NBFCs & Exchanges",
        "icon": "📈"
    },
    "NIFTY MEDIA": {
        "symbol": "^CNXMEDIA",
        "fallback": "ZEEL.NS",
        "description": "Media, Entertainment & Cable",
        "icon": "📺"
    }
}

# Stock to Sector Mapping (Comprehensive dictionary covering Large, Mid & Small Cap Leaders)
STOCK_TO_SECTOR: Dict[str, str] = {
    # Metals & Mining
    "TATASTEEL": "NIFTY METAL", "JSWSTEEL": "NIFTY METAL", "HINDALCO": "NIFTY METAL",
    "VEDL": "NIFTY METAL", "JINDALSTEL": "NIFTY METAL", "NATIONALUM": "NIFTY METAL",
    "NMDC": "NIFTY METAL", "SAIL": "NIFTY METAL", "HINDCOPPER": "NIFTY METAL",
    "RATNAMANI": "NIFTY METAL", "APLAPOLLO": "NIFTY METAL",

    # IT & Software
    "TCS": "NIFTY IT", "INFY": "NIFTY IT", "HCLTECH": "NIFTY IT", "WIPRO": "NIFTY IT",
    "TECHM": "NIFTY IT", "LTIM": "NIFTY IT", "COFORGE": "NIFTY IT", "PERSISTENT": "NIFTY IT",
    "MPHASIS": "NIFTY IT", "KPITTECH": "NIFTY IT", "TATAELXSI": "NIFTY IT", "ECLERX": "NIFTY IT",
    "CYIENT": "NIFTY IT", "SONATSOFTW": "NIFTY IT",

    # Auto & Ancillaries
    "TATAMOTORS": "NIFTY AUTO", "MARUTI": "NIFTY AUTO", "M&M": "NIFTY AUTO",
    "BAJAJ-AUTO": "NIFTY AUTO", "HEROMOTOCO": "NIFTY AUTO", "EICHERMOT": "NIFTY AUTO",
    "TVSMOTOR": "NIFTY AUTO", "ASHOKLEY": "NIFTY AUTO", "BHARATFORG": "NIFTY AUTO",
    "BOSCHLTD": "NIFTY AUTO", "MOTHERSON": "NIFTY AUTO", "MRF": "NIFTY AUTO", "CEATLTD": "NIFTY AUTO",

    # Banks (Private & General)
    "HDFCBANK": "NIFTY BANK", "ICICIBANK": "NIFTY BANK", "KOTAKBANK": "NIFTY BANK",
    "AXISBANK": "NIFTY BANK", "INDUSINDBK": "NIFTY BANK", "FEDERALBNK": "NIFTY BANK",
    "IDFCFIRSTB": "NIFTY BANK", "AUBANK": "NIFTY BANK", "BANDHANBNK": "NIFTY BANK",

    # PSU Banks
    "SBIN": "NIFTY PSU BANK", "PNB": "NIFTY PSU BANK", "BANKBARODA": "NIFTY PSU BANK",
    "CANBK": "NIFTY PSU BANK", "UNIONBANK": "NIFTY PSU BANK", "INDIANB": "NIFTY PSU BANK",
    "IOB": "NIFTY PSU BANK", "UCOBANK": "NIFTY PSU BANK",

    # Financial Services, Exchanges, Broking & Wealth
    "MCX": "NIFTY FIN SERVICE", "CDSL": "NIFTY FIN SERVICE", "BSE": "NIFTY FIN SERVICE",
    "MOTILALOFS": "NIFTY FIN SERVICE", "ANGELONE": "NIFTY FIN SERVICE", "BAJFINANCE": "NIFTY FIN SERVICE",
    "BAJAJFINSV": "NIFTY FIN SERVICE", "CHOLAFIN": "NIFTY FIN SERVICE", "MUTHOOTFIN": "NIFTY FIN SERVICE",
    "SHRIRAMFIN": "NIFTY FIN SERVICE", "IEX": "NIFTY FIN SERVICE", "CAMS": "NIFTY FIN SERVICE",

    # Pharma & Healthcare
    "SUNPHARMA": "NIFTY PHARMA", "CIPLA": "NIFTY PHARMA", "DRREDDY": "NIFTY PHARMA",
    "DIVISLAB": "NIFTY PHARMA", "LUPIN": "NIFTY PHARMA", "APOLLOHOSP": "NIFTY PHARMA",
    "MANKIND": "NIFTY PHARMA", "ZYDUSLIFE": "NIFTY PHARMA", "TORNTPHARM": "NIFTY PHARMA",
    "ALKEM": "NIFTY PHARMA", "BIOCON": "NIFTY PHARMA", "AUROPHARMA": "NIFTY PHARMA",
    "GLENMARK": "NIFTY PHARMA", "MAXHEALTH": "NIFTY PHARMA",

    # FMCG & Consumption
    "ITC": "NIFTY FMCG", "HINDUNILVR": "NIFTY FMCG", "NESTLEIND": "NIFTY FMCG",
    "BRITANNIA": "NIFTY FMCG", "TATACONSUM": "NIFTY FMCG", "DABUR": "NIFTY FMCG",
    "MARICO": "NIFTY FMCG", "GODREJCP": "NIFTY FMCG", "COLPAL": "NIFTY FMCG",
    "VBL": "NIFTY FMCG", "RADICO": "NIFTY FMCG", "JUBLFOOD": "NIFTY FMCG",
    "TRENT": "NIFTY FMCG", "DMART": "NIFTY FMCG",

    # Realty & Real Estate
    "DLF": "NIFTY REALTY", "GODREJPROP": "NIFTY REALTY", "LODHA": "NIFTY REALTY",
    "OBEROIRLTY": "NIFTY REALTY", "PHOENIXLTD": "NIFTY REALTY", "BRIGADE": "NIFTY REALTY",
    "PRESTIGE": "NIFTY REALTY", "SOBHA": "NIFTY REALTY", "SIGNATURE": "NIFTY REALTY",

    # Energy, Oil, Gas & Power
    "RELIANCE": "NIFTY ENERGY", "ONGC": "NIFTY ENERGY", "NTPC": "NIFTY ENERGY",
    "POWERGRID": "NIFTY ENERGY", "BPCL": "NIFTY ENERGY", "IOC": "NIFTY ENERGY",
    "GAIL": "NIFTY ENERGY", "ADANIGREEN": "NIFTY ENERGY", "TATAPOWER": "NIFTY ENERGY",
    "COALINDIA": "NIFTY ENERGY", "WAAREEENER": "NIFTY ENERGY", "SUZLON": "NIFTY ENERGY",
    "IREDA": "NIFTY ENERGY", "NHPC": "NIFTY ENERGY",

    # Infra, Engineering & Capital Goods
    "LT": "NIFTY INFRA", "ADANIENT": "NIFTY INFRA", "ADANIPORTS": "NIFTY INFRA",
    "GRASIM": "NIFTY INFRA", "ULTRACEMCO": "NIFTY INFRA", "AMBUJACEM": "NIFTY INFRA",
    "SIEMENS": "NIFTY INFRA", "ABB": "NIFTY INFRA", "HAL": "NIFTY INFRA",
    "BEL": "NIFTY INFRA", "BHEL": "NIFTY INFRA", "POLYCAB": "NIFTY INFRA",
    "DIXON": "NIFTY INFRA", "KAYNES": "NIFTY INFRA", "KALYANKJIL": "NIFTY INFRA",
    "TITAN": "NIFTY INFRA", "BHARTIARTL": "NIFTY INFRA",

    # Media & Entertainment
    "ZEEL": "NIFTY MEDIA", "SUNTV": "NIFTY MEDIA", "PVRINOX": "NIFTY MEDIA",
    "NETWORK18": "NIFTY MEDIA", "SAREGAMA": "NIFTY MEDIA"
}


def get_sector_for_symbol(symbol: str) -> str:
    """Returns the primary sectoral index name for any given NSE/BSE equity ticker."""
    clean = symbol.upper().replace(".NS", "").replace(".BO", "").strip()
    return STOCK_TO_SECTOR.get(clean, "NIFTY 50 (Broad Market)")


def calculate_mansfield_rs(
    sector_close: pd.Series,
    benchmark_close: pd.Series,
    period: int = 20
) -> Tuple[float, float, str]:
    """
    Computes Mansfield Relative Strength (MRS) and its 5-day velocity (dMRS).
    Formula:
        Ratio(t) = Sector(t) / Benchmark(t)
        Base(t) = SMA_period(Ratio)(t)
        MRS(t) = ((Ratio(t) / Base(t)) - 1.0) * 100.0
        dMRS = MRS(t) - MRS(t - 5)

    Quadrants:
        - LEADING: MRS > 0 and dMRS >= 0 (Outperforming & Accelerating)
        - WEAKENING: MRS > 0 and dMRS < 0 (Outperforming but Decelerating)
        - LAGGING: MRS <= 0 and dMRS <= 0 (Underperforming & Deteriorating)
        - IMPROVING: MRS <= 0 and dMRS > 0 (Underperforming but Gaining Velocity)
    """
    clean_s = sector_close.dropna()
    clean_b = benchmark_close.dropna()
    aligned = pd.concat([clean_s, clean_b], axis=1, join="inner").dropna()

    if len(aligned) < period + 5:
        return 0.0, 0.0, "NEUTRAL"

    s_vals = aligned.iloc[:, 0]
    b_vals = aligned.iloc[:, 1]

    ratio = s_vals / b_vals
    sma_base = ratio.rolling(window=period).mean()
    mrs_series = ((ratio / sma_base) - 1.0) * 100.0

    valid_mrs = mrs_series.dropna()
    if len(valid_mrs) < 5:
        return 0.0, 0.0, "NEUTRAL"

    current_mrs = float(valid_mrs.iloc[-1])
    dmrs = float(valid_mrs.iloc[-1] - valid_mrs.iloc[-5])

    if current_mrs > 0:
        quadrant = "LEADING" if dmrs >= 0 else "WEAKENING"
    else:
        quadrant = "IMPROVING" if dmrs > 0 else "LAGGING"

    return round(current_mrs, 2), round(dmrs, 2), quadrant


def get_sector_rotation_heatmap(force_refresh: bool = False) -> Dict[str, Any]:
    """
    Fetches live/recent data across the 12 NSE sectors and Nifty 50,
    calculates Mansfield Relative Strength, and categorizes into the 4 rotation quadrants.
    Includes in-memory / JSON disk caching with 15-minute TTL.
    """
    now = time.time()

    # Check cache
    if not force_refresh and os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r") as f:
                cached = json.load(f)
            if now - cached.get("timestamp", 0) < CACHE_TTL_SECONDS:
                return cached["data"]
        except Exception as e:
            logger.debug(f"Cache read error: {e}")

    symbols_to_download = [v["symbol"] for v in SECTOR_UNIVERSE.values()] + [BENCHMARK_SYMBOL]

    # Primary: Fetch 100-day daily index candles from Angel One SmartAPI AMXIDX tokens (zero Yahoo dependency)
    angel_closes: Dict[str, pd.Series] = {}
    try:
        from angel_data_client import get_angel_historical_df, get_angel_client
        if get_angel_client():
            for idx_sym in symbols_to_download:
                a_df = get_angel_historical_df(idx_sym, days=100, interval="ONE_DAY")
                if a_df is not None and not a_df.empty and "Close" in a_df:
                    angel_closes[idx_sym] = a_df["Close"]
    except Exception as e_ang:
        logger.debug(f"Angel One index batch fallback note: {e_ang}")

    missing_syms = [s for s in symbols_to_download if s not in angel_closes or angel_closes[s].dropna().empty]
    df = pd.DataFrame()
    if missing_syms:
        try:
            # Fallback to Yahoo Finance ONLY for indices not returned by Angel One
            df = yf.download(missing_syms, period="3mo", progress=False, group_by="ticker")
        except Exception as e:
            logger.error(f"Failed to download missing sector indices: {e}")

    results: List[Dict[str, Any]] = []
    leading_sectors: List[str] = []
    lagging_sectors: List[str] = []
    improving_sectors: List[str] = []
    weakening_sectors: List[str] = []

    # Extract benchmark close series (Angel One priority -> Yahoo fallback)
    bench_close = angel_closes.get(BENCHMARK_SYMBOL)
    if (bench_close is None or bench_close.dropna().empty) and not df.empty and BENCHMARK_SYMBOL in df.columns:
        try:
            b_data = df[BENCHMARK_SYMBOL]
            bench_close = b_data['Close'] if 'Close' in b_data else b_data
            if isinstance(bench_close, pd.DataFrame):
                bench_close = bench_close.iloc[:, 0]
        except Exception:
            bench_close = None

    if bench_close is None or bench_close.dropna().empty:
        # Standalone fallback fetch for Nifty 50
        try:
            t_b = yf.Ticker(BENCHMARK_SYMBOL).history(period="3mo")
            bench_close = t_b['Close']
        except Exception as e_b:
            logger.error(f"Benchmark fetch error: {e_b}")
            bench_close = pd.Series(dtype=float)

    for name, meta in SECTOR_UNIVERSE.items():
        sym = meta["symbol"]
        s_close = angel_closes.get(sym)

        if (s_close is None or s_close.dropna().empty) and not df.empty and sym in df.columns:
            try:
                s_data = df[sym]
                s_close = s_data['Close'] if 'Close' in s_data else s_data
                if isinstance(s_close, pd.DataFrame):
                    s_close = s_close.iloc[:, 0]
            except Exception:
                s_close = None

        # Fallback to single fetch or fallback proxy ETF if empty
        if s_close is None or s_close.dropna().empty:
            try:
                t_s = yf.Ticker(sym).history(period="3mo")
                if not t_s.empty:
                    s_close = t_s['Close']
                else:
                    t_f = yf.Ticker(meta["fallback"]).history(period="3mo")
                    s_close = t_f['Close']
            except Exception as e_f:
                logger.warning(f"Error fetching {name} ({sym}): {e_f}")
                s_close = pd.Series(dtype=float)

        if s_close is not None and not s_close.dropna().empty and not bench_close.empty:
            mrs, dmrs, quad = calculate_mansfield_rs(s_close, bench_close, period=20)
            cmp_val = float(s_close.dropna().iloc[-1])
            chg_5d = round(float((s_close.dropna().iloc[-1] / s_close.dropna().iloc[-6] - 1.0) * 100.0), 2) if len(s_close.dropna()) >= 6 else 0.0
        else:
            mrs, dmrs, quad = 0.0, 0.0, "NEUTRAL"
            cmp_val = 0.0
            chg_5d = 0.0

        if quad == "LEADING":
            leading_sectors.append(name)
        elif quad == "IMPROVING":
            improving_sectors.append(name)
        elif quad == "WEAKENING":
            weakening_sectors.append(name)
        elif quad == "LAGGING":
            lagging_sectors.append(name)

        results.append({
            "name": name,
            "symbol": sym,
            "description": meta["description"],
            "icon": meta["icon"],
            "cmp": cmp_val,
            "change_5d_pct": chg_5d,
            "mansfield_rs": mrs,
            "dmrs_velocity": dmrs,
            "quadrant": quad
        })

    # Sort sectors by Mansfield RS descending
    results.sort(key=lambda x: (x["mansfield_rs"], x["dmrs_velocity"]), reverse=True)

    summary = {
        "timestamp": now,
        "as_of": time.strftime("%Y-%m-%d %H:%M:%S IST", time.localtime(now)),
        "benchmark": "Nifty 50 Index (^NSEI)",
        "leading_sectors": leading_sectors,
        "improving_sectors": improving_sectors,
        "weakening_sectors": weakening_sectors,
        "lagging_sectors": lagging_sectors,
        "sectors": results
    }

    # Save to disk cache
    try:
        with open(CACHE_FILE, "w") as f:
            json.dump({"timestamp": now, "data": summary}, f)
    except Exception as e_w:
        logger.debug(f"Failed to write sector cache: {e_w}")

    return summary


def get_sector_tailwind_score(symbol: str, sector_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Evaluates institutional tailwind/headwind for a stock based on its sector's Mansfield RS.
    Returns:
        - confidence_adjustment: +15 (Leading), +5 (Improving), -5 (Weakening), -20 (Lagging)
        - sector_name: e.g. "NIFTY METAL"
        - quadrant: "LEADING" | "IMPROVING" | "WEAKENING" | "LAGGING"
        - reasoning: Institutional justification for the Bull/Bear debate
    """
    sector_name = get_sector_for_symbol(symbol)

    if sector_data is None:
        sector_data = get_sector_rotation_heatmap()

    sector_info = None
    for s in sector_data.get("sectors", []):
        if s["name"] == sector_name:
            sector_info = s
            break

    if not sector_info:
        return {
            "sector": sector_name,
            "quadrant": "NEUTRAL",
            "confidence_adjustment": 0,
            "mansfield_rs": 0.0,
            "dmrs_velocity": 0.0,
            "reasoning": f"Sector {sector_name} tracking neutral vs Nifty 50."
        }

    quad = sector_info["quadrant"]
    mrs = sector_info["mansfield_rs"]
    dmrs = sector_info["dmrs_velocity"]

    if quad == "LEADING":
        adj = 15
        reason = f"🚀 Strong Sector Tailwind: {sector_name} is in LEADING quadrant (MRS: +{mrs}%, dMRS: +{dmrs}%). Capital rotation favors this setup."
    elif quad == "IMPROVING":
        adj = 5
        reason = f"📈 Favorable Momentum: {sector_name} is in IMPROVING quadrant (dMRS: +{dmrs}%). Institutional accumulation beginning."
    elif quad == "WEAKENING":
        adj = -5
        reason = f"⚠️ Sector Fatigue: {sector_name} is in WEAKENING quadrant (dMRS: {dmrs}%). Short-term momentum decelerating despite outperformance."
    elif quad == "LAGGING":
        adj = -20
        reason = f"🚨 Severe Sector Headwind: {sector_name} is in LAGGING quadrant (MRS: {mrs}%, dMRS: {dmrs}%). Institutional capital outflow penalizes long breakouts."
    else:
        adj = 0
        reason = f"Sector {sector_name} is in line with benchmark."

    return {
        "sector": sector_name,
        "quadrant": quad,
        "confidence_adjustment": adj,
        "mansfield_rs": mrs,
        "dmrs_velocity": dmrs,
        "reasoning": reason
    }

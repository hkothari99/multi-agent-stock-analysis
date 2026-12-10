"""
Market Regime Engine — Institutional Macro Regime, Distribution Day & FTD Detection for NSE.
Inspired by William O'Neil (IBD), Mark Minervini, and tradermonty/claude-trading-skills.

Adapts institutional market timing models for Indian Equities (Nifty 50 / Nifty 500):
1. IBD Distribution Day Monitor:
   - Tracks institutional selling (down >= 0.20% on higher volume than prior day)
   - 25-session rolling window with 5% rally invalidation
   - Risk tiers: NORMAL (0-2 DDs), CAUTION (3-4 DDs), HIGH (>=5 DDs), SEVERE (>=6 DDs or below 50 SMA)
2. Follow-Through Day (FTD) Bottom Confirmation State Machine:
   - Tracks market corrections (>= 3% decline from peak)
   - Day 1-3 Rally Attempt
   - Day 4-10 Follow-Through Day (+1.25% gain on volume > prior day)
   - Confirms market bottom, signaling safe swing deployment
3. Exposure Policy:
   - Translates market state into maximum portfolio equity exposure (100%, 75%, 50%, 25%, 0% cash)
"""

import logging
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple
import pandas as pd
import numpy as np

logger = logging.getLogger(__name__)


class DistributionDay:
    """Represents a single detected IBD Distribution Day."""
    def __init__(self, date: str, close: float, volume: float, pct_change: float):
        self.date = str(date)
        self.close = float(close)
        self.volume = float(volume)
        self.pct_change = float(pct_change)
        self.invalidated = False
        self.invalidation_reason = ""


class MarketRegimeEngine:
    """
    Evaluates market health, institutional distribution, and FTD bottom confirmations.
    """

    def __init__(self, benchmark_symbol: str = "^NSEI"):
        self.benchmark_symbol = benchmark_symbol

    @staticmethod
    def calculate_mansfield_weighted_rs(
        stock_df: pd.DataFrame,
        benchmark_df: pd.DataFrame
    ) -> float:
        """
        Calculates William O'Neil / Mansfield Weighted Relative Strength:
        Weighted RS = 0.40 * rel_3m + 0.30 * rel_6m + 0.30 * rel_12m
        Where rel_period = (Stock_return% - Benchmark_return%).
        """
        if len(stock_df) < 50 or len(benchmark_df) < 50:
            return 50.0  # Neutral fallback

        # Align closes
        s_close = stock_df["Close"].dropna()
        b_close = benchmark_df["Close"].dropna()

        # Compute multi-period returns
        def get_ret(series: pd.Series, bars: int) -> float:
            if len(series) <= bars:
                return float((series.iloc[-1] - series.iloc[0]) / max(series.iloc[0], 0.01) * 100.0)
            return float((series.iloc[-1] - series.iloc[-bars]) / max(series.iloc[-bars], 0.01) * 100.0)

        # 3m ~ 63 trading days, 6m ~ 126 trading days, 12m ~ 252 trading days
        s_3m = get_ret(s_close, 63)
        b_3m = get_ret(b_close, 63)
        rel_3m = s_3m - b_3m

        s_6m = get_ret(s_close, 126)
        b_6m = get_ret(b_close, 126)
        rel_6m = s_6m - b_6m

        s_12m = get_ret(s_close, 252)
        b_12m = get_ret(b_close, 252)
        rel_12m = s_12m - b_12m

        weighted_rs = round((0.40 * rel_3m) + (0.30 * rel_6m) + (0.30 * rel_12m), 2)
        return weighted_rs

    def detect_distribution_days(
        self,
        df: pd.DataFrame,
        lookback_sessions: int = 80,
        rolling_window: int = 25
    ) -> Dict[str, Any]:
        """
        Detects IBD Distribution Days on Nifty 50 or any index dataframe:
        - Down >= 0.20% on higher volume than previous day
        - Expires after 25 sessions
        - Invalidated if index gains +5.0% above the DD close
        """
        if len(df) < 30:
            return {
                "active_count_d25": 0,
                "active_count_d15": 0,
                "active_count_d5": 0,
                "risk_tier": "NORMAL",
                "recommended_exposure_pct": 100,
                "distribution_days": []
            }

        data = df.tail(lookback_sessions).copy()
        closes = data["Close"].values
        volumes = data["Volume"].values if "Volume" in data.columns else np.zeros(len(data))
        dates = [str(d.date()) if hasattr(d, 'date') else str(d) for d in data.index]

        raw_dds: List[DistributionDay] = []
        for i in range(1, len(data)):
            prev_c = closes[i - 1]
            cur_c = closes[i]
            pct_chg = ((cur_c - prev_c) / prev_c) * 100.0
            cur_v = volumes[i]
            prev_v = volumes[i - 1]

            # Down >= 0.2% on higher volume
            if pct_chg <= -0.20 and cur_v > prev_v:
                raw_dds.append(DistributionDay(dates[i], cur_c, cur_v, pct_chg))

        # Evaluate 25-session expiration and 5% invalidation
        # Current index is the last bar
        n_sessions = len(data)
        active_dds = []

        for dd in raw_dds:
            # Find index of this DD
            try:
                dd_idx = dates.index(dd.date)
            except ValueError:
                continue

            elapsed_sessions = (n_sessions - 1) - dd_idx
            if elapsed_sessions > rolling_window:
                dd.invalidated = True
                dd.invalidation_reason = f"Expired (> {rolling_window} sessions elapsed)"
                continue

            # Check if price rallied 5% above DD close in subsequent sessions
            subsequent_highs = data["High"].iloc[dd_idx + 1:] if "High" in data.columns else data["Close"].iloc[dd_idx + 1:]
            if not subsequent_highs.empty and (subsequent_highs.max() >= dd.close * 1.05):
                dd.invalidated = True
                dd.invalidation_reason = "Invalidated (+5.0% gain from DD close)"
                continue

            active_dds.append((dd, elapsed_sessions))

        d25_count = len([dd for dd, el in active_dds if el <= 25])
        d15_count = len([dd for dd, el in active_dds if el <= 15])
        d5_count = len([dd for dd, el in active_dds if el <= 5])

        # Check moving averages
        cur_close = closes[-1]
        sma50 = data["Close"].rolling(min(50, len(data))).mean().iloc[-1]
        sma200 = data["Close"].rolling(min(200, len(data))).mean().iloc[-1]
        below_50sma = cur_close < sma50
        below_200sma = cur_close < sma200

        # Risk Classification (tradermonty / IBD specification)
        if d25_count >= 6 or d15_count >= 4 or (below_50sma and d25_count >= 5) or below_200sma:
            risk_tier = "SEVERE"
            exp_pct = 25
            action = "CLOSE_HIGH_BETA_OR_HEDGE"
        elif d25_count >= 5 or d15_count >= 3 or d5_count >= 2 or below_50sma:
            risk_tier = "HIGH"
            exp_pct = 50
            action = "REDUCE_EXPOSURE_TIGHTEN_STOPS"
        elif d25_count >= 3:
            risk_tier = "CAUTION"
            exp_pct = 75
            action = "AVOID_NEW_ADDS_TIGHTEN_STOPS"
        else:
            risk_tier = "NORMAL"
            exp_pct = 100
            action = "FULL_SWING_EXPOSURE_PERMITTED"

        return {
            "active_count_d25": d25_count,
            "active_count_d15": d15_count,
            "active_count_d5": d5_count,
            "risk_tier": risk_tier,
            "action": action,
            "recommended_exposure_pct": exp_pct,
            "benchmark_close": round(float(cur_close), 2),
            "benchmark_sma50": round(float(sma50), 2),
            "benchmark_sma200": round(float(sma200), 2),
            "below_50sma": bool(below_50sma),
            "below_200sma": bool(below_200sma),
            "active_distribution_days": [
                {"date": dd.date, "close": dd.close, "pct_change": dd.pct_change, "elapsed_sessions": el}
                for dd, el in active_dds
            ]
        }

    def detect_follow_through_day(
        self,
        df: pd.DataFrame,
        lookback_sessions: int = 60
    ) -> Dict[str, Any]:
        """
        Detects William O'Neil Follow-Through Day (FTD) State Machine:
        States:
          - NO_SIGNAL (normal trading)
          - CORRECTION (market declined >= 3.0% from recent 20-day high)
          - RALLY_ATTEMPT (market prints a green day / reversal after a swing low)
          - FTD_WINDOW (Day 4 to Day 10 of rally attempt)
          - FTD_CONFIRMED (Day 4-10 with gain >= 1.25% on volume > prior day)
          - RALLY_FAILED (price breaks below rally attempt low before FTD)
        """
        if len(df) < 25:
            return {"state": "NO_SIGNAL", "score": 50, "exposure_guidance": "NORMAL"}

        data = df.tail(lookback_sessions).copy()
        closes = data["Close"].values
        highs = data["High"].values if "High" in data.columns else closes
        lows = data["Low"].values if "Low" in data.columns else closes
        volumes = data["Volume"].values if "Volume" in data.columns else np.zeros(len(data))
        dates = [str(d.date()) if hasattr(d, 'date') else str(d) for d in data.index]

        # 1. Check if in correction (peak to current or recent trough >= 3.0%)
        peak_20 = float(np.max(highs[-20:]))
        cur_close = float(closes[-1])
        pct_from_peak = ((cur_close - peak_20) / peak_20) * 100.0

        if pct_from_peak > -3.0:
            return {
                "state": "CONFIRMED_UPTREND",
                "score": 85,
                "detail": f"Index within {pct_from_peak:.1f}% of 20-day peak (no active correction).",
                "recommended_exposure_pct": 100
            }

        # Find the swing low during this correction
        trough_idx = int(np.argmin(lows[-20:])) + (len(data) - 20)
        trough_low = float(lows[trough_idx])
        days_since_trough = (len(data) - 1) - trough_idx

        # Day 0 = trough day.
        # Rally Attempt starts when day 1 closes green (Close > Open or Close > prev Close)
        if days_since_trough == 0:
            return {
                "state": "CORRECTION",
                "score": 30,
                "detail": f"Index at new swing low ({trough_low:.1f}). Awaiting rally attempt.",
                "recommended_exposure_pct": 25
            }

        # Check subsequent days for FTD
        rally_day = 0
        ftd_found = False
        ftd_idx = -1

        for k in range(trough_idx + 1, len(data)):
            # If price undercuts the trough low, rally attempt failed
            if lows[k] < trough_low:
                return {
                    "state": "RALLY_FAILED",
                    "score": 20,
                    "detail": "Index undercut previous correction low. Correction ongoing.",
                    "recommended_exposure_pct": 25
                }

            rally_day += 1
            # Check for FTD between Day 4 and Day 10 (can occasionally occur on Day 3 if explosive)
            pct_gain = ((closes[k] - closes[k - 1]) / closes[k - 1]) * 100.0
            vol_surge = volumes[k] > volumes[k - 1] if volumes[k] > 0 else True

            if 4 <= rally_day <= 10 and pct_gain >= 1.25 and vol_surge:
                ftd_found = True
                ftd_idx = k
                break

        if ftd_found:
            sessions_since_ftd = (len(data) - 1) - ftd_idx
            # Check if post-FTD price held above FTD day low
            ftd_low = lows[ftd_idx]
            if np.min(lows[ftd_idx:]) < ftd_low * 0.995:
                return {
                    "state": "FTD_INVALIDATED",
                    "score": 35,
                    "detail": "FTD low breached. Market correction resumed.",
                    "recommended_exposure_pct": 35
                }
            return {
                "state": "FTD_CONFIRMED",
                "score": 90,
                "detail": f"Follow-Through Day confirmed {sessions_since_ftd} sessions ago on {dates[ftd_idx]} (+{pct_gain:.2f}% on higher volume). Market bottom validated.",
                "recommended_exposure_pct": 100
            }

        if 1 <= rally_day <= 3:
            return {
                "state": "RALLY_ATTEMPT",
                "score": 45,
                "detail": f"Day {rally_day} of rally attempt from low {trough_low:.1f}. Awaiting Day 4-10 FTD confirmation before aggressive buying.",
                "recommended_exposure_pct": 50
            }

        if 4 <= rally_day <= 10:
            return {
                "state": "FTD_WINDOW",
                "score": 55,
                "detail": f"Day {rally_day} of rally attempt. In prime FTD window. Watch for +1.25% expansion day on above-average volume.",
                "recommended_exposure_pct": 60
            }

        return {
            "state": "RALLY_STALLED",
            "score": 40,
            "detail": f"Rally attempt reached Day {rally_day} without an explosive FTD.",
            "recommended_exposure_pct": 50
        }

    def evaluate_comprehensive_regime(self, benchmark_df: pd.DataFrame) -> Dict[str, Any]:
        """
        Synthesizes Distribution Days, FTD state machine, and 50/200 SMA regime
        into an actionable master regime decision.
        """
        dd_res = self.detect_distribution_days(benchmark_df)
        ftd_res = self.detect_follow_through_day(benchmark_df)

        # Unified regime classification
        if dd_res["risk_tier"] == "SEVERE" or ftd_res["state"] in ("RALLY_FAILED", "FTD_INVALIDATED"):
            regime = "BEAR_CORRECTION"
            max_swing_trades = 2
            exposure_pct = 25
            allow_new_entries = False
        elif dd_res["risk_tier"] == "HIGH" or ftd_res["state"] == "CORRECTION":
            regime = "DEFENSIVE"
            max_swing_trades = 4
            exposure_pct = 50
            allow_new_entries = False
        elif dd_res["risk_tier"] == "CAUTION" or ftd_res["state"] in ("RALLY_ATTEMPT", "FTD_WINDOW"):
            regime = "CAUTION"
            max_swing_trades = 5
            exposure_pct = 75
            allow_new_entries = True
        else:
            regime = "BULL_EXPANSION"
            max_swing_trades = 8
            exposure_pct = 100
            allow_new_entries = True

        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "regime": regime,
            "allow_new_entries": allow_new_entries,
            "max_concurrent_swing_trades": max_swing_trades,
            "target_portfolio_exposure_pct": exposure_pct,
            "distribution_days": dd_res,
            "follow_through_day": ftd_res
        }


# Global singleton instance
default_regime_engine = MarketRegimeEngine()


# =============================================================================
# MARKET-LAB PRE-SESSION ADAPTIVE REGIME CLASSIFIER (Kaufman ER + India VIX)
# =============================================================================
def get_pre_session_regime() -> Dict[str, Any]:
    """
    Computes today's pre-session market regime based on yesterday's close (from Market-Lab lab/regime.py).
    Combines Nifty 20/50 moving average alignment, Kaufman 10-day Efficiency Ratio (ER-10),
    and India VIX 5-day percentage delta.
    """
    import yfinance as yf
    try:
        nifty_hist = None
        vix_hist = None
        try:
            from angel_data_client import get_angel_historical_df, get_angel_client
            if get_angel_client():
                nifty_hist = get_angel_historical_df("^NSEI", days=260, interval="ONE_DAY")
                vix_hist = get_angel_historical_df("^INDIAVIX", days=100, interval="ONE_DAY")
        except Exception:
            pass

        if nifty_hist is None or nifty_hist.empty or len(nifty_hist) < 30:
            nifty = yf.Ticker("^NSEI")
            nifty_hist = nifty.history(period="6mo", interval="1d")

        if vix_hist is None or vix_hist.empty or len(vix_hist) < 5:
            vix = yf.Ticker("^INDIAVIX")
            vix_hist = vix.history(period="3mo", interval="1d")

        if nifty_hist.empty or len(nifty_hist) < 30:
            return {
                "status": "fallback",
                "nifty_trend": "MILD_BULL",
                "efficiency_ratio_10": 0.42,
                "india_vix": 14.5,
                "volatility_regime": "HEALTHY_NORMAL_VOL",
                "recommended_strategy_family": "BALANCED_QUALITY_PULLBACKS",
                "risk_officer_bias": "STANDARD_OPERATION"
            }

        c = nifty_hist["Close"]
        h = nifty_hist["High"]
        l = nifty_hist["Low"]

        e20 = c.ewm(span=20, adjust=False).mean()
        s50 = c.rolling(window=50).mean()
        s200 = c.rolling(window=200).mean()

        last_c = float(c.iloc[-1])
        last_e20 = float(e20.iloc[-1])
        last_s50 = float(s50.iloc[-1]) if len(s50.dropna()) else (last_c * 0.98)
        last_s200 = float(s200.iloc[-1]) if len(s200.dropna()) else (last_c * 0.92)

        # Kaufman Efficiency Ratio (10-day)
        direction_10 = abs(c.iloc[-1] - c.iloc[-11]) if len(c) >= 11 else abs(c.iloc[-1] - c.iloc[0])
        path_10 = c.diff().abs().iloc[-10:].sum() if len(c) >= 11 else 1.0
        er10 = round(float(direction_10 / max(path_10, 1e-6)), 3)

        rng5 = round(float(((h - l) / c * 100.0).iloc[-5:].mean()), 2)
        ret5 = round(float(((c.iloc[-1] - c.iloc[-6]) / c.iloc[-6]) * 100.0), 2) if len(c) >= 6 else 0.0

        if not vix_hist.empty and len(vix_hist) >= 5:
            last_vix = round(float(vix_hist["Close"].iloc[-1]), 2)
            prev_5_vix = float(vix_hist["Close"].iloc[-6]) if len(vix_hist) >= 6 else float(vix_hist["Close"].iloc[0])
            vix_chg5 = round(((last_vix - prev_5_vix) / max(prev_5_vix, 1.0)) * 100.0, 2)
        else:
            last_vix = 14.2
            vix_chg5 = 0.0

        is_nifty_up = bool(last_c > last_e20 and last_e20 > last_s50 and last_c > last_s200)
        is_nifty_down = bool(last_c < last_e20 and last_e20 < last_s50)

        if is_nifty_up:
            trend_label = "STRONG_BULL" if er10 >= 0.45 else "MILD_BULL"
        elif is_nifty_down:
            trend_label = "BEAR_TREND"
        else:
            trend_label = "CHOPPY_SIDEWAYS"

        if last_vix < 13.0:
            vol_label = "COMPRESSED_LOW_VOL"
        elif last_vix <= 17.5:
            vol_label = "HEALTHY_NORMAL_VOL"
        elif last_vix <= 22.0:
            vol_label = "ELEVATED_VOLATILITY"
        else:
            vol_label = "HIGH_FEAR_PANIC"

        if is_nifty_up and er10 >= 0.35:
            rec_family = "TREND_BREAKOUTS_AND_MOMENTUM"
            rec_rationale = "Nifty 50 in Stage 2 trend with high efficiency ratio (>0.35). Favor 20-Day Breakouts, Supertrend Flips, and 20 EMA Pullbacks."
            gate_bias = "AGGRESSIVE_DEPLOYMENT"
        elif last_vix > 20.0 or (not is_nifty_up and er10 < 0.25):
            rec_family = "MEAN_REVERSION_DIPS"
            rec_rationale = "Choppy or elevated volatility regime. Favor Lower Bollinger Reversals, 3 Down Days, and Connors RSI(2) washouts."
            gate_bias = "SELECTIVE_CAPITAL_PRESERVATION"
        else:
            rec_family = "BALANCED_QUALITY_PULLBACKS"
            rec_rationale = "Normal multi-regime distribution. Balance Minervini Stage 2 leaders with tight risk-reward stops."
            gate_bias = "STANDARD_OPERATION"

        return {
            "status": "success",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "nifty_close": round(last_c, 2),
            "nifty_ema20": round(last_e20, 2),
            "nifty_sma50": round(last_s50, 2),
            "nifty_sma200": round(last_s200, 2),
            "nifty_trend": trend_label,
            "efficiency_ratio_10": er10,
            "trendiness": "TRENDING" if er10 >= 0.40 else ("MODERATE" if er10 >= 0.25 else "CHOPPY"),
            "range_5d_pct": rng5,
            "return_5d_pct": ret5,
            "india_vix": last_vix,
            "india_vix_5d_change_pct": vix_chg5,
            "volatility_regime": vol_label,
            "recommended_strategy_family": rec_family,
            "risk_officer_bias": gate_bias,
            "rationale": rec_rationale
        }
    except Exception as e:
        logger.error(f"Error computing pre-session regime: {e}")
        return {
            "status": "error",
            "message": str(e),
            "nifty_trend": "MILD_BULL",
            "recommended_strategy_family": "BALANCED_QUALITY_PULLBACKS"
        }


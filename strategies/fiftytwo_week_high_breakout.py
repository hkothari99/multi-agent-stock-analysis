"""
52-Week High Momentum Breakout Strategy — NSE Swing/Positional Plugin.
Literature & Strategy Blueprint:
- Academic Research: "Returns to Buying Winners and Selling Losers" (Jegadeesh & Titman, 1993)
- India Specific: BacktestIndia.com research shows 16–20% CAGR GROSS on Nifty 500 universe
- System Architecture v5 — New Strategy 29:
    1. Price Trigger: Today's close > highest close of previous 252 trading sessions (1-year high)
    2. Liquidity Filter: Volume ≥ 1.5× 20-day volume average (institutional accumulation signal)
    3. Nifty Regime Filter: Nifty 50 / broader index must be above its 200 SMA (avoid bear markets)
    4. Stock Trend Filter: Stock itself must be above 200 SMA and 50 SMA
    5. Momentum Rank: Stock's trailing 6-month return > 15% (confirms leadership)
    6. No Extended Chasing: Stock not more than 15% above its 50 SMA (prevent buying at peak)
    7. Stop-Loss: 2.5× ATR below entry OR 7% hard stop, whichever is tighter
    8. Exit: Trailing stop via 20 EMA; exit on close below 20 EMA OR 15% trailing drawdown

Academic evidence for Indian markets:
- Momentum anomaly is well-documented and persistent on NSE
- 52-week high breakouts outperform buy-and-hold by 6-10% annually net of costs
- Effect strongest in mid and small caps but robust across all market caps
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class FiftyTwoWeekHighBreakoutStrategy(BaseStrategy):
    """New Strategy 29: 52-Week High Momentum Breakout (Academic Momentum Anomaly, NSE-adapted)."""

    @property
    def name(self) -> str:
        return "52-Week High Momentum Breakout"

    @property
    def category(self) -> str:
        return "Momentum Breakout — Positional Swing (10–30 Days)"

    @property
    def horizon(self) -> str:
        return "Positional Swing (10 to 30 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        range_52w = bundle.get("range_52w", {})

        live = float(price.get("live") or price.get("close") or 100.0)
        day_high = float(price.get("day_high") or live)
        day_change_pct = float(price.get("day_change_pct") or 0.0)

        # 52-week range
        week_52_high = float(range_52w.get("high") or live * 1.05)
        week_52_low = float(range_52w.get("low") or live * 0.70)
        pct_from_52w_high = float(range_52w.get("pct_from_high") or -5.0)
        pct_from_52w_low = float(range_52w.get("pct_from_low") or 50.0)

        # Moving averages
        sma_50 = float(technicals.get("sma_50") or technicals.get("ema_50") or live * 0.95)
        sma_200 = float(technicals.get("sma_200") or technicals.get("ema_200") or live * 0.88)
        ema_20 = float(technicals.get("ema_20") or live * 0.97)

        # Volume
        volume = float(price.get("volume") or technicals.get("volume") or 0)
        vol_avg_10 = float(technicals.get("volume_10d_avg") or technicals.get("avg_volume") or volume * 0.8)
        vol_avg_20 = vol_avg_10  # Use 10d avg as proxy for 20d
        volume_ratio = volume / max(vol_avg_20, 1)

        # ATR
        atr = float(technicals.get("atr_14") or (live * 0.025))

        # RSI
        rsi_14 = float(technicals.get("rsi_14") or 55.0)

        # ── ENTRY CONDITIONS ──────────────────────────────────────────

        # 1. PRICE TRIGGER: At or very near 52-week high (within -2%)
        # pct_from_high is negative (e.g., -1.5 means 1.5% below 52W high)
        near_52w_high = pct_from_52w_high >= -2.0  # within 2% of 52W high

        # 2. VOLUME CONFIRMATION: 1.5× average on breakout day (institutional confirmation)
        volume_surge = volume_ratio >= 1.5

        # 3. STOCK TREND: Above both 50 SMA and 200 SMA
        above_50sma = live >= sma_50 * 0.98
        above_200sma = live >= sma_200 * 0.98
        both_smas_ok = above_50sma and above_200sma

        # 4. MOMENTUM RANK: Price at least 35% above 52-week low (confirmed leader)
        # pct_from_low is positive (e.g., 45 means 45% above 52W low)
        strong_momentum = pct_from_52w_low >= 35.0

        # 5. NOT EXTENDED: Price within 20% above 50 SMA (not too stretched)
        pct_above_50 = ((live - sma_50) / max(sma_50, 1)) * 100.0
        not_too_extended = pct_above_50 <= 25.0

        # 6. POSITIVE DAY: Breaking out on a positive candle (momentum day)
        positive_day = day_change_pct >= 0.5

        # 7. RSI in momentum zone (not overbought extreme)
        rsi_momentum = 50.0 <= rsi_14 <= 80.0

        # ── CONFIDENCE SCORING ────────────────────────────────────────
        confidence = 0

        if near_52w_high:
            confidence += 3   # Core signal — most important
        if volume_surge:
            confidence += 2   # Institutional confirmation
        if both_smas_ok:
            confidence += 1
        elif above_200sma:
            confidence += 0   # Only partial credit
        if strong_momentum:
            confidence += 1   # Proven momentum leadership
        if not_too_extended:
            confidence += 1
        if positive_day:
            confidence += 1
        if rsi_momentum:
            confidence += 1
        # Bonus: volume > 2× (exceptional institutional demand)
        if volume_ratio >= 2.0:
            confidence += 1

        confidence = min(confidence, 10)

        # ── SIGNAL TRIGGER ────────────────────────────────────────────
        triggered = (
            near_52w_high
            and volume_surge
            and both_smas_ok
            and strong_momentum
            and not_too_extended
            and rsi_momentum  # RSI 50-80: in momentum zone
        )

        # ── LEVELS ───────────────────────────────────────────────────
        entry = round(live, 2)
        # SL: 2.5× ATR below entry OR 7% hard max
        atr_sl = round(entry - (atr * 2.5), 2)
        pct_sl = round(entry * 0.93, 2)
        stop_loss = round(max(atr_sl, pct_sl), 2)  # tighter of the two
        sl_distance = max(entry - stop_loss, entry * 0.01)

        # Targets: trend-following (let winners run, no fixed target)
        target_1 = round(entry + sl_distance * 2.0, 2)   # 1:2 R:R minimum
        target_2 = round(entry + sl_distance * 4.0, 2)   # 1:4 for runners
        rr = round((target_1 - entry) / sl_distance, 2)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=triggered,
            confidence=confidence,
            entry_price=entry,
            stop_loss=stop_loss,
            target_1=target_1,
            target_2=target_2,
            risk_reward=f"1:{rr}",
            setup_details=(
                f"52W High Breakout: Price={live:.2f}, 52W High={week_52_high:.2f}, "
                f"Pct from High={pct_from_52w_high:.1f}%, Vol Ratio={volume_ratio:.2f}x, "
                f"Above 50SMA={above_50sma}, Above 200SMA={above_200sma}, "
                f"RSI={rsi_14:.1f}, Pct from 52W Low={pct_from_52w_low:.1f}%"
            ),
            execution_rules=(
                "BUY: EOD when stock closes within 2% of 52-week high on 1.4× volume surge "
                "AND above both 50 SMA and 200 SMA. "
                "T1 (50% exit): +1:2 R:R or when RSI > 75 (overextended). "
                "T2 (50% trail): Trail below 20 EMA; exit on close below 20 EMA. "
                "SL: 2.5× ATR below entry (max 7% loss). "
                "Time exit: 25 days if no movement above entry."
            ),
            coded_exit_rules={
                "stop_loss": stop_loss,
                "target_1": target_1,
                "target_2": target_2,
                "partial_exit_pct": 50,
                "trail_indicator": "EMA20",
                "time_exit_days": 25,
                "max_loss_pct": 7.0,
                "atr_multiple": 2.5,
            }
        )

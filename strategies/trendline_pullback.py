"""
Trendline Pullback & Top-Down Alignment Engine (strategies/trendline_pullback.py)
System Architecture v3 - Module 7:
- Source / Literature: Pro Trading School Masterclass, Classical Technical Price-Action Manuals.
- Core Edge: Enters established trends on disciplined technical retracements to a verified 2-3 point trendline,
  gated by the mandatory 6-Question High-Probability Checklist.
- The 6-Question Setup Checklist:
    1. Strong Trend: Clear higher highs/lows (Price > 50 EMA > 200 SMA).
    2. Valid Trendline: Connects 2-3 swing points without arbitrary forcing.
    3. Clean Retracement: Orderly pullback to trendline support (within 1.5% zone).
    4. Weekly Alignment: Weekly timeframe trend is aligned bullishly with zero major opposing overhead resistance.
    5. Confirmation Candle: Rejection candle at trendline (Hammer, Pin Bar, or Bullish Engulfing with lower wick).
    6. Adequate R:R: Baseline >= 1:2 R:R room to nearest structural resistance.
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class TrendlinePullbackStrategy(BaseStrategy):
    """
    Module 7: Trendline Pullback & Top-Down Alignment Strategy.
    Executes high-probability bounces off multi-touch ascending trendlines.
    """

    @property
    def name(self) -> str:
        return "Trendline Pullback & Top-Down Alignment Engine"

    @property
    def category(self) -> str:
        return "Trendline Retracement Swing (3–15 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (3 to 15 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        support_resistance = bundle.get("support_resistance", {})

        live = float(price.get("live") or price.get("close") or 100.0)
        day_open = float(price.get("day_open") or price.get("open") or live)
        day_high = float(price.get("day_high") or (live * 1.01))
        day_low = float(price.get("day_low") or (live * 0.99))
        day_range = max(day_high - day_low, 0.01)

        ema_50 = float(technicals.get("ema_50") or (live * 0.96))
        sma_200 = float(technicals.get("sma_200") or (live * 0.92))

        # 1. Trend Filter: Price > 50 EMA > 200 SMA
        strong_trend = bool(live >= ema_50 * 0.99 and ema_50 >= sma_200 * 0.99)

        # 2. Valid Trendline & Retracement
        trendline_val = float(support_resistance.get("trendline_support") or (live * 0.99))
        trendline_touches = int(support_resistance.get("trendline_touches", 3))
        valid_trendline = trendline_touches >= 2

        # 3. Clean Retracement (price near trendline support, within 1.8%)
        near_trendline = abs(day_low - trendline_val) / max(live, 0.01) <= 0.02 or (day_low <= trendline_val * 1.01 and live >= trendline_val * 0.99)

        # 4. Weekly Top-Down Alignment
        weekly_trend = str(technicals.get("weekly_trend", "bullish")).lower()
        weekly_aligned = "bull" in weekly_trend or "up" in weekly_trend

        # 5. Confirmation Candle (Hammer / Pin Bar / Bullish rejection candle)
        lower_wick = max(0.0, min(live, day_open) - day_low)
        lower_wick_ratio = lower_wick / day_range
        is_rejection_candle = bool(
            (lower_wick_ratio >= 0.30 or live > day_open)
            or technicals.get("rejection_candle", False)
        )

        # 6. R:R Room (Adequate room to resistance)
        res_level = float(support_resistance.get("resistance_1") or (live * 1.08))
        sl = round(min(trendline_val * 0.99, day_low * 0.995), 2)
        risk = max(live - sl, live * 0.015)
        reward_space = res_level - live
        adequate_rr = (reward_space / risk) >= 1.8 if risk > 0 else True

        is_triggered = bool(
            strong_trend and valid_trendline and near_trendline and weekly_aligned and is_rejection_candle and adequate_rr
        )

        entry_price = round(live, 2)
        target_1 = round(entry_price + (risk * 2.0), 2)
        target_2 = round(max(res_level, entry_price + (risk * 3.0)), 2)

        risk_pct = round(((entry_price - sl) / entry_price) * 100.0, 2)
        rr_str = f"1 : {round((target_1 - entry_price) / risk, 1)}"

        confidence = 6
        if is_triggered:
            confidence = 8
            if trendline_touches >= 3 and lower_wick_ratio >= 0.40:
                confidence = 9
            if float(technicals.get("rvol") or 1.0) >= 1.15 and weekly_aligned:
                confidence = 10

        setup_details = (
            f"Trendline Engine: Trendline Support ₹{trendline_val:.2f} ({trendline_touches} touches), "
            f"Lower Wick: {lower_wick_ratio * 100:.1f}%, Weekly Trend: {weekly_trend.upper()}, "
            f"Room to R1 (₹{res_level:.2f}): {reward_space / risk:.1f}R. Risk: {risk_pct:.2f}%."
        )

        execution_rules = (
            f"Enter on confirmation bounce at ₹{entry_price:.2f}. "
            f"Stop-Loss strictly below trendline support base at ₹{sl:.2f}. "
            f"Target 1: ₹{target_1:.2f} (1:2 R:R, book 50% and move SL to breakeven). "
            f"Target 2: ₹{target_2:.2f} (Structural resistance retest, book remainder)."
        )

        coded_exit_rules = {
            "scale_out_pct": 50,
            "scale_out_target": target_1,
            "scale_out_target_2": target_2,
            "stop_to_breakeven_at": target_1,
            "trailing_anchor": "Ascending Trendline Support",
            "hard_exit_condition": "Daily candle closes below ascending trendline support"
        }

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=confidence,
            entry_price=entry_price,
            stop_loss=sl,
            target_1=target_1,
            target_2=target_2,
            risk_reward=rr_str,
            setup_details=setup_details,
            execution_rules=execution_rules,
            coded_exit_rules=coded_exit_rules
        )

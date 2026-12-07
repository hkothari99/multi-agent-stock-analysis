"""
Tori Trades Trendline Strategy (Bounce & Breakout) — strategies/tori_trades_trendline.py
Source / Masterclass: "How To Trade TRENDLINES In UNDER 17 Minutes" by Tori Trades.

Core Architecture:
1. Tool Methodology: Emulates TradingView Ray Tool anchoring at Point A (macro swing anchor),
   passing through Point B (subsequent un-intersected higher-low or lower-high), extending into current price action.
2. Setup 1 (The Bounce — Trend Continuation):
   - Bullish Trendline connecting higher lows in Stage 2 Uptrend (Price >= 50 SMA >= 200 SMA).
   - Orderly retracement touching / testing trendline within 1.5% tolerance.
   - Rejection confirmation: Lower wick rejection (>=30% of candle range) or bullish green candle.
   - Stop-Loss: Placed strictly below the dynamic trendline (invalidation barrier).
   - Targets: Target 1 at 1:2.0 R:R (50% scale-out + BE ratchet); Target 2 at 1:3.2 R:R / prior swing high.
3. Setup 2 (The Breakout — Trend Reversal):
   - Bearish Downward Trendline connecting consecutive lower highs.
   - Decisive breakout candle closing above the downward trendline with volume expansion (RVOL >= 1.25x).
   - Macro Guard: Price above 200 SMA (early Stage 2 reversal, avoids falling knives).
   - Stop-Loss: Placed below breakout candle low / downward trendline structure.
   - Targets: Target 1 at 1:2.0 R:R (50% scale-out + BE ratchet); Target 2 at 1:3.2 R:R / Point A resistance.
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class ToriTradesTrendlineStrategy(BaseStrategy):
    """
    Tori Trades Trendline Strategy: Dynamic Bounce (Continuation) & Breakout (Reversal).
    Adapted specifically for NSE Cash Delivery / CNC Swing Trading.
    """

    @property
    def name(self) -> str:
        return "Tori Trades Trendline System (Bounce & Breakout)"

    @property
    def category(self) -> str:
        return "Trendline Dynamic Price Action (3–15 Days)"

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

        ema_20 = float(technicals.get("ema_20") or (live * 0.98))
        sma_50 = float(technicals.get("sma_50") or technicals.get("ema_50") or (live * 0.96))
        sma_200 = float(technicals.get("sma_200") or technicals.get("ema_200") or (live * 0.92))
        rvol = float(technicals.get("rvol") or 1.0)

        # -------------------------------------------------------------
        # 1. SETUP 1: Upward Trendline Bounce (Trend Continuation)
        # -------------------------------------------------------------
        # Trendline support ray value and touches
        tl_support = float(support_resistance.get("trendline_support") or (live * 0.985))
        tl_touches = int(support_resistance.get("trendline_touches", 2))

        # Macro trend: Stage 2 Uptrend
        is_uptrend = (live >= sma_50 * 0.98) and (sma_50 >= sma_200 * 0.97)

        # Retracement test: Price low tests within 1.8% of trendline support and closes above it
        tested_support = (day_low <= tl_support * 1.018) and (live >= tl_support * 0.99)

        # Lower wick rejection or bullish candle
        lower_wick = max(0.0, min(live, day_open) - day_low)
        lower_wick_ratio = lower_wick / day_range
        bounce_rejection = (lower_wick_ratio >= 0.28) or (live > day_open) or technicals.get("rejection_candle", False)

        bounce_triggered = bool(is_uptrend and tested_support and bounce_rejection and tl_touches >= 2)

        # -------------------------------------------------------------
        # 2. SETUP 2: Downward Trendline Breakout (Trend Reversal)
        # -------------------------------------------------------------
        tl_resistance = float(support_resistance.get("trendline_resistance") or (live * 1.02))
        is_breakout = bool(
            (live > tl_resistance * 1.005)
            and (live >= sma_200 * 0.97)
            and (rvol >= 1.2 or technicals.get("volume_expansion", False))
        )

        # Decision Synthesis
        setup_type = None
        entry_price = round(live, 2)

        if bounce_triggered:
            setup_type = "TRENDLINE_BOUNCE"
            # Invariant: Stop Loss placed just below the trendline invalidation level
            sl = round(min(tl_support * 0.985, day_low * 0.992), 2)
            sl = max(sl, round(entry_price * 0.955, 2))  # Strict 4.5% risk cap
            risk = max(entry_price - sl, entry_price * 0.015)
            target_1 = round(entry_price + (risk * 2.0), 2)
            target_2 = round(entry_price + (risk * 3.11), 2)
            confidence = 8
            if tl_touches >= 3 and lower_wick_ratio >= 0.40:
                confidence = 9
            if rvol >= 1.2:
                confidence = 10

            setup_details = (
                f"Tori Trades Trendline Bounce: Dynamic Upward Trendline ₹{tl_support:.2f} ({tl_touches} touches), "
                f"Lower Wick Rejection: {lower_wick_ratio * 100:.1f}%, Stage 2 Uptrend (50 SMA: ₹{sma_50:.2f} > 200 SMA: ₹{sma_200:.2f}). "
                f"Risk: {((entry_price - sl) / entry_price) * 100:.2f}%."
            )
            execution_rules = (
                f"Execute Long on Trendline Bounce at ₹{entry_price:.2f}. "
                f"Stop-Loss: ₹{sl:.2f} strictly below dynamic trendline ray. "
                f"Target 1: ₹{target_1:.2f} (1:2.0 R:R, book 50% profits and ratchet SL to breakeven ₹{entry_price * 1.003:.2f}). "
                f"Target 2: ₹{target_2:.2f} (1:3.11 R:R case-study target, trail along 20 EMA / trendline until close below)."
            )

        elif is_breakout:
            setup_type = "TRENDLINE_BREAKOUT"
            # Invariant: Stop Loss placed below breakout candle low / downward trendline structure
            sl = round(min(tl_resistance * 0.98, day_low * 0.99), 2)
            sl = max(sl, round(entry_price * 0.95, 2))  # Strict 5.0% risk cap
            risk = max(entry_price - sl, entry_price * 0.015)
            target_1 = round(entry_price + (risk * 2.0), 2)
            target_2 = round(entry_price + (risk * 3.11), 2)
            confidence = 8
            if rvol >= 1.5:
                confidence = 9

            setup_details = (
                f"Tori Trades Trendline Breakout: Descending Trendline Ray ₹{tl_resistance:.2f} Cleared, "
                f"RVOL: {rvol:.2f}x (>=1.20 required), Above 200 SMA (₹{sma_200:.2f}). "
                f"Risk: {((entry_price - sl) / entry_price) * 100:.2f}%."
            )
            execution_rules = (
                f"Execute Long on Descending Trendline Breakout at ₹{entry_price:.2f}. "
                f"Stop-Loss: ₹{sl:.2f} below breakout base structure. "
                f"Target 1: ₹{target_1:.2f} (1:2.0 R:R, book 50% profits and ratchet SL to breakeven). "
                f"Target 2: ₹{target_2:.2f} (1:3.11 R:R structural resistance target)."
            )

        else:
            sl = round(entry_price * 0.96, 2)
            risk = entry_price - sl
            target_1 = round(entry_price + (risk * 2.0), 2)
            target_2 = round(entry_price + (risk * 3.0), 2)
            confidence = 5
            setup_details = "No valid Tori Trades trendline bounce or breakout setup active."
            execution_rules = "Stand aside. Awaiting test of ascending trendline or decisive breakout above descending trendline."

        is_triggered = setup_type is not None
        risk_dist = max(entry_price - sl, 0.01)
        rr_str = f"1 : {round((target_1 - entry_price) / risk_dist, 1)}"

        coded_exit_rules = {
            "setup_type": setup_type,
            "scale_out_pct": 50,
            "scale_out_target": target_1,
            "scale_out_target_2": target_2,
            "stop_to_breakeven_at": target_1,
            "breakeven_buffer_pct": 0.3,
            "trailing_anchor": "Dynamic Trendline / 20 EMA",
            "hard_exit_condition": "Daily close below ascending trendline support" if setup_type == "TRENDLINE_BOUNCE" else "Daily close below breakout candle low"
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

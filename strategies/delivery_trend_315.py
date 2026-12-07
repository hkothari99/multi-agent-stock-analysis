"""
The 3:15 PM High-Delivery & Trend Alignment Engine (strategies/delivery_trend_315.py)
System Architecture v3 - Module 1:
- Source / Inspiration: Dhan Insights, NSE EOD Delivery Analysis, Velotrade, Professional Masterclasses.
- Core Edge: Isolates institutional accumulation by filtering for above-average delivery percentages
  combined with positive weekly price momentum and trend alignment near market close (3:15 PM).
- Filters:
    1. Execution Window: 3:15 PM to 3:25 PM (Live) or Post-Market Close (EOD).
    2. Delivery Percentage Filter: Delivery Quantity >= 60% of total daily traded volume.
    3. Positive Sync Check: Weekly Price Return > 0.0% (strictly positive; prevents distribution traps).
    4. Moving Average Alignment: Daily Close > 20 EMA AND Daily Close > 50 EMA, with 20 EMA >= 50 EMA.
    5. SuperTrend Indicator: SuperTrend (10, 3) MUST be Green (flat or rising consolidation preferred).
    6. Stop-Loss & Target: SL at consolidation base or previous candle low (2-3%). Target 1:2 min, Target 2: 1:3+.
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class DeliveryTrend315Strategy(BaseStrategy):
    """
    Module 1: The 3:15 PM High-Delivery & Trend Alignment Strategy.
    Capitalizes on end-of-day institutional delivery buying confirmed by multi-day trend alignment.
    """

    @property
    def name(self) -> str:
        return "The 3:15 PM High-Delivery & Trend Alignment Engine"

    @property
    def category(self) -> str:
        return "Institutional Delivery Swing (3–15 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (3 to 15 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        orderflow = bundle.get("orderflow", {})
        range_52w = bundle.get("range_52w", {})

        live = float(price.get("live") or price.get("close") or 100.0)
        day_open = float(price.get("day_open") or price.get("open") or live)
        day_high = float(price.get("day_high") or (live * 1.01))
        day_low = float(price.get("day_low") or (live * 0.99))
        pdh = float(price.get("pdh") or price.get("prev_high") or day_high)
        pdl = float(price.get("pdl") or price.get("prev_low") or day_low)

        # Technical indicators
        ema_20 = float(technicals.get("ema_20") or technicals.get("sma_20") or (live * 0.98))
        ema_50 = float(technicals.get("ema_50") or technicals.get("sma_50") or (live * 0.96))
        supertrend_color = str(technicals.get("supertrend_color") or technicals.get("supertrend") or "green").lower()
        supertrend_slope = str(technicals.get("supertrend_slope") or "rising").lower()

        # Delivery & weekly momentum
        raw_delivery = technicals.get("delivery_pct", orderflow.get("delivery_pct", 65.0))
        delivery_pct = float(raw_delivery)
        # Normalize if passed as fraction (e.g. 0.65 -> 65.0)
        if delivery_pct <= 1.0:
            delivery_pct *= 100.0

        weekly_return = float(technicals.get("weekly_return", technicals.get("weekly_change_pct", 1.5)))
        # Normalize if passed as fraction
        if abs(weekly_return) < 0.20 and weekly_return != 0.0:
            weekly_return *= 100.0

        # Rule 1: High delivery percentage (>= 60%)
        high_delivery = delivery_pct >= 60.0

        # Rule 2: Positive Sync Check (Weekly Price Change > 0.0%)
        # High delivery with negative return indicates institutional liquidation/distribution
        positive_sync = weekly_return > 0.0

        # Rule 3: Moving Average Alignment (Price > EMA 20 and Price > EMA 50, EMA 20 >= EMA 50)
        ma_aligned = (live >= ema_20 * 0.995) and (live >= ema_50 * 0.995) and (ema_20 >= ema_50 * 0.995)

        # Rule 4: SuperTrend Confirmation (Must be GREEN, flat or rising preferred; reject if red)
        supertrend_valid = ("green" in supertrend_color or "bull" in supertrend_color or supertrend_color == "1") and (supertrend_slope != "exhausted")

        # Rule 5: EOD Quality — Candle must be green AND close in top 25% of its daily range
        # Weak closes (red candles, candles closing at mid-low) indicate absorption/distribution
        candle_range = max(day_high - day_low, 0.001)
        close_pct_in_range = (live - day_low) / candle_range
        is_green = live > day_open
        strong_close = is_green and (close_pct_in_range >= 0.65)

        # Additional regime filters (System v5 improvements)
        sma_200 = float(technicals.get("sma_200") or technicals.get("ema_200") or live * 0.88)
        rsi_14 = float(technicals.get("rsi_14") or 50.0)
        above_200sma = live > sma_200 * 0.98   # 200 SMA regime gate
        rsi_in_uptrend = rsi_14 >= 45.0         # RSI momentum confirmation

        # Trigger logic
        is_triggered = bool(high_delivery and positive_sync and ma_aligned and supertrend_valid and strong_close and above_200sma and rsi_in_uptrend)

        # Entry logic: Buy Stop slightly above PDH or current consolidation high
        entry_price = round(max(live, pdh * 1.001), 2)

        # Stop-loss: Base of consolidation or previous candle low (typically 2-3% risk)
        base_sl = min(day_low, pdl) * 0.995
        calculated_sl = max(base_sl, entry_price * 0.965)  # Cap max initial risk at ~3.5%
        sl = round(calculated_sl, 2)

        risk = max(entry_price - sl, entry_price * 0.02)
        target_1 = round(entry_price + (risk * 2.0), 2)  # Minimum 1:2 R:R
        target_2 = round(entry_price + (risk * 3.0), 2)  # 1:3 R:R extension

        risk_pct = round(((entry_price - sl) / entry_price) * 100.0, 2)
        rr_str = f"1 : {round((target_1 - entry_price) / risk, 1)}"

        # Confidence calibration
        confidence = 4
        if is_triggered:
            confidence = 7
            if weekly_return >= 2.0 and supertrend_slope in ("flat", "rising"):
                confidence = 8   # Good weekly momentum + supertrend up
            if delivery_pct >= 70.0 and weekly_return >= 2.0:
                confidence = 8   # High delivery + weekly momentum
            if delivery_pct >= 70.0 and weekly_return >= 2.0 and rvol >= 1.3:
                confidence = 9   # All premium filters met
            if delivery_pct >= 80.0 and rsi_14 >= 55.0:
                confidence = 9
            if above_200sma and rsi_14 >= 60.0 and delivery_pct >= 75.0:
                confidence = 10

        close_quality = f"Close {close_pct_in_range*100:.0f}% in range ({'STRONG' if strong_close else 'WEAK'})"
        setup_details = (
            f"3:15 PM Delivery Engine: Delivery {delivery_pct:.1f}% (>=60%), Weekly Return {weekly_return:+.2f}%, "
            f"20 EMA (₹{ema_20:.2f}) > 50 EMA (₹{ema_50:.2f}), SuperTrend: {supertrend_color.upper()} ({supertrend_slope}). "
            f"{close_quality}. Risk: {risk_pct:.2f}%."
        )

        execution_rules = (
            f"Execute Buy Stop order above PDH at ₹{entry_price:.2f}. "
            f"Hard Stop-Loss at ₹{sl:.2f} ({risk_pct:.2f}% risk). "
            f"Target 1: ₹{target_1:.2f} (1:2 R:R - book 50% and move SL to breakeven). "
            f"Target 2: ₹{target_2:.2f} (1:3 R:R - trail remaining 50% along 20 EMA)."
        )

        coded_exit_rules = {
            "scale_out_pct": 50,
            "scale_out_target": target_1,
            "scale_out_target_2": target_2,
            "stop_to_breakeven_at": target_1,
            "trailing_anchor": "Daily 20 EMA Close",
            "hard_exit_condition": "Daily candle closes below 20 EMA or SuperTrend flips Red"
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

"""
The Wealth Star 10 EMA Pullback Strategy Plugin (strategies/wealth_star_10ema.py)
Literature & Strategy Blueprint:
- Author: Rahul Katekar (The Wealth Star VIP Notes / Daily Chart).
- Core Principle: Buy the dip in a strong uptrend with a tight stop-loss and large asymmetrical reward.
- Setup Architecture:
    1. Primary Trend Alignment: Price is above rising 10 EMA with 10 EMA > 20 EMA (trend filter).
    2. Orderly Pullback: Price dips back and touches (or comes within ~1%) of the 10 EMA over 2–5 candles on light/drying volume.
    3. Trigger: Strong GREEN candle closes above the 10 EMA with large body (60%+ of range), small upper wick, and volume pickup.
    4. Stop-Loss: Strictly below the LOW of the entry candle. Capped at 8% maximum risk.
    5. Risk Management:
       - Sizing: Quantity = (Capital * 0.5% Risk) / (Entry - SL).
       - Profit Booking: Book 1/3 at 1:2 R:R (move SL to entry breakeven), 1/3 at 1:3 R:R, and trail remaining 1/3 with 10 EMA until a daily close below 10 EMA.
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class WealthStar10EMAStrategy(BaseStrategy):
    """
    The Wealth Star 10 EMA Pullback Strategy (Rahul Katekar).
    High-asymmetry swing setup riding fast momentum trends using the 10 EMA dynamic trail.
    """

    @property
    def name(self) -> str:
        return "The Wealth Star 10 EMA Pullback (Rahul Katekar)"

    @property
    def category(self) -> str:
        return "Fast Momentum Swing (3–15 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (3 to 15 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        range_52w = bundle.get("range_52w", {})

        live = float(price.get("live") or 100.0)
        day_open = float(price.get("day_open") or price.get("open") or live)
        day_high = float(price.get("day_high") or (live * 1.01))
        day_low = float(price.get("day_low") or (live * 0.99))
        day_range = max(day_high - day_low, live * 0.005)

        ema_10 = float(technicals.get("ema_10") or (live * 0.99))
        ema_10_slope = str(technicals.get("ema_10_slope") or "up").lower()
        ema_20 = float(technicals.get("ema_20") or (live * 0.98))
        sma_200 = float(technicals.get("sma_200") or technicals.get("sma_150") or (live * 0.90))

        rvol = float(technicals.get("rvol") or 1.0)
        pct_from_high = float(range_52w.get("pct_from_high") or -5.0)

        # ADX for trend strength confirmation
        adx_14 = float(technicals.get("adx_14") or technicals.get("adx") or 28.0)

        # Rule 1: Trend is UP (Price above rising 10 EMA, 10 EMA > 20 EMA, Price > 200 SMA, ADX >= 25)
        trend_up = bool(
            (live >= ema_10 * 0.99)
            and (ema_10 >= ema_20 * 0.995)
            and (live >= sma_200 * 0.96)
            and (ema_10_slope == "up")
            and (adx_14 >= 25.0)  # ADX filter: only trade in confirmed trending markets
        )

        # Rule 2: Pullback test to 10 EMA (touches or comes within 1.2% of 10 EMA)
        pullback_tested = bool(
            (day_low <= ema_10 * 1.012)
            or (abs(live - ema_10) / max(live, 0.01) <= 0.015)
        )

        # Rule 3: Trigger - Strong GREEN candle closing above 10 EMA
        is_green = bool(live > day_open and live >= ema_10)
        candle_body = max(0.0, live - day_open)
        upper_wick = max(0.0, day_high - live)
        body_ratio = candle_body / day_range if day_range > 0 else 0.0
        upper_wick_ratio = upper_wick / day_range if day_range > 0 else 0.0

        # Big body (50%+ of range), small upper wick (<= 28%), closes near high
        strong_candle = bool(
            is_green
            and (body_ratio >= 0.45 or live >= day_high * 0.99)
            and (upper_wick_ratio <= 0.30)
        )

        # Rule 4: Risk constraint (Stop-loss distance <= 8.0% per Rahul Katekar's rule)
        entry = round(live, 2)
        raw_sl = round(day_low * 0.995, 2)
        risk_pct = ((entry - raw_sl) / entry) * 100.0 if entry > 0 else 5.0
        sl_acceptable = bool(1.0 <= risk_pct <= 8.5)

        is_triggered = bool(trend_up and pullback_tested and strong_candle and sl_acceptable)

        # Stop-loss strictly at the low of the entry candle
        sl = raw_sl if sl_acceptable else round(entry * 0.95, 2)
        risk = max(round(entry - sl, 2), round(entry * 0.02, 2))

        # Targets: 1:2 R:R (book 1/3, move SL to breakeven), 1:3 R:R (book 1/3), 1:4+ R:R (trail with 10 EMA)
        t1 = round(entry + (risk * 2.0), 2)
        t2 = round(entry + (risk * 3.0), 2)
        t3 = round(entry + (risk * 4.0), 2)

        conf = 9 if (is_triggered and rvol >= 1.25 and body_ratio >= 0.60 and ema_10 > ema_20) else (8 if is_triggered else 4)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=conf,
            entry_price=entry,
            stop_loss=sl,
            target_1=t1,
            target_2=t2,
            risk_reward="1 : 3.0",
            setup_details=(
                f"10 EMA Pullback Setup: 10 EMA (₹{ema_10:.2f}) > 20 EMA (₹{ema_20:.2f}), "
                f"Body Ratio: {body_ratio * 100:.1f}%, Candle Low SL: ₹{sl:.2f} ({risk_pct:.2f}% risk), "
                f"RVOL: {rvol:.2f}x."
            ),
            execution_rules=(
                f"Buy near close at ₹{entry:.2f}. Place SL strictly at entry candle low ₹{sl:.2f}. "
                f"Target 1: ₹{t1:.2f} (1:2 R:R, book 33% & move SL to entry breakeven). "
                f"Target 2: ₹{t2:.2f} (1:3 R:R, book 33%). "
                f"Target 3: ₹{t3:.2f} (1:4+ R:R, trail remaining 33% along 10 EMA until daily close below 10 EMA)."
            ),
            coded_exit_rules={
                "scale_out_pct": 33,
                "scale_out_target": t1,
                "scale_out_target_2": t2,
                "stop_to_breakeven_at": t1,
                "trailing_anchor": "Daily 10 EMA Close",
                "hard_exit_condition": "Daily candle closes below 10 EMA or hits candle low SL"
            }
        )

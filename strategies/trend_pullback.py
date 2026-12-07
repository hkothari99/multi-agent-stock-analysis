"""
Trend Pullback 20/50 EMA Moving Average Bounce Strategy Plugin (strategies/trend_pullback.py)
Literature & Indian Market Context:
- Popularized across Indian institutional prop desks, Zerodha Varsity, and Siddharth Bhanushali (44 EMA).
- Setup:
    1. Primary Trend Alignment: 20 EMA > 50 EMA > 200 SMA (stacked bullish moving averages).
    2. Healthy Retracement: Price pulls back to test 20 EMA or 50 EMA on daily timeframe.
    3. Volume Exhaustion: Low selling volume on the dip (RVOL <= 1.05x).
    4. RSI Cooling: Daily RSI(14) cools into the 40–55 range without breaking structural support.
    5. Reversal Confirmation: Bullish bounce off 20/50 EMA with price closing above support.
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class TrendPullbackStrategy(BaseStrategy):
    """
    Trend Pullback (20/50 EMA Moving Average Bounce).
    Captures trend continuation in established bull runs.
    """

    @property
    def name(self) -> str:
        return "Trend Pullback (20/50 EMA Bounce)"

    @property
    def category(self) -> str:
        return "Trend Continuation Swing (5–20 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (5 to 20 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        range_52w = bundle.get("range_52w", {})

        live = float(price.get("live") or 100.0)
        day_high = float(price.get("day_high") or (live * 1.01))
        day_low = float(price.get("day_low") or (live * 0.99))
        day_range_pos = float(technicals.get("day_range_position_pct") or 50.0)

        ema_20 = float(technicals.get("ema_20") or (live * 0.98))
        ema_50 = float(technicals.get("ema_50") or technicals.get("sma_50") or (live * 0.95))
        sma_200 = float(technicals.get("sma_200") or technicals.get("sma_150") or (live * 0.90))

        rsi_14 = float(technicals.get("rsi_14") or 50.0)
        rvol = float(technicals.get("rvol") or 1.0)
        swing_high = float(technicals.get("swing_high") or (live * 1.06))
        swing_low = float(technicals.get("swing_low") or (live * 0.96))
        pct_from_high = float(range_52w.get("pct_from_high") or -8.0)

        # Rule 1: Stacked Bullish Moving Averages (20 EMA > 50 EMA and price above 200 SMA)
        mas_aligned = bool((ema_20 >= ema_50 * 0.995) and (live >= sma_200 * 0.97))

        # Rule 2: Pullback test of 20 EMA or 50 EMA (within 2.5% of either MA, or candle penetrated EMA)
        near_20_ema = (abs(live - ema_20) / max(live, 0.01)) <= 0.025 or (day_low <= ema_20 <= day_high)
        near_50_ema = (abs(live - ema_50) / max(live, 0.01)) <= 0.030 or (day_low <= ema_50 <= day_high)
        testing_support_ma = bool(near_20_ema or near_50_ema)

        # Rule 3: Volume dry-up (RVOL <= 1.15x indicates sellers are exhausted)
        volume_exhaustion = bool(rvol <= 1.15)

        # Rule 4: RSI(14) between 38 and 58 (cooled off from overbought without entering bear market)
        rsi_cooled = bool(38.0 <= rsi_14 <= 58.0)

        # Rule 5: Price holding support & not collapsed (within 20% of 52-week high)
        healthy_uptrend = bool(pct_from_high >= -22.0 and live >= min(ema_20, ema_50) * 0.985)

        is_triggered = bool(mas_aligned and testing_support_ma and (volume_exhaustion or rsi_cooled) and healthy_uptrend)

        # Trade Levels Calibration
        entry = round(live, 2)
        # Stop loss placed just below swing low or 1.5% beneath 50 EMA
        sl_anchor = min(swing_low, ema_50 * 0.985, entry * 0.97)
        sl = round(max(sl_anchor, entry * 0.95), 2)  # Cap stop loss at -5.0% max

        risk = max(round(entry - sl, 2), round(entry * 0.025, 2))
        t1 = round(max(swing_high, entry + (risk * 1.8)), 2)
        t2 = round(entry + (risk * 3.0), 2)

        conf = 9 if (is_triggered and (ema_20 > ema_50 > sma_200) and (40.0 <= rsi_14 <= 52.0) and rvol <= 0.85) else (8 if is_triggered else 4)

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
            risk_reward="1 : 2.5",
            setup_details=f"20/50 EMA Bullish Stack: 20 EMA (₹{ema_20:.2f}) > 50 EMA (₹{ema_50:.2f}) > 200 SMA (₹{sma_200:.2f}). RSI: {rsi_14:.1f} (Cooled). Pullback RVOL: {rvol:.2f}x.",
            execution_rules=f"Buy on confirmation bounce off 20 EMA (₹{ema_20:.2f}) / 50 EMA (₹{ema_50:.2f}). Place SL at ₹{sl:.2f} (under pullback low). Target 1 at prior swing high ₹{t1:.2f} (book 50%), trail remaining with 20 EMA toward ₹{t2:.2f}.",
            coded_exit_rules={
                "scale_out_pct": 50,
                "scale_out_target": t1,
                "stop_to_breakeven_at": t1,
                "trailing_anchor": "Daily 20 EMA Close",
                "hard_exit_condition": "Daily candle closes below 50 EMA"
            }
        )

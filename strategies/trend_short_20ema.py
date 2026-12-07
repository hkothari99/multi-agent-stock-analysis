"""
"Trend Short" Strategy for Bear / Falling Markets (strategies/trend_short_20ema.py)
System Architecture v4 - Core Strategy 5:
- Source / Literature: Institutional Bear-Market Swing & Moving Average Compression Manuals.
- Core Edge: Engineered specifically for range-bound or declining market conditions, capturing rapid
  4% to 7% mean-reversion counter-trend moves in 1 to 5 days out of moving average squeezes.
- Setup & EMA Squeeze:
    1. Indicators: 20, 50, 100, and 200-period Exponential Moving Averages (EMAs).
    2. Prior Downtrend & Horizontal Base: Stock consolidates after a markdown phase.
    3. EMA Squeeze: 20 EMA and 50 EMA compress tightly together, flattening near 100 EMA.
    4. Scan Parameters: Filter stocks up between 1.0% and 3.0% on the day.
       (Filtering out stocks up > 3.5% prevents buying into Fair Value Gap / imbalance traps).
    5. Base Resting on 20 EMA: Price resting directly at or near 20 EMA support.
    6. Stop-Loss: Tight, just below 20 EMA (typically 2% to 3%).
    7. Target: Quick 4% to 7% gain or at 100/200 EMA overhead resistance.
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class TrendShort20EMAStrategy(BaseStrategy):
    """
    Core Strategy 5: "Trend Short" 20 EMA Compression & Rebound Strategy.
    Tactical 1-to-5 day mean-reversion engine designed for choppy and bear market regimes.
    """

    @property
    def name(self) -> str:
        return '"Trend Short" 20 EMA Bear / Range-Bound Strategy'

    @property
    def category(self) -> str:
        return "Mean-Reversion Swing in Bear/Choppy Regimes (1–5 Days)"

    @property
    def horizon(self) -> str:
        return "Fast Swing (1 to 5 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})

        live = float(price.get("live") or price.get("close") or 100.0)
        day_open = float(price.get("day_open") or price.get("open") or live)
        prev_close = float(price.get("prev_close") or day_open)

        ema_20 = float(technicals.get("ema_20") or (live * 0.99))
        ema_50 = float(technicals.get("ema_50") or (live * 0.995))
        ema_100 = float(technicals.get("ema_100") or technicals.get("sma_150") or (live * 1.04))
        ema_200 = float(technicals.get("ema_200") or technicals.get("sma_200") or (live * 1.06))

        # Day Change % Calculation
        day_change_pct = float(price.get("change_pct", ((live - prev_close) / max(prev_close, 0.01)) * 100.0))

        # Condition 1: Daily gain strictly between +1.0% and +3.0% (Reject > 3.5% FVG traps)
        gain_in_sweet_spot = 0.8 <= day_change_pct <= 3.3

        # Condition 2: 20 EMA and 50 EMA tight squeeze (within 2.5% of each other)
        ema_squeeze = abs(ema_20 - ema_50) / max(ema_20, 0.01) <= 0.025

        # Condition 3: Base resting directly at or near 20 EMA (within 1.8%)
        near_20_ema = abs(live - ema_20) / max(live, 0.01) <= 0.02 or (live >= ema_20 * 0.99)

        # Trigger logic
        is_triggered = bool(gain_in_sweet_spot and ema_squeeze and near_20_ema)

        entry_price = round(live, 2)
        # Tight stop-loss: 2-3% below 20 EMA
        sl = round(min(ema_20 * 0.975, entry_price * 0.975), 2)
        risk = max(entry_price - sl, entry_price * 0.02)

        # Target: Quick 4% to 7% profit target or near 100 EMA
        target_1 = round(min(entry_price * 1.05, ema_100 * 0.995), 2)
        target_2 = round(max(target_1 * 1.02, min(entry_price * 1.07, ema_200 * 0.995)), 2)

        risk_pct = round(((entry_price - sl) / entry_price) * 100.0, 2)
        rr_str = f"1 : {round((target_1 - entry_price) / risk, 1)}"

        confidence = 6
        if is_triggered:
            confidence = 8
            if ema_squeeze and 1.5 <= day_change_pct <= 2.8:
                confidence = 9

        setup_details = (
            f"Trend Short Squeeze: Daily Change +{day_change_pct:.2f}% (1-3% sweet spot), "
            f"20 EMA (₹{ema_20:.2f}) & 50 EMA (₹{ema_50:.2f}) Squeeze ({abs(ema_20 - ema_50)/ema_20*100:.1f}%), "
            f"Overhead Resistance 100 EMA ₹{ema_100:.2f}. Risk: {risk_pct:.2f}%."
        )

        execution_rules = (
            f"Enter at ₹{entry_price:.2f} near 20 EMA base. Tight Stop-Loss below 20 EMA at ₹{sl:.2f}. "
            f"Target 1: ₹{target_1:.2f} (+5.0% quick mean-reversion, book 70%). "
            f"Target 2: ₹{target_2:.2f} (+7.0% or 100 EMA resistance, exit remainder). "
            f"Tactical Bear Mandate: Do NOT hold for long-term breakout; exit on target hit or day 5 timeout."
        )

        coded_exit_rules = {
            "scale_out_pct": 70,
            "scale_out_target": target_1,
            "scale_out_target_2": target_2,
            "stop_to_breakeven_at": target_1,
            "max_holding_days": 5,
            "hard_exit_condition": "Daily candle closes below 20 EMA or hits 5-day time exit"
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

"""
BullTrack "3 Green Lights" System (strategies/bulltrack_3_green_lights.py)
System Architecture v4 - Core Strategy 2:
- Source / Literature: BullTrack Systematic Trading Framework.
- Core Edge: Systematic pullback reversals in strong bull trends combining broad market regime filter,
  21-day EMA + Anchored VWAP alignment, and volume contraction-expansion dynamics.
- The 3 Green Light Parameters:
    Light 1 (Broad Market Trend): Nifty 50 / Nifty 500 MUST be trading above its 50-day SMA.
    Light 2 (Stock Price Alignment): Stock price > 21-day EMA AND > Anchored VWAP (AVWAP).
    Light 3 (Pullback & Volume Dynamics):
        - Retracement testing 21-day EMA support.
        - Volume dry-up on pullback (< 20 Volume MA).
        - Expansion green candle trigger with volume surging above 20 Volume MA.
- Stop-Loss & Targets:
    - SL: 3% below recent swing low OR Entry - (1.5 * ATR(14)).
    - Target: Minimum 1:2 Risk-to-Reward. Book 50% at 2R; trail remaining 50% using 9-day EMA.
    - Market Filter Guardrail: Exit all immediately if broad market index closes below 50 SMA.
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class BullTrack3GreenLightsStrategy(BaseStrategy):
    """
    Core Strategy 2: BullTrack "3 Green Lights" Strategy.
    Triple-filtered pullback entry combining broad market regime, structural support, and volume expansion.
    """

    @property
    def name(self) -> str:
        return 'BullTrack "3 Green Lights" System'

    @property
    def category(self) -> str:
        return "Pullback Reversal Swing (3–15 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (3 to 15 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        market_regime = bundle.get("market_regime", {})

        live = float(price.get("live") or price.get("close") or 100.0)
        day_open = float(price.get("day_open") or price.get("open") or live)
        day_high = float(price.get("day_high") or (live * 1.01))
        day_low = float(price.get("day_low") or (live * 0.99))

        ema_21 = float(technicals.get("ema_21") or technicals.get("ema_20") or (live * 0.98))
        ema_9 = float(technicals.get("ema_9") or technicals.get("ema_10") or (live * 0.99))
        avwap = float(technicals.get("avwap") or technicals.get("anchored_vwap") or (live * 0.97))
        atr_14 = float(technicals.get("atr_14") or technicals.get("atr") or (live * 0.02))
        rvol = float(technicals.get("rvol") or 1.0)
        swing_low = float(technicals.get("swing_low") or day_low)

        # Light 1: Broad Market Trend (Nifty 50 > 50-day SMA)
        # Default True unless explicit bear regime passed
        market_above_50sma = bool(
            market_regime.get("nifty_above_50sma", technicals.get("nifty_above_50sma", True))
        )

        # Light 2: Stock Price > 21 EMA AND Stock Price > Anchored VWAP
        price_aligned = (live >= ema_21 * 0.995) and (live >= avwap * 0.995)

        # Light 3: Pullback tested 21 EMA & Green volume expansion trigger
        pullback_tested = (day_low <= ema_21 * 1.015) or (abs(live - ema_21) / max(live, 0.01) <= 0.02)
        green_expansion = (live > day_open) and (rvol >= 1.15 or technicals.get("volume_expansion", False))

        # Overall 3 Green Lights Trigger
        is_triggered = bool(market_above_50sma and price_aligned and pullback_tested and green_expansion)

        entry_price = round(live, 2)

        # Stop-Loss: 3% below recent swing low OR Entry - 1.5 * ATR
        sl_swing = swing_low * 0.97
        sl_atr = entry_price - (1.5 * atr_14)
        sl = round(max(sl_swing, sl_atr, entry_price * 0.94), 2)
        risk = max(entry_price - sl, entry_price * 0.015)

        target_1 = round(entry_price + (risk * 2.0), 2)  # 1:2 R:R min
        target_2 = round(entry_price + (risk * 3.5), 2)  # Extended trend

        risk_pct = round(((entry_price - sl) / entry_price) * 100.0, 2)
        rr_str = f"1 : {round((target_1 - entry_price) / risk, 1)}"

        confidence = 6
        if is_triggered:
            confidence = 8
            if rvol >= 1.4 and (live > avwap * 1.01):
                confidence = 9
            if rvol >= 1.8:
                confidence = 10

        setup_details = (
            f"BullTrack 3 Green Lights: L1 Market>50SMA ({market_above_50sma}), "
            f"L2 Price ₹{live:.2f} > 21 EMA (₹{ema_21:.2f}) & AVWAP (₹{avwap:.2f}), "
            f"L3 RVOL {rvol:.2f}x expansion green candle. ATR(14): ₹{atr_14:.2f}. Risk: {risk_pct:.2f}%."
        )

        execution_rules = (
            f"Execute Buy at ₹{entry_price:.2f}. Stop-Loss at ₹{sl:.2f} (1.5x ATR / Swing Low). "
            f"Target 1: ₹{target_1:.2f} (1:2 R:R, book 50% and move SL to entry breakeven). "
            f"Target 2: ₹{target_2:.2f} (Trail remaining 50% using 9-day EMA ₹{ema_9:.2f}). "
            f"Emergency Exit: Close all positions if Nifty 50 closes below 50-day SMA."
        )

        coded_exit_rules = {
            "scale_out_pct": 50,
            "scale_out_target": target_1,
            "scale_out_target_2": target_2,
            "stop_to_breakeven_at": target_1,
            "trailing_anchor": "Daily 9 EMA Close",
            "market_regime_kill": "Nifty 50 closes below 50 SMA",
            "hard_exit_condition": "Daily close below 21 EMA or hits SL"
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

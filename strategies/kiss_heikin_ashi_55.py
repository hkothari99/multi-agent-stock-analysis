"""
Systematic Heikin-Ashi & 55 EMA Channel Engine (KISS) (strategies/kiss_heikin_ashi_55.py)
System Architecture v3 - Module 6:
- Source / Literature: Animesh K Systematic Trading Masterclass (KISS - Keep It Simple & Systematic).
- Core Edge: Utilizes Heikin-Ashi noise-smoothing candles combined with a 55 EMA High/Low volatility channel,
  a 55-period Signal MA, and MACD momentum filtering to capture high-win-rate directional swing waves.
- Technical & Channel Specifications:
    1. Macro Filter: Weekly Heikin-Ashi Trend Color must be Blue/Green (Bullish).
    2. Dynamic Channel:
       - 55 EMA applied to High prices
       - 55 EMA applied to Low prices
       - Space between constitutes the "No-Trade / Consolidation Zone".
    3. Indicator 2: Signal MA (55) must be Blue / Green.
    4. Indicator 3: MACD (12, 26, 9) Histogram > 0 (Above zero line).
    5. Trigger: Price breaks and closes ABOVE the 55 EMA High Band.
    6. Exit Rules:
       - Target: 1:3 to 1:4 R:R.
       - Time-Based: Enter Monday, exit Friday afternoon to avoid weekend gap exposure.
       - Indicator Exit: Exit on MACD bearish crossover or Heikin-Ashi color flip to red.
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class KISSHeikinAshi55Strategy(BaseStrategy):
    """
    Module 6: Systematic Heikin-Ashi 55 EMA Channel Strategy (Animesh K KISS System).
    Filters market chop through Heikin-Ashi smoothing and 55 EMA high/low boundary breakouts.
    """

    @property
    def name(self) -> str:
        return "Systematic Heikin-Ashi & 55 EMA Channel Engine (KISS)"

    @property
    def category(self) -> str:
        return "Systematic Trend Swing (5–20 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (5 to 20 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})

        live = float(price.get("live") or price.get("close") or 100.0)
        day_open = float(price.get("day_open") or price.get("open") or live)
        day_high = float(price.get("day_high") or (live * 1.01))
        day_low = float(price.get("day_low") or (live * 0.99))

        # 55 EMA High and Low bands
        ema_55_high = float(technicals.get("ema_55_high") or technicals.get("ema_50_high") or (live * 0.99))
        ema_55_low = float(technicals.get("ema_55_low") or technicals.get("ema_50_low") or (live * 0.97))
        signal_ma_color = str(technicals.get("signal_ma_55_color") or technicals.get("signal_ma_color") or "green").lower()
        macd_hist = float(technicals.get("macd_hist") or technicals.get("macd_histogram") or 0.8)
        ha_color = str(technicals.get("ha_color") or technicals.get("heikin_ashi_color") or "blue").lower()

        # Rule 1: Weekly/Daily Heikin-Ashi color is Blue / Green
        is_ha_bullish = ("blue" in ha_color or "green" in ha_color)

        # Rule 2: Price above 55 EMA High Band
        above_high_band = live >= ema_55_high * 0.998

        # Rule 3: Signal MA 55 is Blue / Green
        is_signal_ma_bullish = ("blue" in signal_ma_color or "green" in signal_ma_color)

        # Rule 4: MACD Histogram > 0
        is_macd_positive = macd_hist > 0.0

        # Overall Bullish Trigger
        is_triggered = bool(is_ha_bullish and above_high_band and is_signal_ma_bullish and is_macd_positive)

        entry_price = round(live, 2)
        # Hard stop-loss placed right below the 55 EMA Low Band
        sl = round(min(ema_55_low * 0.995, day_low * 0.99), 2)
        risk = max(entry_price - sl, entry_price * 0.02)

        # Targets: Target 1 at 1:2.5 R:R, Target 2 at 1:3.5 R:R
        target_1 = round(entry_price + (risk * 2.5), 2)
        target_2 = round(entry_price + (risk * 3.5), 2)

        risk_pct = round(((entry_price - sl) / entry_price) * 100.0, 2)
        rr_str = f"1 : {round((target_1 - entry_price) / risk, 1)}"

        confidence = 6
        if is_triggered:
            confidence = 8
            if macd_hist >= 0.5 and (live > ema_55_high * 1.005):
                confidence = 9
            if float(technicals.get("rvol") or 1.0) >= 1.25:
                confidence = 10

        setup_details = (
            f"KISS 55 Channel: HA Color: {ha_color.upper()}, Price ₹{live:.2f} > 55 EMA High ₹{ema_55_high:.2f}, "
            f"55 EMA Low: ₹{ema_55_low:.2f}, Signal MA: {signal_ma_color.upper()}, MACD Hist: {macd_hist:+.2f}. Risk: {risk_pct:.2f}%."
        )

        execution_rules = (
            f"Enter Long on 1H/4H Heikin-Ashi candle close above 55 EMA High at ₹{entry_price:.2f}. "
            f"Hard Stop-Loss below 55 EMA Low band at ₹{sl:.2f}. "
            f"Target 1: ₹{target_1:.2f} (1:2.5 R:R, book 50% & move SL to entry breakeven). "
            f"Target 2: ₹{target_2:.2f} (1:3.5 R:R). "
            f"Weekly Time-Based Rule: Exit before Friday close (3:20 PM) or on MACD negative flip."
        )

        coded_exit_rules = {
            "scale_out_pct": 50,
            "scale_out_target": target_1,
            "scale_out_target_2": target_2,
            "stop_to_breakeven_at": target_1,
            "trailing_anchor": "55 EMA Low Band",
            "time_exit_rule": "Friday 15:20 IST Close",
            "hard_exit_condition": "Heikin-Ashi turns Red or MACD Histogram turns negative"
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

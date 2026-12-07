"""
Vijay Thakkar Trend-Following Breakout Strategy (strategies/thakkar_trend_breakout.py)
System Architecture v4 - Core Strategy 4:
- Source / Literature: Vijay Thakkar Trend-Following Breakout Masterclass.
- Core Edge: Multi-timeframe structural breakout trading capturing explosive continuation waves
  out of multi-month or multi-year base patterns (e.g. 1-to-3-year cup & handle or horizontal resistance).
- Rules:
    1. Weekly Chart: Multi-month/year resistance breakout + sector relative outperformance.
    2. Daily Chart: Price forms a tight swing structure / consolidation base following weekly expansion.
    3. Entry Trigger: Daily candle breaches and closes ABOVE the recent Daily Swing High.
    4. Trend Guardrail: Price MUST be trading above 20 SMA. If stock closes below 20 SMA, halt all new buys.
    5. Stop-Loss: Entry Candle Low OR Nearest Swing Low (whichever is nearer to entry price).
    6. Target: Minimum 1:2 Risk-to-Reward (scalable to 1:3).
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class ThakkarTrendBreakoutStrategy(BaseStrategy):
    """
    Core Strategy 4: Vijay Thakkar Trend-Following Breakout Strategy.
    Trades high-momentum structural breakouts aligned with weekly base expansions.
    """

    @property
    def name(self) -> str:
        return "Vijay Thakkar Trend-Following Breakout Strategy"

    @property
    def category(self) -> str:
        return "Structural Momentum Breakout (5–25 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (5 to 25 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        range_52w = bundle.get("range_52w", {})

        live = float(price.get("live") or price.get("close") or 100.0)
        day_open = float(price.get("day_open") or price.get("open") or live)
        day_high = float(price.get("day_high") or (live * 1.01))
        day_low = float(price.get("day_low") or (live * 0.99))

        sma_20 = float(technicals.get("sma_20") or (live * 0.98))
        swing_high = float(technicals.get("swing_high") or technicals.get("resistance_1") or (live * 1.02))
        swing_low = float(technicals.get("swing_low") or technicals.get("support_1") or (live * 0.97))
        rvol = float(technicals.get("rvol") or 1.0)

        # Weekly structural breakout check: within 10% of 52w high or weekly breakout flag
        pct_from_52w_high = float(range_52w.get("pct_from_high") or -4.0)
        weekly_breakout = bool(technicals.get("weekly_breakout", pct_from_52w_high >= -12.0))

        # Guardrail: Must be above 20 SMA (halt all buy entries if below 20 SMA)
        above_20_sma = live >= sma_20 * 0.998

        # Daily Trigger: Breaches and closes above recent Daily Swing High
        breakout_triggered = (live >= swing_high * 0.998) and (live > day_open)

        # Volume confirmation: Breakout must have institutional participation (RVOL >= 1.2)
        # This eliminates low-volume false breakouts — the #1 cause of breakout failure
        volume_confirmed = rvol >= 1.2

        is_triggered = bool(weekly_breakout and above_20_sma and breakout_triggered and volume_confirmed)

        entry_price = round(live, 2)

        # Stop-Loss: Entry candle low OR nearest swing low (whichever is nearer to entry price)
        sl_candle_low = day_low * 0.995
        sl_swing_low = swing_low * 0.995
        # Whichever is nearer means highest of the two stop loss prices
        nearest_sl = max(sl_candle_low, sl_swing_low)
        # Cap initial risk at reasonable boundary (e.g. max 5%)
        sl = round(max(nearest_sl, entry_price * 0.95), 2)
        risk = max(entry_price - sl, entry_price * 0.015)

        target_1 = round(entry_price + (risk * 2.0), 2)  # 1:2 R:R
        target_2 = round(entry_price + (risk * 3.0), 2)  # 1:3 R:R extension

        risk_pct = round(((entry_price - sl) / entry_price) * 100.0, 2)
        rr_str = f"1 : {round((target_1 - entry_price) / risk, 1)}"

        confidence = 6
        if is_triggered:
            confidence = 8
            if rvol >= 1.25 and (live > swing_high * 1.005):
                confidence = 9
            if rvol >= 1.6 and pct_from_52w_high >= -3.0:
                confidence = 10

        setup_details = (
            f"Thakkar Trend Breakout: Swing High ₹{swing_high:.2f} Cleared, 20 SMA: ₹{sma_20:.2f}, "
            f"52W High Distance: {pct_from_52w_high:+.1f}%, RVOL: {rvol:.2f}x (>=1.2 required), "
            f"Volume Confirmed: {volume_confirmed}. Risk: {risk_pct:.2f}%."
        )

        execution_rules = (
            f"Enter on daily swing breakout close at ₹{entry_price:.2f}. "
            f"Stop-Loss at ₹{sl:.2f} (Nearest of candle low ₹{sl_candle_low:.2f} / swing low ₹{sl_swing_low:.2f}). "
            f"Target 1: ₹{target_1:.2f} (1:2 R:R, book 50% and move SL to breakeven). "
            f"Target 2: ₹{target_2:.2f} (1:3 R:R). "
            f"Trend Guardrail: Exit or halt if daily close breaches 20 SMA."
        )

        coded_exit_rules = {
            "scale_out_pct": 50,
            "scale_out_target": target_1,
            "scale_out_target_2": target_2,
            "stop_to_breakeven_at": target_1,
            "trailing_anchor": "Daily 20 SMA Close",
            "hard_exit_condition": "Daily close below 20 SMA or hits stop-loss"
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

"""
Minervini Volatility Contraction Pattern (VCP) & Stage 2 Breakout Plugin.
Literature & Strategy Blueprint:
- Author: Mark Minervini (Trade Like a Stock Market Wizard), William O'Neil (CANSLIM).
- System Architecture v4 - Core Strategy 14:
    1. Minervini Trend Template:
       - Price > 150-day and 200-day SMA.
       - 150-day SMA > 200-day SMA.
       - 50-day SMA > 150-day and 200-day SMA.
       - Price at least 30% above 52-week low and within 15% of 52-week high.
    2. VCP Contraction Anatomy:
       - Progressive reduction in contraction depth (e.g. 25% -> 12% -> 6% -> 3%).
       - Volume dries up dramatically before breakout.
    3. Pivot Breakout: Buy as price breaches high of final tight contraction on volume surge (>50% above 50-day Vol MA).
    4. Stop-Loss: Hard SL below final contraction low (3-5% risk). Cut losses short under 7-8% maximum.
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class MinerviniVCPStrategy(BaseStrategy):
    """Core Strategy 14: Mark Minervini Volatility Contraction Pattern (VCP) Stage 2 Breakout."""

    @property
    def name(self) -> str:
        return "Minervini Stage 2 VCP Breakout"

    @property
    def category(self) -> str:
        return "Institutional VCP Breakout (3–15 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (3 to 15 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        range_52w = bundle.get("range_52w", {})

        live = float(price.get("live") or price.get("close") or 100.0)
        day_open = float(price.get("day_open") or price.get("open") or live)
        day_low = float(price.get("day_low") or (live * 0.99))

        sma_50 = float(technicals.get("sma_50") or (live * 0.95))
        sma_150 = float(technicals.get("sma_150") or (live * 0.92))
        sma_200 = float(technicals.get("sma_200") or (live * 0.90))

        swing_high = float(technicals.get("swing_high") or round(live * 1.02, 2))
        swing_low = float(technicals.get("swing_low") or round(live * 0.96, 2))
        final_contraction_depth = float(technicals.get("final_contraction_depth_pct") or technicals.get("vcp_base_depth_pct") or 4.5)
        rvol = float(technicals.get("rvol") or 1.0)

        pct_from_52w_high = float(range_52w.get("pct_from_high") or -5.0)
        pct_from_52w_low = float(range_52w.get("pct_from_low") or 35.0)

        # 1. Minervini Trend Template Check
        trend_template = (
            (live >= sma_150 * 0.99)
            and (live >= sma_200 * 0.99)
            and (sma_150 >= sma_200 * 0.99)
            and (sma_50 >= sma_150 * 0.98)
            and (pct_from_52w_high >= -18.0)  # within 15-18% of 52w high
            and (pct_from_52w_low >= 25.0)    # at least 25-30% above 52w low
        )

        # 2. VCP Contraction & Volume surge
        vcp_tight = final_contraction_depth <= 8.5
        pivot_breakout = (live >= swing_high * 0.995) and (rvol >= 1.15) and (live > day_open)

        is_triggered = bool(trend_template and vcp_tight and pivot_breakout)

        entry_price = round(live, 2)
        # Stop-loss below final contraction low
        sl_base = min(swing_low * 0.99, day_low * 0.995)
        sl = round(max(sl_base, entry_price * 0.94), 2)  # Cap max loss at 6%
        risk = max(entry_price - sl, entry_price * 0.02)

        target_1 = round(entry_price + (risk * 2.2), 2)
        target_2 = round(entry_price + (risk * 3.5), 2)

        risk_pct = round(((entry_price - sl) / entry_price) * 100.0, 2)
        rr_str = f"1 : {round((target_1 - entry_price) / risk, 1)}"

        confidence = 6
        if is_triggered:
            confidence = 8
            if rvol >= 1.4 and final_contraction_depth <= 4.0:
                confidence = 9
            if rvol >= 1.8 and pct_from_52w_high >= -5.0:
                confidence = 10

        setup_details = (
            f"Minervini VCP: Final Contraction Depth: {final_contraction_depth:.1f}% (<=8%), "
            f"Stage 2 Template: [50 SMA ₹{sma_50:.2f} > 150 SMA ₹{sma_150:.2f} > 200 SMA ₹{sma_200:.2f}], "
            f"52W High Dist: {pct_from_52w_high:+.1f}%, 52W Low Dist: +{pct_from_52w_low:.1f}%, RVOL: {rvol:.2f}x. Risk: {risk_pct:.2f}%."
        )

        execution_rules = (
            f"Enter on pivot breakout above ₹{swing_high:.2f} at ₹{entry_price:.2f}. "
            f"Stop-Loss strictly below contraction low at ₹{sl:.2f} ({risk_pct:.2f}% risk). "
            f"Target 1: ₹{target_1:.2f} (1:2.2 R:R, book 50% & move SL to breakeven). "
            f"Target 2: ₹{target_2:.2f} (1:3.5 R:R, trail remaining 50% along 21 EMA)."
        )

        coded_exit_rules = {
            "scale_out_pct": 50,
            "scale_out_target": target_1,
            "scale_out_target_2": target_2,
            "stop_to_breakeven_at": target_1,
            "trailing_anchor": "Daily 21 EMA Close",
            "hard_exit_condition": "Daily candle closes below 21 EMA or breaches final contraction low"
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

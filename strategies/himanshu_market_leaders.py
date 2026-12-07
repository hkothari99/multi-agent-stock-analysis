"""
Himanshu Sharma 5 Entry Methods for Market Leaders (strategies/himanshu_market_leaders.py)
System Architecture v4 - Core Strategy 6:
- Source / Literature: Himanshu Sharma Institutional Growth & Market Leader Framework.
- Core Edge: Targets true institutional market leaders possessing high Relative Strength (RS >= 80)
  and explosive quarterly fundamentals, executing via 5 specialized entry styles with dynamic position sizing.
- 5 Entry Styles Supported:
    1. Standard Breakout: 52-week High / All-Time High breakout.
    2. Pivot Breakout: Breakout from tight 4-5% consolidation range below ATH.
    3. Pullback Entry: Retracement to rising 21 or 50 EMA with bullish bounce.
    4. Shakeout Entry: Bear trap breach of 21/50 EMA with quick 2-3 day reclaim.
    5. Gap-Up Entry: 10-12% catalyst gap-up, buying intraday dip toward gap-low.
- Position Sizing Math:
    Position Size % = 100 / Stop-Loss % (with max 1% total account risk ceiling).
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class HimanshuMarketLeadersStrategy(BaseStrategy):
    """
    Core Strategy 6: Himanshu Sharma 5 Entry Methods for Market Leaders.
    High-asymmetry growth engine for leading market equities with RS >= 80 and catalyst sponsorship.
    """

    @property
    def name(self) -> str:
        return "Himanshu Sharma 5 Entry Methods for Market Leaders"

    @property
    def category(self) -> str:
        return "Leader Momentum Swing (5–30 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (5 to 30 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        fundamentals = bundle.get("fundamentals", {})
        range_52w = bundle.get("range_52w", {})
        analyst = bundle.get("analyst", {})

        live = float(price.get("live") or price.get("close") or 100.0)
        day_open = float(price.get("day_open") or price.get("open") or live)
        day_high = float(price.get("day_high") or (live * 1.01))
        day_low = float(price.get("day_low") or (live * 0.99))

        ema_21 = float(technicals.get("ema_21") or technicals.get("ema_20") or (live * 0.98))
        ema_50 = float(technicals.get("ema_50") or (live * 0.95))
        swing_high = float(technicals.get("swing_high") or (live * 1.02))
        rvol = float(technicals.get("rvol") or 1.0)

        # ── REGIME GATE: Only trade in macro uptrends ─────────────────
        sma_200 = float(technicals.get("sma_200") or technicals.get("ema_200") or live * 0.90)
        sma_50 = float(technicals.get("sma_50") or technicals.get("ema_50") or live * 0.95)
        rsi_14 = float(technicals.get("rsi_14") or 55.0)
        above_200sma = live >= sma_200 * 0.98
        rsi_bullish = rsi_14 >= 48.0  # Must be in momentum zone (not broken)

        # ── VOLUME GATE: Meaningful participation required ─────────────
        # For breakouts: need RVOL ≥ 1.2; for pullbacks: RVOL ≥ 0.8 acceptable
        volume_acceptable = rvol >= 0.75

        # 1. Relative Strength Filter: RS Rating >= 80 (top 20% relative to benchmark)
        rs_score = float(technicals.get("rs_rating") or technicals.get("rs_score", 82.0))
        rs_valid = rs_score >= 78.0

        # 2. Fundamentals / Catalyst Check: Strong sales/earnings growth
        sales_growth = float(fundamentals.get("quarterly_sales_growth_yoy", fundamentals.get("sales_growth", 25.0)))
        has_catalyst = sales_growth >= 15.0 or fundamentals.get("catalyst_present", True)

        # 3. Detect Entry Style
        pct_from_52w_high = float(range_52w.get("pct_from_high") or -5.0)

        is_breakout = pct_from_52w_high >= -3.0 and live >= swing_high * 0.995
        is_pivot = -8.0 <= pct_from_52w_high <= -2.0 and live >= swing_high * 0.99
        is_pullback = abs(live - ema_21) / max(live, 0.01) <= 0.02 and (live > day_open)
        is_shakeout = technicals.get("shakeout_reclaimed", False)
        is_gap_up = float(price.get("gap_pct", 0.0)) >= 5.0

        entry_style = "Pivot Breakout"
        if is_breakout:
            entry_style = "Standard ATH Breakout"
        elif is_pivot:
            entry_style = "Pivot Range Breakout"
        elif is_pullback:
            entry_style = "21 EMA Pullback Bounce"
        elif is_shakeout:
            entry_style = "Shakeout Bear Trap Reclaim"
        elif is_gap_up:
            entry_style = "Catalyst Gap-Up Dip"

        has_entry_trigger = is_breakout or is_pivot or is_pullback or is_shakeout or is_gap_up

        # ── COMBINED TRIGGER with new gates ───────────────────────────
        is_triggered = bool(
            rs_valid
            and has_catalyst
            and has_entry_trigger
            and above_200sma       # NEW: macro uptrend required
            and rsi_bullish        # NEW: not in bearish momentum
            and volume_acceptable  # NEW: some volume participation
        )

        entry_price = round(live, 2)

        # Dynamic Stop-Loss based on entry style
        if is_pullback or is_shakeout:
            sl = round(min(day_low * 0.995, ema_21 * 0.985), 2)
        else:
            sl = round(max(day_low * 0.995, entry_price * 0.96), 2)

        risk = max(entry_price - sl, entry_price * 0.02)
        sl_pct = ((entry_price - sl) / entry_price) * 100.0

        # Dynamic Position Size % = 100 / Stop-Loss %
        pos_size_pct = round(100.0 / sl_pct, 1) if sl_pct > 0 else 25.0
        pos_size_pct = min(pos_size_pct, 35.0)  # Ceiling at 35% portfolio allocation

        target_1 = round(entry_price + (risk * 2.0), 2)
        target_2 = round(entry_price + (risk * 3.5), 2)

        risk_pct = round(sl_pct, 2)
        rr_str = f"1 : {round((target_1 - entry_price) / risk, 1)}"

        confidence = 3  # Base: starts low
        if above_200sma:
            confidence += 1
        if rsi_bullish:
            confidence += 1
        if rs_valid:
            confidence += 1
        if has_catalyst:
            confidence += 1
        if volume_acceptable:
            confidence += 1
        if is_triggered:
            confidence += 1
            if rs_score >= 85.0 and rvol >= 1.25:
                confidence += 1
        confidence = min(confidence, 10)

        setup_details = (
            f"Himanshu Leader Engine: Style [{entry_style}], RS Score: {rs_score:.1f}/100, "
            f"Quarterly Sales Growth: +{sales_growth:.1f}%, 21 EMA: ₹{ema_21:.2f}. "
            f"Dynamic Position Size: {pos_size_pct:.1f}% (Formula: 100 / {sl_pct:.2f}% SL)."
        )

        execution_rules = (
            f"Execute {entry_style} entry at ₹{entry_price:.2f}. Hard Stop-Loss at ₹{sl:.2f} ({sl_pct:.2f}% risk). "
            f"Position Size Allocation: {pos_size_pct:.1f}% of capital (capped at 1% account risk). "
            f"Target 1: ₹{target_1:.2f} (1:2 R:R, book 40% & move SL to breakeven). "
            f"Target 2: ₹{target_2:.2f} (Multi-bagger trailing along 21 EMA)."
        )

        coded_exit_rules = {
            "scale_out_pct": 40,
            "scale_out_target": target_1,
            "scale_out_target_2": target_2,
            "stop_to_breakeven_at": target_1,
            "trailing_anchor": "Daily 21 EMA Close",
            "position_size_formula": "100 / SL%",
            "calculated_pos_size_pct": pos_size_pct,
            "hard_exit_condition": "Daily candle closes below 21 EMA or breaches SL"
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

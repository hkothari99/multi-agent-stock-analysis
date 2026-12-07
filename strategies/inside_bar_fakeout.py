"""
Priyank Sharma 2-Week Inside Bar / Fakeout Strategy (strategies/inside_bar_fakeout.py)
System Architecture v4 - Core Strategy 8:
- Source / Literature: Priyank Sharma Multi-Timeframe Structural Price Action.
- Core Edge: Targets explosive multi-day expansions following multi-week compression,
  specifically capitalizing on institutional fakeout wicks beyond weekly high/low boundaries.
- Rules:
    1. Weekly Pattern: 2-candle inside bar where week 2 closes inside week 1's high-low range.
    2. Fakeout Filter: Second week's candle wick breached week 1's high/low but closed back inside.
    3. Hourly / Intraday Trigger: Price breaks opposite structure on 1-Hour / daily chart.
    4. Target 1: 1.5R (book 50–60%, move SL to breakeven).
    5. Target 2: Opposite weekly liquidity pool (PWH/PWL) or 161.8% Fibonacci expansion.
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class InsideBarFakeoutStrategy(BaseStrategy):
    """
    Core Strategy 8: Priyank Sharma 2-Week Inside Bar / Fakeout Strategy.
    Exploits institutional liquidity grabs and multi-week volatility compressions.
    """

    @property
    def name(self) -> str:
        return "Priyank Sharma 2-Week Inside Bar / Fakeout Strategy"

    @property
    def category(self) -> str:
        return "Weekly Compression & Fakeout Swing (3–15 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (3 to 15 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        range_52w = bundle.get("range_52w", {})

        live = float(price.get("live") or price.get("close") or 100.0)
        day_open = float(price.get("day_open") or price.get("open") or live)
        day_high = float(price.get("day_high") or (live * 1.01))
        day_low = float(price.get("day_low") or (live * 0.99))

        # ── REGIME GATE: Only trade in bull markets ───────────────────
        sma_50 = float(technicals.get("sma_50") or technicals.get("ema_50") or live * 0.95)
        sma_200 = float(technicals.get("sma_200") or technicals.get("ema_200") or live * 0.90)
        rsi_14 = float(technicals.get("rsi_14") or 50.0)
        pct_from_52w_low = float(range_52w.get("pct_from_low") or 25.0)

        # Regime: stock must be above 50 SMA and 200 SMA (healthy uptrend)
        in_uptrend = live >= sma_50 * 0.98 and live >= sma_200 * 0.98
        # RSI: not in bearish momentum (avoid falling knives)
        rsi_acceptable = rsi_14 >= 40.0
        # Minimum strength: at least 15% above 52W low (not a laggard)
        sufficient_strength = pct_from_52w_low >= 15.0

        pwh = float(price.get("pwh") or technicals.get("pwh") or (live * 1.04))
        pwl = float(price.get("pwl") or technicals.get("pwl") or (live * 0.96))
        structure_level = float(technicals.get("structure_resistance") or (live * 0.995))

        # 1. Weekly Inside Bar condition (range within prior week)
        # Default False: only fire when inside_bar_weekly is explicitly confirmed
        inside_bar_weekly = bool(technicals.get("inside_bar_weekly", False))

        # 2. Fakeout wick detection (e.g. bear trap fakeout below PWL that closed back inside)
        fakeout_detected = bool(
            technicals.get("weekly_fakeout", False)
            or (day_low < pwl and live >= pwl * 0.998)
            or (technicals.get("fakeout_direction") == "bullish")
        )

        # 3. Trigger: Price breaks above structure level
        structure_cleared = live >= structure_level * 0.998 and (live > day_open)

        # RVOL expansion filter: Breakout candle must have above-average volume (≥ 1.30x)
        rvol = float(technicals.get("rvol") or 1.0)
        volume_confirming = rvol >= 1.30

        # ── COMBINED TRIGGER: All original conditions + Regime Gate ───
        is_triggered = bool(
            inside_bar_weekly
            and fakeout_detected
            and structure_cleared
            and volume_confirming
            and in_uptrend        # NEW: regime gate
            and rsi_acceptable    # NEW: not in bearish momentum
            and sufficient_strength  # NEW: minimum relative strength
        )

        entry_price = round(live, 2)
        # Stop-loss below 1-Hour structure low or trap low
        sl = round(min(day_low * 0.995, pwl * 0.99), 2)
        risk = max(entry_price - sl, entry_price * 0.015)

        target_1 = round(entry_price + (risk * 1.5), 2)  # 1.5R partial
        target_2 = round(max(pwh, entry_price + (risk * 3.0)), 2)  # Opposite weekly boundary

        risk_pct = round(((entry_price - sl) / entry_price) * 100.0, 2)
        rr_str = f"1 : {round((target_1 - entry_price) / risk, 1)}"

        confidence = 4  # Base score (all 3 regime gate conditions contribute)
        if in_uptrend:
            confidence += 1
        if rsi_acceptable:
            confidence += 1
        if is_triggered:
            confidence += 1
            if fakeout_detected and live > day_open:
                confidence += 1
            if rvol >= 1.5:
                confidence += 1
            if sufficient_strength:
                confidence += 1
        confidence = min(confidence, 10)

        setup_details = (
            f"2-Week Inside Bar Fakeout: Weekly PWH ₹{pwh:.2f}, PWL ₹{pwl:.2f}, "
            f"Structure Level ₹{structure_level:.2f} Cleared. Fakeout Confirmed: {fakeout_detected}. "
            f"RVOL: {rvol:.2f}x ({'Volume OK' if volume_confirming else 'Vol Too Low'}). Risk: {risk_pct:.2f}%."
        )

        execution_rules = (
            f"Enter on 1-Hour structure breakout at ₹{entry_price:.2f}. "
            f"Stop-Loss below structure low at ₹{sl:.2f}. "
            f"Target 1: ₹{target_1:.2f} (1.5R, book 50-60% & move SL to breakeven). "
            f"Target 2: ₹{target_2:.2f} (Opposite weekly liquidity pool at PWH ₹{pwh:.2f})."
        )

        coded_exit_rules = {
            "scale_out_pct": 55,
            "scale_out_target": target_1,
            "scale_out_target_2": target_2,
            "stop_to_breakeven_at": target_1,
            "trailing_anchor": "1-Hour Structure Low",
            "hard_exit_condition": "Breach of fakeout candle low or hits SL"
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

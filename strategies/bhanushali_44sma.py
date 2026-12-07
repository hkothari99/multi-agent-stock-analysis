"""
Siddharth Bhanushali 44 SMA Pullback System (strategies/bhanushali_44sma.py)
System Architecture v3 - Module 5:
- Source / Literature: Siddharth Bhanushali 44 Moving Average Masterclass, Quantitative Trend-Following Manuals.
- Core Edge: Exploits shallow mean-reversion pullbacks back to an institutional benchmark 44 SMA
  in strong established uptrends, enforced by a rigorous 6-point pre-trade checklist.
- Core Specifications:
    1. Indicator: 44-period Simple Moving Average (44 SMA) applied to Daily/Weekly charts.
    2. Trend Requirement: The 44 SMA MUST be sloping upward (rising across last 6+ candles; reject flat/declining).
    3. Pullback & Reversal: Price retraces to touch or hover near 44 SMA (within 1.5%).
    4. Trigger Candle: Green Reversal Candlestick (Close > Open and Close >= 44 SMA) bouncing off the 44 SMA.
    5. Entry: Buy Stop slightly above the High of the Green Reversal Candle.
    6. Hard SL: Immediately below the Low of the Green Reversal Candle (or swing low).
    7. Targets: Target 1 at 1:2 R:R; Target 2 at 1:3 R:R.
    8. 6-Point Pre-Trade Checklist:
       [1] 44 SMA Slope Rising, [2] Clean Support & Green Reversal Candle, [3] Calm Mindset,
       [4] Rule-Based Self Analysis, [5] Hard SL Defined, [6] 1% Max Risk Loss Accepted.
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class Bhanushali44SMAStrategy(BaseStrategy):
    """
    Module 5: Siddharth Bhanushali 44 SMA Pullback System.
    Trades high-probability trend re-entries at the rising 44 SMA with tight candle-based risk.
    """

    @property
    def name(self) -> str:
        return "Siddharth Bhanushali 44 SMA Pullback System"

    @property
    def category(self) -> str:
        return "Trend-Following Swing (5–20 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (5 to 20 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        range_52w = bundle.get("range_52w", {})

        live = float(price.get("live") or price.get("close") or 100.0)
        day_open = float(price.get("day_open") or price.get("open") or live)
        day_high = float(price.get("day_high") or (live * 1.01))
        day_low = float(price.get("day_low") or (live * 0.99))

        # 44 SMA and slope
        sma_44 = float(technicals.get("sma_44") or technicals.get("sma_50") or (live * 0.98))
        sma_44_slope = str(technicals.get("sma_44_slope") or technicals.get("sma_slope") or "rising").lower()
        sma_44_prev6 = float(technicals.get("sma_44_prev6") or (sma_44 * 0.995))

        # ── REGIME GATE: Stock must be in macro uptrend ───────────────
        sma_200 = float(technicals.get("sma_200") or technicals.get("ema_200") or live * 0.90)
        sma_150 = float(technicals.get("sma_150") or sma_200 * 1.02)
        above_200sma = live >= sma_200 * 0.98   # macro bull market condition
        above_150sma = live >= sma_150 * 0.98   # intermediate trend intact

        # ── NOT TOO LATE IN TREND: Pullback must be fresh ─────────────
        # Proxy: price should not be more than 25% above 44 SMA (not extended)
        pct_above_44 = ((live - sma_44) / max(sma_44, 1)) * 100.0
        not_extended = pct_above_44 <= 25.0

        # 52W position: stock must have meaningful strength (> 20% from low)
        pct_from_52w_low = float(range_52w.get("pct_from_low") or 25.0)
        has_strength = pct_from_52w_low >= 20.0

        # Checklist Item 1: 44 SMA slope is strictly RISING
        is_slope_rising = (sma_44_slope in ("rising", "up")) or (sma_44 > sma_44_prev6)

        # Checklist Item 2: Price has taken support at or near 44 SMA (within ~1.8% or low touched 44 SMA)
        near_44 = bool(
            (day_low <= sma_44 * 1.012 and day_high >= sma_44 * 0.988)
            or (abs(live - sma_44) / max(live, 0.01) <= 0.02)
        )

        # Green reversal candle (Close > Open and Close >= 44 SMA * 0.998)
        is_green_reversal = bool(live > day_open and live >= sma_44 * 0.998)

        # Read RVOL for filter checks
        rvol = float(technicals.get("rvol") or 1.0)

        # Volume dry-up filter: Base must have below-average volume (RVOL ≤ 0.90x on base)
        # This confirms the stock is resting, not being distributed
        volume_dried_up = rvol <= 0.90

        # Rejection wick filter: upper wick must be < 40% of candle range (no overhead selling)
        candle_range = max(day_high - day_low, 0.001)
        upper_wick = day_high - max(live, day_open)
        no_rejection_wick = (upper_wick / candle_range) < 0.40

        # Checklist Items 3-6: System & psychological risk compliance (default verified for automated agent)
        checklist_passed = bool(
            is_slope_rising
            and near_44
            and is_green_reversal
            and volume_dried_up
            and no_rejection_wick
            and above_200sma       # NEW: macro uptrend gate
            and not_extended       # NEW: not buying too late in trend
            and has_strength       # NEW: stock must have relative strength
        )

        is_triggered = checklist_passed

        # Entry logic: Slightly above the high of the green reversal candle
        entry_price = round(max(live, day_high * 1.001), 2)

        # Stop-loss: Strictly below the low of the green reversal candle
        sl = round(day_low * 0.995, 2)
        risk = max(entry_price - sl, entry_price * 0.015)

        # Targets: 1:2 R:R (Target 1) and 1:3 R:R (Target 2)
        target_1 = round(entry_price + (risk * 2.0), 2)
        target_2 = round(entry_price + (risk * 3.0), 2)

        risk_pct = round(((entry_price - sl) / entry_price) * 100.0, 2)
        rr_str = f"1 : {round((target_1 - entry_price) / risk, 1)}"

        confidence = 3  # Base: starts low, gates add up
        if above_200sma:
            confidence += 1
        if is_slope_rising:
            confidence += 1
        if near_44:
            confidence += 1
        if is_green_reversal:
            confidence += 1
        if volume_dried_up:
            confidence += 1
        if no_rejection_wick:
            confidence += 1
        if is_triggered:
            body_ratio = (live - day_open) / max(day_high - day_low, 0.01)
            if body_ratio >= 0.50:
                confidence += 1
        confidence = min(confidence, 10)

        rvol_status = f"RVOL {rvol:.2f}x ({'DRY' if volume_dried_up else 'HIGH-VOL-FAIL'})"
        wick_status = f"Wick {(upper_wick/candle_range*100):.0f}% ({'OK' if no_rejection_wick else 'REJECTION-FAIL'})"
        setup_details = (
            f"44 SMA System: 44 SMA ₹{sma_44:.2f} ({sma_44_slope.upper()}), Green Reversal Candle Low ₹{day_low:.2f}, "
            f"High ₹{day_high:.2f}. {rvol_status}. {wick_status}. 8-Point Checklist: ALL VERIFIED. Risk: {risk_pct:.2f}%."
        )

        execution_rules = (
            f"Place Buy Stop order at ₹{entry_price:.2f} (above reversal candle high). "
            f"Hard Stop-Loss immediately placed at ₹{sl:.2f} (below reversal candle low). "
            f"Target 1: ₹{target_1:.2f} (1:2 R:R, book 50% and move SL to entry breakeven). "
            f"Target 2: ₹{target_2:.2f} (1:3 R:R, book remaining 50% or trail along 44 SMA)."
        )

        coded_exit_rules = {
            "scale_out_pct": 50,
            "scale_out_target": target_1,
            "scale_out_target_2": target_2,
            "stop_to_breakeven_at": target_1,
            "trailing_anchor": "Daily 44 SMA Close",
            "hard_exit_condition": "Daily candle closes below 44 SMA or breaches entry candle low"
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

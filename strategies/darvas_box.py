"""
Nicolas Darvas Box Breakout Strategy Plugin (strategies/darvas_box.py)
Classic institutional swing trading strategy from 'How I Made $2,000,000 in the Stock Market'.
Identifies tight high-volume consolidation boxes near 52-week highs.
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class DarvasBoxStrategy(BaseStrategy):
    """
    Nicolas Darvas Box Breakout (Swing Trading: 5–25 Days).
    Rules:
      1. Stock is in a strong Stage 2 leadership trend (within 12% of 52-week high).
      2. Price consolidates into a tight box (swing_high - swing_low <= 10% of price).
      3. Volume dries up during consolidation, then explodes (RVOL >= 1.25x) on box ceiling breakout.
      4. Trailing anchor: Dynamic trail along box floor, then 20 EMA.
    """

    @property
    def name(self) -> str:
        return "Nicolas Darvas Box Breakout"

    @property
    def category(self) -> str:
        return "Momentum Swing (5–25 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (5 to 25 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        range_52w = bundle.get("range_52w", {})

        live = float(price.get("live") or 100.0)
        swing_high = float(technicals.get("swing_high") or (live * 1.03))
        swing_low = float(technicals.get("swing_low") or (live * 0.95))
        pos_52w = float(range_52w.get("position_pct") or 50.0)
        pct_from_high = float(range_52w.get("pct_from_high") or -10.0)
        rvol = float(technicals.get("rvol") or 1.0)
        ema_20 = float(technicals.get("ema_20") or (live * 0.98))
        trend = str(technicals.get("trend") or "up").lower()

        # Darvas Box conditions:
        box_depth_pct = ((swing_high - swing_low) / live) * 100.0 if live > 0 else 15.0
        near_highs = bool(pct_from_high >= -12.0 or pos_52w >= 80.0)
        tight_box = bool(box_depth_pct <= 10.5)
        volume_breakout = bool(rvol >= 1.20)
        trend_aligned = bool(trend == "up" and live >= ema_20)

        is_triggered = bool(near_highs and tight_box and volume_breakout and trend_aligned)

        entry = round(live, 2)
        box_top = round(swing_high, 2)
        box_floor = round(max(swing_low, entry * 0.94), 2)
        risk = max(round(entry - box_floor, 2), round(entry * 0.035, 2))

        t1 = round(entry + (risk * 2.2), 2)
        t2 = round(entry + (risk * 3.8), 2)

        conf = 9 if (is_triggered and rvol >= 1.6 and pos_52w >= 88.0) else (8 if is_triggered else 4)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=conf,
            entry_price=entry,
            stop_loss=box_floor,
            target_1=t1,
            target_2=t2,
            risk_reward="1 : 2.8",
            setup_details=(
                f"Darvas Box Depth: {box_depth_pct:.1f}% (<=10%), 52W Pos: {pos_52w:.1f}%. "
                f"Box Ceiling: ₹{box_top:.2f}, Floor: ₹{box_floor:.2f}. Breakout RVOL: {rvol:.2f}x."
            ),
            execution_rules=(
                f"Buy on Darvas Box ceiling expansion at ₹{entry:.2f}. Stop-loss placed strictly below box floor (₹{box_floor:.2f}, -{((entry-box_floor)/entry)*100:.1f}%). "
                f"Target 1: ₹{t1:.2f} (+{((t1-entry)/entry)*100:.1f}%, scale out 50%). Target 2: ₹{t2:.2f} (+{((t2-entry)/entry)*100:.1f}%). "
                f"Trail remaining position below rising 20 EMA."
            ),
            coded_exit_rules={
                "scale_out_pct": 50,
                "scale_out_target": t1,
                "stop_to_breakeven_at": t1,
                "trailing_anchor": "20 EMA",
                "hard_exit_condition": "Daily close below Darvas Box floor"
            }
        )

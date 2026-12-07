"""
Stan Weinstein Stage 2 Breakout Plugin.
Literature: Stan Weinstein (Secrets For Profiting in Bull and Bear Markets).
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class WeinsteinStage2Strategy(BaseStrategy):
    """30-week (150-day) rising moving average breakout out of Stage 1 base."""

    @property
    def name(self) -> str:
        return "Stan Weinstein Stage 2 Breakout"

    @property
    def category(self) -> str:
        return "Stage 2 Positional Swing (10–30 Days)"

    @property
    def horizon(self) -> str:
        return "10 to 30 Trading Days"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        range_52w = bundle.get("range_52w", {})

        live = float(price.get("live") or 100.0)
        sma_150 = float(technicals.get("sma_150") or (live * 0.95))
        sma_150_rising = bool(technicals.get("sma_150_rising", True))
        pos_52w = float(range_52w.get("position_pct") or 50.0)
        rvol = float(technicals.get("rvol") or 1.0)
        swing_low = float(technicals.get("swing_low") or (live * 0.95))
        hi_52w = float(range_52w.get("high") or (live * 1.15))

        is_triggered = bool((live > sma_150) and sma_150_rising and (pos_52w >= 65.0) and (rvol >= 1.15))

        entry = round(live, 2)
        sl = round(max(swing_low, sma_150 * 0.96), 2)
        risk = max(round(entry - sl, 2), round(entry * 0.03, 2))
        t1 = round(entry + (risk * 2.2), 2)
        t2 = round(max(hi_52w, entry + (risk * 3.5)), 2)
        conf = 9 if (is_triggered and rvol >= 1.5) else (7 if is_triggered else 4)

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
            risk_reward="1 : 2.8",
            setup_details=f"30-Week MA: ₹{sma_150:.2f} (Rising: {sma_150_rising}). 52W Range Position: {pos_52w:.1f}%. RVOL: {rvol:.2f}x.",
            execution_rules=f"Enter Stage 2 expansion above Stage 1 base. Stop-loss placed below 30-week MA at ₹{sl:.2f}. Hold while price respects rising 30-week MA.",
            coded_exit_rules={
                "scale_out_pct": 50,
                "scale_out_target": t1,
                "stop_to_breakeven_at": t1,
                "trailing_anchor": "30-Week MA (150 SMA)",
                "hard_exit_condition": "Weekly close below 30-week moving average"
            }
        )

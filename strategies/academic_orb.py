"""
Academic 5-Minute ORB for 'Stocks in Play' Plugin.
Literature: Zarattini, Barbon, Aziz (2024); QuantConnect Institutional Research.
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class AcademicORBStrategy(BaseStrategy):
    """Academic Opening Range Momentum Swing for Stocks in Play with strict risk sizing & multi-day delivery."""

    @property
    def name(self) -> str:
        return "Academic Opening Range Momentum Swing (Zarattini / Crabel)"

    @property
    def category(self) -> str:
        return "Swing (3–10 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (3 to 10 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})

        live = float(price.get("live") or 100.0)
        day_chg = float(price.get("day_change_pct") or 0.0)
        day_range_pos = float(technicals.get("day_range_position_pct") or 50.0)
        rvol = float(technicals.get("rvol_5m") or technicals.get("rvol") or 1.0)

        # In-play swing filter: RVOL >= 1.5, day range >= 60%, positive day change
        is_triggered = bool((rvol >= 1.5) and (day_range_pos >= 60.0) and (day_chg > 0.2))

        entry = round(live, 2)
        sl = round(entry * 0.962, 2)  # -3.8% structural swing stop loss
        risk = max(round(entry - sl, 2), round(entry * 0.038, 2))
        t1 = round(entry + (risk * 2.2), 2)  # +8.36% target 1 (1:2.2 RR)
        t2 = round(entry + (risk * 3.8), 2)  # +14.4% target 2

        conf = 9 if (is_triggered and rvol >= 2.0) else (7 if is_triggered else 4)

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
            risk_reward="1 : 2.2",
            setup_details=f"Opening Range Breakout RVOL: {rvol:.2f}x (>=1.5x in play), Day Range Pos: {day_range_pos:.0f}%, Day Chg: {day_chg:+.2f}%.",
            execution_rules=(
                f"Enter Daily Opening Range Breakout at ₹{entry:.2f}. "
                f"Stop-loss: ₹{sl:.2f} (-3.8%). Normal Delivery (CNC) holding period: 3 to 10 trading days. "
                f"Do NOT square off at 15:15. Trail stop along rising 8 EMA until Target 1 (₹{t1:.2f}) is reached."
            ),
            coded_exit_rules={
                "scale_out_pct": 50,
                "scale_out_target": t1,
                "stop_to_breakeven_at": t1,
                "trailing_anchor": "Daily 8 EMA",
                "hard_exit_condition": "Daily Close below 8 EMA"
            }
        )

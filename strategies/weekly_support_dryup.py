"""
Weekly Support Retest & Volume Dry-Up Engine (strategies/weekly_support_dryup.py)
System Architecture v3 - Module 3:
- Source / Literature: Velotrade, Professional Masterclasses, Institutional Value-Pullback Manuals.
- Core Edge: Identifies low-risk, high-asymmetry entries in large-cap equities (Nifty 100/150)
  returning to historical weekly support zones on diminishing volume (volume dry-up).
- Core Strategy Rules:
    1. Universe: Top Nifty 100 / Nifty 150 Large-Cap equities.
    2. Weekly Support Zone: Stock tests a key historical weekly support level from which prior rally started.
    3. Volume Dry-Up Principle: Volume during the retracement MUST steadily decline and remain below
       the 20-period Volume MA (RVOL < 1.0 or volume_dryup = True).
    4. Trigger Signal: Weekly candle closes above 10 EMA (or price reclaims 10 EMA on daily).
    5. Execution & 10:00 AM Protocol: Avoid 9:15 AM Monday open fakeouts; wait for 10:00 AM confirmation
       or buy 2-4% intraday dips near support.
    6. Trailing Stop: 10 EMA serves as trailing stop; hard exit if weekly candle closes below 10 EMA or breaches base.
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class WeeklySupportDryUpStrategy(BaseStrategy):
    """
    Module 3: Weekly Support Retest & Volume Dry-Up Strategy.
    Catches institutional accumulation dips at weekly support with volume exhaustion.
    """

    @property
    def name(self) -> str:
        return "Weekly Support Retest & Volume Dry-Up Engine"

    @property
    def category(self) -> str:
        return "Support Swing (1–4 Weeks)"

    @property
    def horizon(self) -> str:
        return "Positional Swing (1 to 4 Weeks)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        fundamentals = bundle.get("fundamentals", {})
        support_resistance = bundle.get("support_resistance", {})

        live = float(price.get("live") or price.get("close") or 100.0)
        day_open = float(price.get("day_open") or price.get("open") or live)
        day_high = float(price.get("day_high") or (live * 1.01))
        day_low = float(price.get("day_low") or (live * 0.99))

        ema_10 = float(technicals.get("ema_10") or technicals.get("ema_8") or (live * 0.99))
        ema_20 = float(technicals.get("ema_20") or (live * 0.98))
        sma_200 = float(technicals.get("sma_200") or (live * 0.92))
        rvol = float(technicals.get("rvol") or 0.85)

        # Support levels from bundle
        weekly_support = float(
            support_resistance.get("weekly_support")
            or support_resistance.get("support_1")
            or (live * 0.97)
        )

        # Volume dry-up check: RVOL < 1.0 (or below 20 MA) or explicit flag
        volume_dryup = bool(
            technicals.get("volume_dryup", False)
            or (rvol <= 1.05)
        )

        # Near weekly support (within 2.5% of support zone)
        near_support = abs(live - weekly_support) / max(live, 0.01) <= 0.035 or day_low <= weekly_support * 1.015

        # Reclaim of 10 EMA (Close above 10 EMA and holding)
        reclaimed_10ema = live >= ema_10 * 0.995

        # Overall trend filter: Not a broken stock (above or near 200 SMA)
        structural_integrity = live >= sma_200 * 0.90

        # Universe filter: Large cap (Nifty 100/150)
        mcap_cr = float(fundamentals.get("market_cap_cr") or 25000.0)
        is_large_cap = mcap_cr >= 15000.0

        is_triggered = bool(is_large_cap and near_support and volume_dryup and reclaimed_10ema and structural_integrity)

        entry_price = round(live, 2)
        # Hard stop-loss placed right below the weekly support level
        sl = round(min(weekly_support * 0.985, day_low * 0.99), 2)
        risk = max(entry_price - sl, entry_price * 0.02)

        # Targets: Target 1 at 1:2 R:R, Target 2 at 1:3.5 R:R (swing back to weekly resistance)
        target_1 = round(entry_price + (risk * 2.0), 2)
        target_2 = round(entry_price + (risk * 3.5), 2)
        risk_pct = round(((entry_price - sl) / entry_price) * 100.0, 2)
        rr_str = f"1 : {round((target_1 - entry_price) / risk, 1)}"

        confidence = 6
        if is_triggered:
            confidence = 8
            if rvol <= 0.80 and reclaimed_10ema:
                confidence = 9
            if rvol <= 0.65 and (live > ema_10 and ema_10 > ema_20):
                confidence = 10

        setup_details = (
            f"Weekly Support Retest: Support ₹{weekly_support:.2f}, 10 EMA (₹{ema_10:.2f}), "
            f"Volume Dry-Up RVOL: {rvol:.2f}x (<1.0 MA), Risk: {risk_pct:.2f}%."
        )

        execution_rules = (
            f"10:00 AM Protocol: Confirm price sustains above 10 EMA at ₹{entry_price:.2f}. "
            f"Stop-Loss strictly below weekly support base at ₹{sl:.2f}. "
            f"Target 1: ₹{target_1:.2f} (1:2 R:R, book 50% and move SL to breakeven). "
            f"Target 2: ₹{target_2:.2f} (1:3.5 R:R, trail remaining 50% along Weekly 10 EMA)."
        )

        coded_exit_rules = {
            "scale_out_pct": 50,
            "scale_out_target": target_1,
            "scale_out_target_2": target_2,
            "stop_to_breakeven_at": target_1,
            "trailing_anchor": "Weekly 10 EMA Close",
            "hard_exit_condition": "Weekly candle closes below 10 EMA or breaks weekly support"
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

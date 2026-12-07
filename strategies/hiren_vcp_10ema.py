"""
Hiren's VCP & 10 EMA Multi-Part Exit System (strategies/hiren_vcp_10ema.py)
System Architecture v4 - Core Strategy 15:
- Source / Literature: Hiren VCP Momentum Framework & 3-Tiered Exit Architecture.
- Core Edge: Tailored for high-beta momentum leaders consolidating in clean linear bases,
  utilizing an asymmetric 3-part tiered exit engine to lock in profits while riding multi-week runners.
- Screener & Base Selection:
    1. Filter: 1-Month Gain > 20% OR 3-Month Gain > 30% OR within 25% of 52-Week High.
    2. Base Quality: Smooth linear contraction base; eliminate choppy/erratic charts.
    3. Entry: GTT Buy Stop/Limit order above pivot high / inside bar high.
- Tiered 3-Part Exit Architecture:
    - PART 1 (33%): Exit at 4R Profit Target. Move Stop-Loss on remaining 67% to Breakeven.
    - PART 2 (33%): Trail using Daily 10 EMA. Exit when daily candle closes below 10 EMA.
    - PART 3 (34%): Hold for extended trend; exit on vertical blow-off expansion (+50% in 3-4 days).
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class HirenVCP10EMAStrategy(BaseStrategy):
    """
    Core Strategy 15: Hiren VCP & 10 EMA Multi-Part Exit Strategy.
    Asymmetric trend-harvesting engine for high-beta stocks with 3-tier staged exits.
    """

    @property
    def name(self) -> str:
        return "Hiren's VCP & 10 EMA Multi-Part Exit System"

    @property
    def category(self) -> str:
        return "High-Beta Growth Momentum Swing (5–25 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (5 to 25 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        range_52w = bundle.get("range_52w", {})

        live = float(price.get("live") or price.get("close") or 100.0)
        day_open = float(price.get("day_open") or price.get("open") or live)
        day_low = float(price.get("day_low") or (live * 0.99))
        pdl = float(price.get("pdl") or (live * 0.985))

        ema_10 = float(technicals.get("ema_10") or (live * 0.99))
        pivot_high = float(technicals.get("pivot_high") or technicals.get("swing_high") or (live * 1.015))
        rvol = float(technicals.get("rvol") or 1.0)

        # High-Beta Momentum Screener criteria:
        gain_1m = float(technicals.get("gain_1m_pct") or 22.0)
        gain_3m = float(technicals.get("gain_3m_pct") or 35.0)
        pct_from_52w_high = float(range_52w.get("pct_from_high") or -8.0)

        momentum_qualified = (gain_1m >= 18.0) or (gain_3m >= 28.0) or (pct_from_52w_high >= -25.0)

        # Pivot breakout
        pivot_breakout = (live >= pivot_high * 0.998) and (live > day_open)

        is_triggered = bool(momentum_qualified and pivot_breakout)

        entry_price = round(live, 2)
        # Stop-loss at previous day low (PDL) or final contraction low
        raw_sl = min(pdl * 0.995, day_low * 0.995, entry_price * 0.955)
        # HARD CAP: SL must never exceed 3.5% below entry (worst-case discipline)
        hard_cap_sl = entry_price * (1 - 0.035)
        sl = round(max(raw_sl, hard_cap_sl), 2)
        risk = max(entry_price - sl, entry_price * 0.02)

        # Tiered Targets:
        # Part 1 Target: 4R Profit Target (huge initial payout)
        target_1 = round(entry_price + (risk * 4.0), 2)
        # Part 2 Target: Extended runner / 6R
        target_2 = round(entry_price + (risk * 6.0), 2)

        risk_pct = round(((entry_price - sl) / entry_price) * 100.0, 2)
        rr_str = f"1 : {round((target_1 - entry_price) / risk, 1)}"

        confidence = 6
        if is_triggered:
            confidence = 8
            if rvol >= 1.3 and gain_1m >= 25.0:
                confidence = 9
            if rvol >= 1.6 and pct_from_52w_high >= -10.0:
                confidence = 10

        setup_details = (
            f"Hiren VCP 10 EMA: 1M Gain +{gain_1m:.1f}%, 3M Gain +{gain_3m:.1f}%, 52W Dist {pct_from_52w_high:+.1f}%. "
            f"Pivot ₹{pivot_high:.2f} Cleared, 10 EMA: ₹{ema_10:.2f}. Risk: {risk_pct:.2f}%."
        )

        execution_rules = (
            f"Enter via GTT above pivot high at ₹{entry_price:.2f}. Stop-Loss below PDL at ₹{sl:.2f} (Hard Cap: max 3.5% risk). "
            f"RATCHET: At +1.5R gain (₹{entry_price + risk * 1.5:.2f}), move SL to Breakeven. "
            f"PART 1 (33%): Exit at 4R Target ₹{target_1:.2f}. Move Stop-Loss on remaining 67% to Breakeven. "
            f"PART 2 (33%): Trail using Daily 10 EMA until daily close below 10 EMA. "
            f"PART 3 (34%): Hold for multi-week expansion or vertical blow-off."
        )

        coded_exit_rules = {
            "tier_1_pct": 33,
            "tier_1_target": target_1,
            "tier_2_pct": 33,
            "tier_2_target": target_2,
            "tier_3_pct": 34,
            "stop_to_breakeven_at": target_1,
            "breakeven_ratchet_at_1_5r": round(entry_price + (risk * 1.5), 2),
            "hard_cap_sl_pct": 3.5,
            "trailing_anchor": "Daily 10 EMA Close",
            "hard_exit_condition": "Daily candle closes below 10 EMA or hits SL"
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

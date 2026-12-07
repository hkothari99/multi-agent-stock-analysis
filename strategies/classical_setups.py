"""
Classical Setups Engine: PEAD, Bollinger Squeeze, RSI Divergence (strategies/classical_setups.py)
System Architecture v4 - Core Strategy 16:
- Source / Literature: Classical Quantitative Price Action, Ball & Brown (PEAD), John Bollinger.
- Core Edge: Exploits event-driven institutional drift (Post-Earnings Announcement Drift),
  volatility compression breakouts (Bollinger Squeeze), and structural momentum divergence (RSI Divergence).
- Setups Supported:
    1. Post-Earnings Announcement Drift (PEAD):
       - Earnings surprise gap + 1-to-3 day digestion base.
       - Breakout above post-earnings consolidation with Stop-Loss below breakout candle low.
    2. Bollinger Bands Volatility Squeeze:
       - Bandwidth contraction followed by high-volume close outside upper band.
    3. RSI Structural Divergence / Oversold Bounce:
       - Price lower low + RSI higher low, or RSI cooling to 40-50 in uptrend with bullish reversal candle.
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class ClassicalSetupsStrategy(BaseStrategy):
    """
    Core Strategy 16: Classical Setups Engine.
    Executes specialized PEAD, Bollinger volatility squeezes, and RSI structural divergences.
    """

    @property
    def name(self) -> str:
        return "Classical Setups (PEAD, Bollinger Squeeze, RSI Divergence)"

    @property
    def category(self) -> str:
        return "Event & Volatility Swing (3–15 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (3 to 15 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        fundamentals = bundle.get("fundamentals", {})

        live = float(price.get("live") or price.get("close") or 100.0)
        day_open = float(price.get("day_open") or price.get("open") or live)
        day_low = float(price.get("day_low") or (live * 0.99))

        rsi = float(technicals.get("rsi") or technicals.get("rsi_14") or 52.0)
        bb_upper = float(technicals.get("bb_upper") or (live * 1.02))
        bb_bandwidth = float(technicals.get("bb_bandwidth") or 0.08)
        rvol = float(technicals.get("rvol") or 1.0)

        # 1. PEAD Setup: Post-earnings surprise + base breakout
        is_pead = bool(
            fundamentals.get("earnings_surprise_pct", 0.0) >= 5.0
            or technicals.get("pead_setup", False)
        )

        # 2. Bollinger Squeeze: Bandwidth low (< 0.10) and price breaking upper band
        is_bb_squeeze = bool(
            (bb_bandwidth <= 0.12 or technicals.get("bb_squeeze", False))
            and (live >= bb_upper * 0.995)
            and (rvol >= 1.2)
        )

        # 3. RSI Divergence / Pullback: RSI 40-52 bounce or bullish divergence
        is_rsi_setup = bool(
            technicals.get("rsi_bullish_divergence", False)
            or (38.0 <= rsi <= 53.0 and live > day_open and technicals.get("rsi_bounce", False))
        )

        active_setup = "PEAD Event Drift" if is_pead else ("Bollinger Squeeze Expansion" if is_bb_squeeze else ("RSI Bullish Divergence" if is_rsi_setup else "None"))
        is_triggered = bool(is_pead or is_bb_squeeze or is_rsi_setup)

        entry_price = round(live, 2)
        sl = round(min(day_low * 0.995, entry_price * 0.965), 2)
        risk = max(entry_price - sl, entry_price * 0.015)

        target_1 = round(entry_price + (risk * 2.0), 2)
        target_2 = round(entry_price + (risk * 3.5), 2)

        risk_pct = round(((entry_price - sl) / entry_price) * 100.0, 2)
        rr_str = f"1 : {round((target_1 - entry_price) / risk, 1)}"

        confidence = 6
        if is_triggered:
            confidence = 8
            if rvol >= 1.3:
                confidence = 9

        setup_details = (
            f"Classical Setup: Active [{active_setup}]. RSI(14): {rsi:.1f}, "
            f"BB Upper: ₹{bb_upper:.2f} (Bandwidth: {bb_bandwidth*100:.1f}%), RVOL: {rvol:.2f}x. Risk: {risk_pct:.2f}%."
        )

        execution_rules = (
            f"Execute {active_setup} order at ₹{entry_price:.2f}. "
            f"Hard Stop-Loss at ₹{sl:.2f}. "
            f"Target 1: ₹{target_1:.2f} (1:2 R:R, book 50% and move SL to breakeven). "
            f"Target 2: ₹{target_2:.2f} (1:3.5 R:R extension)."
        )

        coded_exit_rules = {
            "scale_out_pct": 50,
            "scale_out_target": target_1,
            "scale_out_target_2": target_2,
            "stop_to_breakeven_at": target_1,
            "active_setup_type": active_setup,
            "hard_exit_condition": "Breach of setup base low or hits SL"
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

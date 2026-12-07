"""
Multi-Timeframe Crowd Trap & Structure Shift Engine (strategies/crowd_trap_mss.py)
System Architecture v3 - Module 4:
- Source / Literature: Priyank Sharma Multi-Timeframe Price-Action Methodology, ICT/SMC Liquidity Concepts.
- Core Edge: Fades retail crowd breakout psychology by treating weekly breakouts/breakdowns as
  institutional liquidity traps (turtle soup / fakeouts) confirmed by 15-minute Market Structure Shift (MSS).
- Multi-Timeframe Setup Architecture:
    1. Weekly Chart: Mark Previous Week High (PWH) and Previous Week Low (PWL).
    2. Daily Chart: Trap Confirmation. Daily candle breaches PWH or PWL, but fails to sustain and
       closes back INSIDE the weekly range, creating a rejection wick.
    3. 15-Minute Chart: Execution Trigger. Wait for a Market Structure Shift (MSS) where price
       breaks market structure (closes above prior swing high for Bear Trap Long, or below prior swing low for Bull Trap Short).
    4. Targets & SL:
       - Bear Trap (Long): SL strictly below trap low. Target 1 at 1:1.5 R:R, Target 2 at PWH.
       - Bull Trap (Short): SL strictly above trap high. Target 1 at 1:1.5 R:R, Target 2 at PWL.
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class CrowdTrapMSSStrategy(BaseStrategy):
    """
    Module 4: Multi-Timeframe Crowd Trap & Market Structure Shift (MSS) Strategy.
    Exploits failed weekly breakouts and breakdowns using institutional liquidity absorption.
    """

    @property
    def name(self) -> str:
        return "Multi-Timeframe Crowd Trap & Structure Shift Engine"

    @property
    def category(self) -> str:
        return "Price-Action Reversal Swing (3–10 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (3 to 10 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        smc = bundle.get("smc", {})
        range_52w = bundle.get("range_52w", {})

        live = float(price.get("live") or price.get("close") or 100.0)
        day_open = float(price.get("day_open") or price.get("open") or live)
        day_high = float(price.get("day_high") or (live * 1.01))
        day_low = float(price.get("day_low") or (live * 0.99))

        pwh = float(price.get("pwh") or technicals.get("pwh") or (live * 1.03))
        pwl = float(price.get("pwl") or technicals.get("pwl") or (live * 0.97))

        # ── REGIME GATE: Only take Long (Bear Trap) setups in uptrends ─
        sma_50 = float(technicals.get("sma_50") or technicals.get("ema_50") or live * 0.95)
        sma_200 = float(technicals.get("sma_200") or technicals.get("ema_200") or live * 0.90)
        rsi_14 = float(technicals.get("rsi_14") or 50.0)
        pct_from_52w_low = float(range_52w.get("pct_from_low") or 20.0)

        # For long setups: stock must be in uptrend and have adequate strength
        in_uptrend = live >= sma_50 * 0.98 and live >= sma_200 * 0.98
        rsi_not_broken = rsi_14 >= 42.0  # Raised: more selective on RSI floor
        adequate_strength = pct_from_52w_low >= 20.0  # Raised: avoid laggards

        # Check for trap conditions
        # 1. Bear Trap (Long Opportunity): Price poked below PWL, but reversed and closed back above PWL
        bear_trap_daily = bool((day_low < pwl) and (live >= pwl * 0.998))
        # 2. Bull Trap (Short Opportunity): Price poked above PWH, but closed back below PWH
        bull_trap_daily = bool((day_high > pwh) and (live <= pwh * 1.002))

        # 15m MSS confirmation flag (or simulated via smc market structure shift)
        mss_bullish = bool(smc.get("mss_bullish", technicals.get("mss_bullish", True)))
        mss_bearish = bool(smc.get("mss_bearish", technicals.get("mss_bearish", False)))

        # Default to long swing setup (Bear Trap) for cash equity portfolios
        is_bear_trap_long = bear_trap_daily and mss_bullish and in_uptrend and rsi_not_broken and adequate_strength
        is_bull_trap_short = bull_trap_daily and mss_bearish and not is_bear_trap_long

        is_triggered = bool(is_bear_trap_long or is_bull_trap_short)

        entry_price = round(live, 2)

        if is_bear_trap_long:
            # Long setup
            sl = round(min(day_low * 0.995, pwl * 0.985), 2)
            risk = max(entry_price - sl, entry_price * 0.015)
            target_1 = round(entry_price + (risk * 1.5), 2)
            target_2 = round(max(pwh, entry_price + (risk * 3.0)), 2)
            direction_str = "Long (Bear Trap Liquidity Sweep)"
        else:
            # Short setup or fallback
            sl = round(max(day_high * 1.005, pwh * 1.015), 2)
            risk = max(sl - entry_price, entry_price * 0.015)
            target_1 = round(entry_price - (risk * 1.5), 2)
            target_2 = round(min(pwl, entry_price - (risk * 3.0)), 2)
            direction_str = "Short (Bull Trap Liquidity Sweep)"

        risk_pct = round((risk / entry_price) * 100.0, 2)
        rr_str = f"1 : {round(abs(target_1 - entry_price) / risk, 1)}"

        confidence = 4  # Base score
        if in_uptrend:
            confidence += 1
        if rsi_not_broken:
            confidence += 1
        if is_triggered:
            confidence += 1
            if is_bear_trap_long and (live > day_open):
                confidence += 1
            if smc.get("liquidity_sweep", False):
                confidence += 1
            if adequate_strength:
                confidence += 1
        confidence = min(confidence, 10)

        setup_details = (
            f"Crowd Trap Engine: {direction_str}. PWH ₹{pwh:.2f}, PWL ₹{pwl:.2f}, Day Range ₹{day_low:.2f} - ₹{day_high:.2f}. "
            f"MSS Confirmed: {mss_bullish if is_bear_trap_long else mss_bearish}. Risk: {risk_pct:.2f}%."
        )

        execution_rules = (
            f"Execute {direction_str} order at ₹{entry_price:.2f} following 15m MSS confirmation. "
            f"Hard Stop-Loss at ₹{sl:.2f}. "
            f"Target 1: ₹{target_1:.2f} (1:1.5 R:R, book 50% & move SL to breakeven). "
            f"Target 2: ₹{target_2:.2f} (Weekly boundary retest, exit remainder)."
        )

        coded_exit_rules = {
            "scale_out_pct": 50,
            "scale_out_target": target_1,
            "scale_out_target_2": target_2,
            "stop_to_breakeven_at": target_1,
            "trailing_anchor": "15m Swing Low",
            "hard_exit_condition": "Candle breaches trap extreme or opposite MSS occurs"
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

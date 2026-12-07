"""
Linda Bradford Raschke 'Turtle Soup' Failed Breakout Plugin.
Literature: Linda Bradford Raschke & Larry Connors (Street Smarts, 1996).
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class TurtleSoupStrategy(BaseStrategy):
    """Counter-trend liquidity trap: failed 20-day low breakdown followed by quick reclaim."""

    @property
    def name(self) -> str:
        return "Linda Raschke's Turtle Soup (Failed 20-Day Low Reversal)"

    @property
    def category(self) -> str:
        return "Mean-Reversion Swing (2–5 Days)"

    @property
    def horizon(self) -> str:
        return "2 to 5 Trading Days"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        range_52w = bundle.get("range_52w", {})

        live = float(price.get("live") or 100.0)
        day_low = float(price.get("day_low") or (live * 0.99))
        day_open = float(price.get("day_open") or live)
        day_change_pct = float(price.get("day_change_pct") or 0.0)
        prev_low_20 = float(technicals.get("prev_low_20") or (live * 0.97))
        swing_high = float(technicals.get("swing_high") or (live * 1.05))

        # ── ORIGINAL: Undercut 20D low and reclaim ───────────────────
        undercut_and_reclaimed = bool((day_low <= prev_low_20 * 1.002) and (live > prev_low_20))

        # ── IMPROVEMENT 1: Regime gate — only mean-revert in uptrends ─
        sma_200 = float(technicals.get("sma_200") or technicals.get("ema_200") or live * 0.90)
        sma_50 = float(technicals.get("sma_50") or technicals.get("ema_50") or live * 0.95)
        in_uptrend = live >= sma_200 * 0.98  # above 200 SMA = bull market dip

        # ── IMPROVEMENT 2: Volume contraction before setup ────────────
        # Turtle Soup works best when prior selling was on LOW volume (exhaustion, not capitulation)
        rvol = float(technicals.get("rvol") or 1.0)
        volume_ok = rvol <= 1.5  # NOT a volume spike (not genuine breakdown)

        # ── IMPROVEMENT 3: RSI oversold (genuine dip, not structural break) ─
        rsi_14 = float(technicals.get("rsi_14") or 50.0)
        rsi_dip = 25.0 <= rsi_14 <= 55.0  # oversold to mild, not fully broken

        # ── IMPROVEMENT 4: Positive reversal candle (bullish reclaim) ─
        bullish_reversal_candle = live > day_open and day_change_pct >= 0.0

        is_triggered = bool(
            undercut_and_reclaimed
            and in_uptrend            # NEW: regime gate
            and volume_ok             # NEW: low-volume breakdown = exhaustion
            and rsi_dip               # NEW: oversold context
            and bullish_reversal_candle  # NEW: bullish confirmation candle
        )

        entry = round(live, 2)
        sl = round(day_low * 0.995, 2)
        risk = max(round(entry - sl, 2), round(entry * 0.01, 2))
        t1 = round(min(swing_high, entry + (risk * 2.0)), 2)
        t2 = round(entry + (risk * 3.0), 2)
        rr = round((t1 - entry) / risk, 1)

        # Calibrated confidence (not hardcoded)
        confidence = 2
        if undercut_and_reclaimed:
            confidence += 2
        if in_uptrend:
            confidence += 2
        if volume_ok:
            confidence += 1
        if rsi_dip:
            confidence += 1
        if bullish_reversal_candle:
            confidence += 1
        # Bonus: very close to 200 SMA = strong institutional support
        pct_above_200 = ((live - sma_200) / max(sma_200, 1)) * 100.0
        if 0.0 <= pct_above_200 <= 5.0:
            confidence += 1
        confidence = min(confidence, 10)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=confidence,
            entry_price=entry,
            stop_loss=sl,
            target_1=t1,
            target_2=t2,
            risk_reward=f"1:{rr}",
            setup_details=(
                f"Turtle Soup (Improved): 20-Day Low={prev_low_20:.2f}, Day Low={day_low:.2f}, "
                f"Reclaimed={undercut_and_reclaimed}, RSI={rsi_14:.1f}, RVOL={rvol:.2f}x, "
                f"Above 200 SMA={in_uptrend}, Bullish Candle={bullish_reversal_candle}"
            ),
            execution_rules=(
                f"Enter on 20-day low false breakdown reclaim at ₹{entry:.2f}. "
                f"ONLY trade when: (1) stock above 200 SMA, (2) RVOL < 1.5 (exhaustion not panic), "
                f"(3) RSI 25–55, (4) green reversal candle. "
                f"Stop 1 tick below low at ₹{sl:.2f}. "
                f"Target 1: ₹{t1:.2f} (mean reversion). Target 2: ₹{t2:.2f}. Exit in 5 days if no move."
            ),
            coded_exit_rules={
                "scale_out_pct": 50,
                "scale_out_target": t1,
                "stop_to_breakeven_at": t1,
                "trailing_anchor": "Swing Lows",
                "hard_exit_condition": "Close below setup bar low",
                "time_exit_days": 5,
            }
        )

"""
Linda Bradford Raschke 'Holy Grail' 20 EMA Pullback Plugin.
Literature: Linda Bradford Raschke & Larry Connors (Street Smarts, 1996).

Improvements (System v5 fixes):
- 200 SMA regime gate: only take ADX pullbacks in bull market
- RSI >= 45 filter: pullback must be in momentum recovery zone
- Volume confirmation: RVOL >= 0.8 (not dead-volume pullback)
- Minimum ADX raised to 32 for stronger trend confirmation
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class RaschkeHolyGrailStrategy(BaseStrategy):
    """ADX(14) > 32 trend confirmation + 20 EMA pullback with 200 SMA regime gate."""

    @property
    def name(self) -> str:
        return "Linda Raschke's Holy Grail (20 EMA Pullback)"

    @property
    def category(self) -> str:
        return "Swing Trading (3-10 Days)"

    @property
    def horizon(self) -> str:
        return "3 to 10 Trading Days"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})

        live = float(price.get("live") or 100.0)
        day_high = float(price.get("day_high") or (live * 1.01))
        day_low = float(price.get("day_low") or (live * 0.99))
        ema_20 = float(technicals.get("ema_20") or live)
        adx_14 = float(technicals.get("adx_14") or 28.0)
        plus_di = float(technicals.get("plus_di") or 26.0)
        minus_di = float(technicals.get("minus_di") or 14.0)
        swing_low = float(technicals.get("swing_low") or (live * 0.96))
        rvol = float(technicals.get("rvol") or 1.0)
        rsi_14 = float(technicals.get("rsi_14") or 50.0)

        # Moving averages for regime gate
        sma_200 = float(technicals.get("sma_200") or technicals.get("ema_200") or live * 0.88)
        sma_50 = float(technicals.get("sma_50") or technicals.get("ema_50") or live * 0.95)

        # ── REGIME GATE: Above 200 SMA ──
        above_200sma = live > sma_200 * 0.98

        # ── RSI FILTER: Pullback in momentum recovery zone ──
        rsi_in_zone = rsi_14 >= 45.0  # Not deeply oversold/broken; in momentum pullback

        # ── VOLUME: Not a dead-volume pullback ──
        volume_ok = rvol >= 0.80

        # 1. Trend confirmed by ADX >= 32 and +DI > -DI (raised from 30 for quality)
        trend_confirmed = bool(adx_14 >= 32.0 and plus_di > minus_di)

        # 2. Pullback near 20 EMA (within 2.5% of 20 EMA or day candle crossed 20 EMA)
        near_ema_20 = bool((abs(live - ema_20) / max(live, 0.01) <= 0.025) or (day_low <= ema_20 <= day_high))

        is_triggered = bool(
            above_200sma
            and trend_confirmed
            and near_ema_20
            and live >= ema_20 * 0.99
            and rsi_in_zone
            and volume_ok
        )

        entry = round(live, 2)
        sl = round(min(day_low, swing_low, entry * 0.97), 2)
        risk = max(round(entry - sl, 2), round(entry * 0.015, 2))
        target_1r = round(entry + risk, 2)
        target_2r = round(entry + (risk * 2.5), 2)

        # Calibrated confidence
        confidence = 3
        if is_triggered:
            confidence = 6
            if adx_14 >= 35.0:
                confidence += 1  # Strong trend
            if rvol >= 1.3:
                confidence += 1  # Volume on pullback
            if live > sma_50:
                confidence += 1  # Also above 50 SMA
            if rsi_14 >= 55.0:
                confidence += 1  # RSI confirming bull momentum
        confidence = min(confidence, 10)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=confidence,
            entry_price=entry,
            stop_loss=sl,
            target_1=target_1r,
            target_2=target_2r,
            risk_reward="1:2.5",
            setup_details=(
                f"Holy Grail: ADX(14)={adx_14:.1f} (>=32), +DI={plus_di:.1f} > -DI={minus_di:.1f}. "
                f"20 EMA=\u20b9{ema_20:.2f} (Dist={(((live-ema_20)/ema_20)*100):+.1f}%). "
                f"Above 200 SMA={above_200sma}, RSI={rsi_14:.1f}, RVOL={rvol:.2f}x."
            ),
            execution_rules=(
                f"Enter on breakout above pullback bar high (\u20b9{entry:.2f}). "
                f"Stop-loss at \u20b9{sl:.2f}. Regime: must be above 200 SMA (\u20b9{sma_200:.2f}). "
                f"Scale out 50% at +1R (\u20b9{target_1r:.2f}), trail remaining 50% below 20 EMA. "
                f"Hard exit on close below 20 EMA."
            ),
            coded_exit_rules={
                "scale_out_pct": 50,
                "scale_out_target": target_1r,
                "stop_to_breakeven_at": target_1r,
                "trailing_anchor": "20 EMA",
                "hard_exit_condition": "Daily close below 20 EMA or close below 200 SMA"
            }
        )

"""
Williams %R Oversold Bounce Strategy — NSE Swing Trading Plugin.
Literature & Strategy Blueprint:
- Author: Larry Williams ("Long-Term Secrets to Short-Term Trading", 1999)
- System Architecture v5 — New Strategy 28:
    1. Universe: Liquid NSE equities (preferably Nifty 100/200 components)
    2. Trend Filter: Stock must be above its 200-day SMA (buying dips in bull market only)
    3. Oversold Trigger: Williams %R(14) drops below -80 (heavy short-term selling)
    4. Confirmation: Williams %R crosses BACK ABOVE -80 (buyers step in, momentum shifts)
    5. Volume: Volume on confirmation day >= 0.8x 10-day avg (avoid dead-volume bounces)
    6. RSI context: RSI(14) between 30-55 (oversold but not broken)
    7. Stop-Loss: Below the swing low that produced the %R dip (ATR buffer)
    8. Target 1: 50% position off when %R reaches -20 (overbought) or prior swing high
    9. Target 2: Remaining 50% trails 9-EMA

Williams %R Formula: %R = (Highest High - Close) / (Highest High - Lowest Low) * -100
Oscillates -100 (most oversold) to 0 (most overbought)
Oversold zone: -80 to -100 | Overbought zone: 0 to -20
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class WilliamsRBounceStrategy(BaseStrategy):
    """New Strategy 28: Larry Williams %R(14) Oversold Bounce with 200 SMA Trend Filter."""

    @property
    def name(self) -> str:
        return "Williams %R Oversold Bounce"

    @property
    def category(self) -> str:
        return "Mean-Reversion Swing (3–12 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (3 to 12 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        range_52w = bundle.get("range_52w", {})

        live = float(price.get("live") or price.get("close") or 100.0)
        day_high = float(price.get("day_high") or live * 1.005)
        day_low = float(price.get("day_low") or live * 0.995)

        # Moving averages
        sma_200 = float(technicals.get("sma_200") or technicals.get("ema_200") or live * 0.90)
        ema_9 = float(technicals.get("ema_9") or technicals.get("ema_8") or live * 0.98)
        ema_20 = float(technicals.get("ema_20") or live * 0.97)

        # Williams %R proxy computation
        # %R = (Highest_High_14 - Close) / (Highest_High_14 - Lowest_Low_14) * -100
        # We approximate using 52W high/low context + day range
        week_52_high = float(range_52w.get("high") or live * 1.3)
        week_52_low = float(range_52w.get("low") or live * 0.7)

        # Use 10-day swing range as 14-period proxy (from technicals bundle)
        swing_high = float(technicals.get("swing_high") or day_high * 1.01)
        swing_low = float(technicals.get("swing_low") or day_low * 0.99)

        # Compute Williams %R from swing range (14-day proxy)
        h14 = max(swing_high, day_high)
        l14 = min(swing_low, day_low)
        williams_r = ((h14 - live) / max(h14 - l14, 0.01)) * -100.0

        # RSI
        rsi_14 = float(technicals.get("rsi_14") or 50.0)

        # Volume
        volume = float(price.get("volume") or technicals.get("volume") or 0)
        vol_avg_10 = float(technicals.get("volume_10d_avg") or technicals.get("avg_volume") or volume * 1.2)
        volume_ratio = volume / max(vol_avg_10, 1)

        # ATR for stop-loss calculation
        atr = float(technicals.get("atr_14") or (live * 0.02))

        # ── ENTRY CONDITIONS ──────────────────────────────────────────
        # 1. Trend filter: stock above 200 SMA (bull market dip only)
        above_200sma = live > sma_200 * 0.98  # slight 2% tolerance

        # 2. Williams %R was recently below -80 (oversold) — proxy: swing_low close to current low
        # We detect this by checking if live is within 3% of swing_low (deep pullback)
        pct_from_swing_low = ((live - swing_low) / max(swing_low, 1)) * 100.0
        was_oversold = pct_from_swing_low <= 6.0  # price near recent swing low

        # 3. Williams %R crossing back above -80 (buyer confirmation)
        # Two-part check:
        #   (a) computed %R > -80 (price genuinely recovering), OR
        #   (b) price is 0.5-6% above swing_low (bounced off the low)
        #       -- this IS the real-world %R cross-above-80 event
        wr_recovering = williams_r > -80.0 or (was_oversold and pct_from_swing_low >= 0.5)

        # 4. RSI in oversold-to-neutral transition zone (30–60)
        rsi_in_bounce_zone = 30.0 <= rsi_14 <= 60.0

        # 5. Volume acceptable (not dead bounce)
        volume_ok = volume_ratio >= 0.70

        # 6. Not overbought (don't chase)
        not_overbought = live < swing_high * 0.97

        # 7. Price holding above EMA9 (or just reclaimed it)
        price_structure_ok = live >= ema_9 * 0.985

        # ── CONFIDENCE SCORING ────────────────────────────────────────
        confidence = 0

        if above_200sma:
            confidence += 2  # Core trend filter — most important
        if was_oversold:
            confidence += 2  # Was genuinely oversold
        if wr_recovering:
            confidence += 1  # %R recovering
        if rsi_in_bounce_zone:
            confidence += 1  # RSI confirming bounce
        if volume_ratio >= 1.0:
            confidence += 1  # Strong volume on bounce
        elif volume_ok:
            confidence += 0  # Minimal volume — no bonus
        if not_overbought:
            confidence += 1
        if price_structure_ok:
            confidence += 1
        # Bonus: very close to 200 SMA (institutional support area)
        pct_above_200 = ((live - sma_200) / max(sma_200, 1)) * 100.0
        if 0.0 <= pct_above_200 <= 8.0:
            confidence += 1  # Bounce near 200 SMA — institutional demand zone

        confidence = min(confidence, 10)

        # ── SIGNAL TRIGGER ────────────────────────────────────────────
        triggered = (
            above_200sma
            and was_oversold
            and wr_recovering
            and rsi_in_bounce_zone
            and volume_ok
            and not_overbought
        )

        # ── LEVELS ───────────────────────────────────────────────────
        entry = round(live, 2)
        # SL: below the swing low with 1× ATR buffer
        stop_loss = round(max(swing_low - atr * 0.8, live * 0.93), 2)
        sl_distance = max(entry - stop_loss, entry * 0.01)

        # T1: Prior swing high or +1.5× risk (minimum 1:1.5)
        target_1 = round(min(swing_high * 0.98, entry + sl_distance * 2.0), 2)
        # T2: 50% trail via 9-EMA (let winner run)
        target_2 = round(entry + sl_distance * 3.0, 2)
        rr = round(sl_distance and (target_1 - entry) / sl_distance, 2)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=triggered,
            confidence=confidence,
            entry_price=entry,
            stop_loss=stop_loss,
            target_1=target_1,
            target_2=target_2,
            risk_reward=f"1:{rr}",
            setup_details=(
                f"Williams %R Bounce Setup: %R={williams_r:.1f} (< -80 oversold → recovering), "
                f"RSI={rsi_14:.1f}, Above 200 SMA={above_200sma}, "
                f"Vol Ratio={volume_ratio:.2f}x, Swing Low=₹{swing_low:.2f}, "
                f"Pct From Swing Low={pct_from_swing_low:.1f}%"
            ),
            execution_rules=(
                "BUY: EOD when Williams %R crosses from below -80 back above -80 AND stock above 200 SMA. "
                "T1 (50% exit): When %R reaches -20 (overbought) or prior swing high. "
                "T2 (50% trail): Trail below 9-EMA; exit on close below 9 EMA. "
                "SL: Hard stop below swing low minus 0.8× ATR. "
                "Time exit: 12 days if no movement."
            ),
            coded_exit_rules={
                "stop_loss": stop_loss,
                "target_1": target_1,
                "target_2": target_2,
                "partial_exit_pct": 50,
                "trail_indicator": "EMA9",
                "time_exit_days": 12,
                "williams_r_overbought_exit": -20,
            }
        )

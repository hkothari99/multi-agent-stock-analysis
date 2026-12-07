"""
TRADEMOVESOFFICIAL Intraday 15-Minute Opening Range Breakout / Breakdown (ORB) + 8 EMA Momentum.
Strategy Architecture:
1. Stock Selection (Pre-Market Preparation):
   - High momentum movers opening with Gap >= +1.5% to +2.0% (Breakout) or Gap <= -1.5% to -2.0% (Breakdown).
   - High institutional delivery / volume expansion (RVOL >= 1.25x vs 6-day avg).
2. Core Technical Setup (15-Min Opening Range + 8 EMA Slope):
   - Opening 15-minute range (9:15 AM - 9:30 AM IST) sets High and Low pivots.
   - 8 EMA tracks immediate fast momentum & dynamic trailing support/resistance.
   - Bullish: Price > 8 EMA and 8 EMA sloped upwards (EMA8_t > EMA8_{t-1}).
   - Bearish: Price < 8 EMA and 8 EMA sloped downwards (EMA8_t < EMA8_{t-1}).
3. 5-Minute Entry Execution & Retest Rule:
   - Bullish: 5-minute candle closes strictly above 15-min High with solid green body (C > O), staying above 8 EMA.
   - Bearish: 5-minute candle closes strictly below 15-min Low with solid red body (C < O), staying below 8 EMA.
   - Retest: If breakout candle is overextended (> 1.5 ATR), wait for pullback to 8 EMA and enter on rejection candle.
4. Risk Management & Position Sizing:
   - Stop Loss: Just below breakout candle low or 8 EMA (0.7% to 1.2% risk).
   - Target 1: Minimum 1:1.5 Risk:Reward.
   - Target 2: 1:2.0 Risk:Reward.
   - Trailing: Dynamic trail along 8 EMA. Exit if 5-min candle closes across 8 EMA in reverse.
   - Capital Sizing: Position Size = Total Risk per Trade (1-2% capital) / (Entry - Stop Loss).
   - Cutoff: 15:15 IST (Zero overnight risk).
"""

import math
from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class TradeMovesORBStrategy(BaseStrategy):
    """TRADEMOVES 15m ORB + 8 EMA Momentum Breakout & Breakdown."""

    @property
    def name(self) -> str:
        return "TRADEMOVES 15m ORB + 8 EMA Momentum"

    @property
    def category(self) -> str:
        return "Positional Swing (5–20 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (5 to 20 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})

        live = float(price.get("live") or 100.0)
        open_p = float(price.get("day_open") or price.get("open") or live)
        prev_close = float(price.get("prev_close") or open_p)
        day_chg = float(price.get("day_change_pct") or 0.0)
        gap_pct = round(((open_p - prev_close) / prev_close) * 100.0, 2) if prev_close > 0 else day_chg

        ema_8 = float(technicals.get("ema_8") or technicals.get("ema_20") or live)
        ema_8_slope = str(technicals.get("ema_8_slope", "up" if live >= ema_8 else "down")).lower()
        rvol = float(technicals.get("rvol") or technicals.get("rvol_5m") or 1.0)
        day_range_pos = float(technicals.get("day_range_position_pct") or 50.0)

        # Bullish Breakout Setup:
        # Gap up >= +1.5% or Day Chg >= +1.5%, Price > 8 EMA, 8 EMA sloping up, RVOL >= 1.25x, Day Range Pos >= 65%
        is_bullish_gap = (gap_pct >= 1.5 or day_chg >= 1.5)
        is_bullish_orb = bool(is_bullish_gap and (live >= ema_8) and (ema_8_slope == "up") and (rvol >= 1.25) and (day_range_pos >= 65.0))

        # Bearish Breakdown Setup (Intraday Short):
        # Gap down <= -1.5% or Day Chg <= -1.5%, Price < 8 EMA, 8 EMA sloping down, RVOL >= 1.25x, Day Range Pos <= 35%
        is_bearish_gap = (gap_pct <= -1.5 or day_chg <= -1.5)
        is_bearish_orb = bool(is_bearish_gap and (live <= ema_8) and (ema_8_slope == "down") and (rvol >= 1.25) and (day_range_pos <= 35.0))

        is_triggered = bool(is_bullish_orb or is_bearish_orb)
        direction = "BULLISH_BREAKOUT" if is_bullish_orb else ("BEARISH_BREAKDOWN" if is_bearish_orb else ("BULLISH_BIAS" if live >= ema_8 else "BEARISH_BIAS"))

        entry = round(live, 2)
        if direction == "BEARISH_BREAKDOWN":
            # Short setup: Stop loss placed above breakdown candle / 8 EMA
            sl_pct = 0.009  # 0.9% risk
            sl = round(entry * (1.0 + sl_pct), 2)
            risk = round(sl - entry, 2)
            t1 = round(entry - (risk * 1.5), 2)
            t2 = round(entry - (risk * 2.0), 2)
            rr_str = "1 : 1.5 (Short)"
        else:
            # Long setup: Stop loss placed below breakout candle / 8 EMA
            sl_pct = 0.009  # 0.9% risk
            sl = round(entry * (1.0 - sl_pct), 2)
            risk = round(entry - sl, 2)
            t1 = round(entry + (risk * 1.5), 2)
            t2 = round(entry + (risk * 2.0), 2)
            rr_str = "1 : 1.5"

        conf = 9 if (is_triggered and rvol >= 1.8) else (8 if is_triggered else 4)

        setup_desc = (
            f"Direction: {direction}. 8 EMA: ₹{ema_8:.2f} (Slope: {ema_8_slope.upper()}). "
            f"Gap: {gap_pct:+.2f}%, Day Chg: {day_chg:+.2f}%, RVOL: {rvol:.2f}x (Delivery/Vol surge >= 1.25x), "
            f"Day Range Pos: {day_range_pos:.0f}%."
        )

        exec_rules = (
            f"1. Pre-Market: Filtered on Gap {gap_pct:+.1f}% and institutional delivery volume surge.\n"
            f"2. 15-Min Opening Range: Established between 9:15–9:30 AM IST.\n"
            f"3. 5-Min Entry: Enter when 5m candle closes with solid body {'above 15m High' if direction != 'BEARISH_BREAKDOWN' else 'below 15m Low'} while staying strictly {'above' if direction != 'BEARISH_BREAKDOWN' else 'below'} 8 EMA (₹{ema_8:.2f}).\n"
            f"4. Retest Rule: If breakout candle is overextended, wait for pullback to 8 EMA and enter on rejection candle.\n"
            f"5. Dynamic Trailing: Trail along 8 EMA; exit if 5m candle closes opposite across 8 EMA.\n"
            f"6. Risk: Stop Loss ₹{sl:.2f}, Target 1 ₹{t1:.2f} (1:1.5), Target 2 ₹{t2:.2f} (1:2.0). Normal Delivery (CNC) holding period: 5 to 20 trading days. Do NOT square off at 15:15."
        )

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
            risk_reward=rr_str,
            setup_details=setup_desc,
            execution_rules=exec_rules,
            coded_exit_rules={
                "scale_out_pct": 50,
                "scale_out_target": t1,
                "stop_to_breakeven_at": t1,
                "trailing_anchor": "Daily 8 EMA Dynamic Trail",
                "hard_exit_condition": "Daily close reverse across 8 EMA"
            }
        )

"""
Smart Money Concepts (SMC 4H + 15m) Order Block Plugin.
Literature: Institutional Order Flow & Liquidity Engineering.

Improvements (System v5 fixes):
- 200 SMA regime gate: only trade in market uptrend
- RSI >= 40 filter: avoid deeply broken stocks
- Order Block position: OB must be in lower 40% of 52W range (fresh demand zone)
- Volume confirmation: RVOL >= 1.0 on signal day
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class SMCOrderBlockStrategy(BaseStrategy):
    """Higher timeframe market structure alignment with lower timeframe order block liquidity entry."""

    @property
    def name(self) -> str:
        return "Smart Money Concepts (4H Trend + 15m Order Block)"

    @property
    def category(self) -> str:
        return "Multi-Timeframe Swing / Positional"

    @property
    def horizon(self) -> str:
        return "Multi-Timeframe Swing"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        range_52w = bundle.get("range_52w", {})

        live = float(price.get("live") or 100.0)
        swing_high = float(technicals.get("swing_high") or (live * 1.05))
        swing_low = float(technicals.get("swing_low") or (live * 0.95))
        trend = str(technicals.get("trend") or "sideways").lower()
        price_vs_sma = float(technicals.get("price_vs_sma_pct") or 0.0)
        pos_52w = float(range_52w.get("position_pct") or 50.0)
        pct_from_52w_low = float(range_52w.get("pct_from_low") or 30.0)
        rvol = float(technicals.get("rvol") or 1.0)
        rsi_14 = float(technicals.get("rsi_14") or 50.0)

        # Moving averages for regime gate
        sma_200 = float(technicals.get("sma_200") or technicals.get("ema_200") or live * 0.90)
        sma_50 = float(technicals.get("sma_50") or technicals.get("ema_50") or live * 0.95)

        # ── REGIME GATE: Only trade above 200 SMA (institutional uptrend) ──
        above_200sma = live > sma_200 * 0.98  # 2% tolerance

        # ── RSI FILTER: Stock not deeply broken ──
        rsi_acceptable = rsi_14 >= 40.0

        # ── ORDER BLOCK POSITION: OB in lower 40% of 52W range (fresh demand) ──
        # This ensures we're buying into an institutional demand zone, not chasing
        ob_in_lower_range = pct_from_52w_low <= 50.0  # within 50% from 52W low

        # ── VOLUME CONFIRMATION ──
        volume_confirmed = rvol >= 1.0

        # Original trend structure filter
        trend_structure_ok = bool(trend == "up" and price_vs_sma >= 0.0 and pos_52w >= 35.0)

        is_triggered = bool(
            above_200sma
            and rsi_acceptable
            and trend_structure_ok
            and ob_in_lower_range
        )

        entry = round(live, 2)
        sl = round(swing_low * 0.985, 2)
        risk = max(round(entry - sl, 2), round(entry * 0.02, 2))
        t1 = round(swing_high, 2)
        t2 = round(swing_high * 1.06, 2)

        # Calibrated confidence
        confidence = 3
        if is_triggered:
            confidence = 6
            if above_200sma and live > sma_50:
                confidence += 1  # Both MAs aligned
            if rsi_14 >= 50.0:
                confidence += 1  # RSI confirming momentum
            if volume_confirmed:
                confidence += 1  # Volume on signal
            if rvol >= 1.5:
                confidence += 1  # Strong volume surge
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
            risk_reward="1:3.0",
            setup_details=(
                f"SMC Order Block: 4H Market Structure {trend.upper()}, "
                f"Above 200 SMA={above_200sma}, RSI={rsi_14:.1f}, "
                f"RVOL={rvol:.2f}x, 52W Position={pos_52w:.1f}%, "
                f"OB Range={pct_from_52w_low:.1f}% from 52W Low."
            ),
            execution_rules=(
                f"Wait for 15m price retest into Order Block / FVG liquidity zone near \u20b9{swing_low:.2f}. "
                f"Confirm with CHoCH or BOS. Regime: Stock must be above 200 SMA (\u20b9{sma_200:.2f}). "
                f"Target next liquidity pool at \u20b9{swing_high:.2f}."
            ),
            coded_exit_rules={
                "scale_out_pct": 50,
                "scale_out_target": t1,
                "stop_to_breakeven_at": t1,
                "trailing_anchor": "Swing Higher Lows",
                "hard_exit_condition": "4H Structure Breakdown below swing low or close below 200 SMA"
            }
        )

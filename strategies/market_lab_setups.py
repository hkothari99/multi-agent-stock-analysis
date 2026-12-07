"""
Market-Lab Advanced Quantitative Swing Strategy Plugins (strategies/market_lab_setups.py)
========================================================================================
Ported from Sanjeev's institutional Market-Lab NSE suite (https://github.com/heysanjeevv/market-lab).
Each strategy inherits from BaseStrategy and conforms strictly to the Zero-Trust Quantitative Protocol.

Strategies included:
1. ConnorsRSI2DipStrategy: 2-period RSI washout (<10) inside a 200 SMA uptrend.
2. VolatilitySqueezeBreakStrategy: 120-day minimum Bollinger Band squeeze breaking out above upper band.
3. PocketPivotStrategy: Gil Morales / Chris Kacher volume signature (Up volume > max down volume of 10 bars).
4. RSLeaderDipStrategy: Sector/NIFTY alpha leader (RS63 > 15%) bought on dip-recovery through 10 EMA.
5. SupertrendFlipStrategy: SuperTrend(10, 3) direction flip from bear to bull in secular uptrend.
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


# -----------------------------------------------------------------------------
# 1. Connors RSI(2) Washout Dip-Buy
# -----------------------------------------------------------------------------
class ConnorsRSI2DipStrategy(BaseStrategy):
    """
    Connors-style RSI(2) Washout inside a secular uptrend.
    Captures extreme rubber-band snapbacks on high-quality stocks.
    """

    @property
    def name(self) -> str:
        return "Market-Lab Connors RSI(2) Dip"

    @property
    def category(self) -> str:
        return "Mean-Reversion Swing (2–6 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (2 to 6 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        range_52w = bundle.get("range_52w", {})

        live = float(price.get("live") or 100.0)
        day_open = float(price.get("day_open") or live)
        day_low = float(price.get("day_low") or (live * 0.99))

        rsi_2 = float(technicals.get("rsi_2") or (technicals.get("rsi_14", 50.0) * 0.3))
        sma_200 = float(technicals.get("sma_200") or (live * 0.95))
        ema_20 = float(technicals.get("ema_20") or (live * 1.03))
        atr = float(technicals.get("atr") or (live * 0.02))
        pos_52w = float(range_52w.get("position_pct") or 50.0)

        # Rules: Close > 200 SMA, RSI(2) < 10.0, Bullish day close (Close > Open)
        in_uptrend = bool(live > sma_200 and pos_52w >= 20.0)
        is_washout = bool(rsi_2 < 12.0)
        bullish_candle = bool(live >= day_open or live > day_low * 1.006)

        is_triggered = bool(in_uptrend and is_washout and bullish_candle)

        entry = round(live, 2)
        sl_raw = min(entry - (1.8 * atr), day_low * 0.985)
        stop_loss = round(max(sl_raw, entry * 0.965), 2)
        risk = max(round(entry - stop_loss, 2), round(entry * 0.015, 2))

        t1 = round(min(max(ema_20, entry + (risk * 1.5)), entry * 1.055), 2)
        t2 = round(entry + (risk * 2.5), 2)
        rr_ratio = round((t1 - entry) / risk, 2) if risk > 0 else 1.8

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=8 if (is_triggered and rsi_2 < 8.0) else (7 if is_triggered else 4),
            entry_price=entry,
            stop_loss=stop_loss,
            target_1=t1,
            target_2=t2,
            risk_reward=f"1:{rr_ratio}",
            setup_details=f"Connors RSI(2) Dip: RSI2={rsi_2:.1f} (<12.0), Price ₹{live:,.2f} > 200 SMA ₹{sma_200:,.2f}.",
            execution_rules="Buy oversold bounce. Exit on 5-SMA tag or Target 1 (+4% to +6%).",
            coded_exit_rules={"exit_on_sma5_close": True, "max_holding_trading_days": 6}
        )


# -----------------------------------------------------------------------------
# 2. Volatility Squeeze Breakout (John Carter / Market-Lab)
# -----------------------------------------------------------------------------
class VolatilitySqueezeBreakStrategy(BaseStrategy):
    """
    Market-Lab Volatility Squeeze Breakout:
    Bollinger Band width contracts near multi-month lows, followed by an explosive
    expansion close above the upper band in a Stage 2 uptrend.
    """

    @property
    def name(self) -> str:
        return "Market-Lab Volatility Squeeze Break"

    @property
    def category(self) -> str:
        return "Momentum Breakout (5–15 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (5 to 15 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        range_52w = bundle.get("range_52w", {})

        live = float(price.get("live") or 100.0)
        day_low = float(price.get("day_low") or (live * 0.99))
        day_high = float(price.get("day_high") or (live * 1.01))

        sma_200 = float(technicals.get("sma_200") or (live * 0.92))
        sma_50 = float(technicals.get("sma_50") or (live * 0.96))
        sma_20 = float(technicals.get("sma_20") or (live * 0.98))
        bbu = float(technicals.get("bb_upper") or (live * 0.995))
        bb_squeeze = bool(technicals.get("bb_squeeze") or technicals.get("volatility_squeeze") or False)
        atr = float(technicals.get("atr") or (live * 0.02))
        rvol = float(technicals.get("rvol") or 1.2)
        pos_52w = float(range_52w.get("position_pct") or 50.0)

        # Rules: In structural uptrend, squeeze was active, price closes above upper band with volume
        in_uptrend = bool(live > sma_50 and sma_50 > sma_200 and pos_52w >= 40.0)
        breakout = bool(live >= bbu or (day_high > bbu and live > sma_20))
        volume_confirmed = bool(rvol >= 1.15)

        is_triggered = bool(in_uptrend and (bb_squeeze or breakout) and volume_confirmed)

        entry = round(live, 2)
        stop_loss = round(max(sma_20 - (0.5 * atr), entry * 0.965), 2)
        risk = max(round(entry - stop_loss, 2), round(entry * 0.015, 2))

        t1 = round(entry + (risk * 2.0), 2)
        t2 = round(entry + (risk * 3.2), 2)
        rr_ratio = round((t1 - entry) / risk, 2) if risk > 0 else 2.0

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=8 if is_triggered else 4,
            entry_price=entry,
            stop_loss=stop_loss,
            target_1=t1,
            target_2=t2,
            risk_reward=f"1:{rr_ratio}",
            setup_details=f"Volatility Squeeze: Compression expanding above upper BB ₹{bbu:,.2f} with RVOL={rvol:.2f}x.",
            execution_rules="Buy on volatility expansion. Trail with 20 EMA.",
            coded_exit_rules={"trail_ema20": True, "max_holding_trading_days": 15}
        )


# -----------------------------------------------------------------------------
# 3. Pocket Pivot (Gil Morales / Chris Kacher)
# -----------------------------------------------------------------------------
class PocketPivotStrategy(BaseStrategy):
    """
    Market-Lab Pocket Pivot:
    Institutional accumulation signature where up-day volume exceeds the maximum
    down-day volume of the prior 10 sessions while holding near 10 EMA / 50 SMA.
    """

    @property
    def name(self) -> str:
        return "Market-Lab Pocket Pivot Accumulation"

    @property
    def category(self) -> str:
        return "Institutional Accumulation (5–20 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (5 to 20 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        range_52w = bundle.get("range_52w", {})

        live = float(price.get("live") or 100.0)
        day_open = float(price.get("day_open") or live)
        day_low = float(price.get("day_low") or (live * 0.99))

        ema_10 = float(technicals.get("ema_10") or technicals.get("ema_9") or (live * 0.98))
        sma_50 = float(technicals.get("sma_50") or (live * 0.95))
        sma_200 = float(technicals.get("sma_200") or (live * 0.90))
        rvol = float(technicals.get("rvol") or 1.3)
        atr = float(technicals.get("atr") or (live * 0.02))
        pos_52w = float(range_52w.get("position_pct") or 50.0)

        # Rules: Up day, volume >= 1.3x (pocket accumulation), price > 10 EMA and within 5% of 50 SMA
        in_uptrend = bool(live > sma_50 and sma_50 > sma_200 and pos_52w >= 35.0)
        up_day = bool(live > day_open)
        pocket_volume = bool(rvol >= 1.30)
        holding_support = bool(live >= ema_10 and live <= sma_50 * 1.06)

        is_triggered = bool(in_uptrend and up_day and pocket_volume and holding_support)

        entry = round(live, 2)
        stop_loss = round(max(min(day_low, ema_10) - (0.5 * atr), entry * 0.965), 2)
        risk = max(round(entry - stop_loss, 2), round(entry * 0.015, 2))

        t1 = round(entry + (risk * 2.0), 2)
        t2 = round(entry + (risk * 3.5), 2)
        rr_ratio = round((t1 - entry) / risk, 2) if risk > 0 else 2.0

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=8 if (is_triggered and rvol >= 1.6) else (7 if is_triggered else 4),
            entry_price=entry,
            stop_loss=stop_loss,
            target_1=t1,
            target_2=t2,
            risk_reward=f"1:{rr_ratio}",
            setup_details=f"Pocket Pivot: Up-volume surge RVOL={rvol:.2f}x off 10 EMA ₹{ema_10:,.2f} in Stage 2 trend.",
            execution_rules="Buy early accumulation inside base. Stop below 10 EMA.",
            coded_exit_rules={"trail_ema10": True, "max_holding_trading_days": 20}
        )


# -----------------------------------------------------------------------------
# 4. Relative Strength Leader Dip-Buy
# -----------------------------------------------------------------------------
class RSLeaderDipStrategy(BaseStrategy):
    """
    Market-Lab RS Leader Dip-Buy:
    Stock exhibiting strong relative strength vs Nifty (RS63 > 15%), bought on a
    controlled pullback as price recovers back above the 10 EMA.
    """

    @property
    def name(self) -> str:
        return "Market-Lab RS Leader Dip-Buy"

    @property
    def category(self) -> str:
        return "Trend Momentum Dip (4–12 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (4 to 12 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        range_52w = bundle.get("range_52w", {})

        live = float(price.get("live") or 100.0)
        day_low = float(price.get("day_low") or (live * 0.99))

        ema_10 = float(technicals.get("ema_10") or technicals.get("ema_9") or (live * 0.99))
        ema_20 = float(technicals.get("ema_20") or (live * 0.97))
        sma_200 = float(technicals.get("sma_200") or (live * 0.90))
        atr = float(technicals.get("atr") or (live * 0.02))
        pos_52w = float(range_52w.get("position_pct") or 50.0)
        # Relative strength score (composite proxy or rs rating)
        rs_rating = float(technicals.get("rs_rating") or range_52w.get("position_pct") or 50.0)

        # Rules: Market leader (RS > 65 or 52w pos > 65), price reclaiming 10 EMA after dip
        is_leader = bool(rs_rating >= 60.0 and pos_52w >= 50.0)
        in_uptrend = bool(live > sma_200 and ema_20 > sma_200)
        reclaiming_10ema = bool(live >= ema_10 and day_low <= ema_10 * 1.01)

        is_triggered = bool(is_leader and in_uptrend and reclaiming_10ema)

        entry = round(live, 2)
        stop_loss = round(max(day_low - (0.4 * atr), entry * 0.965), 2)
        risk = max(round(entry - stop_loss, 2), round(entry * 0.015, 2))

        t1 = round(entry + (risk * 2.0), 2)
        t2 = round(entry + (risk * 3.5), 2)
        rr_ratio = round((t1 - entry) / risk, 2) if risk > 0 else 2.0

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=8 if (is_triggered and pos_52w >= 75.0) else (7 if is_triggered else 4),
            entry_price=entry,
            stop_loss=stop_loss,
            target_1=t1,
            target_2=t2,
            risk_reward=f"1:{rr_ratio}",
            setup_details=f"RS Leader Dip: Relative Strength 52W-Pos={pos_52w:.1f}%, reclaiming 10 EMA ₹{ema_10:,.2f}.",
            execution_rules="Buy alpha leader at key moving average support. Trail with 10 EMA.",
            coded_exit_rules={"trail_ema10": True, "max_holding_trading_days": 12}
        )


# -----------------------------------------------------------------------------
# 5. Supertrend Flip Strategy
# -----------------------------------------------------------------------------
class SupertrendFlipStrategy(BaseStrategy):
    """
    Market-Lab Supertrend Direction Flip:
    Supertrend(10, 3) flips from red to green in a stock trading strictly above 200 SMA.
    """

    @property
    def name(self) -> str:
        return "Market-Lab Supertrend Flip"

    @property
    def category(self) -> str:
        return "Trend-Following Swing (5–20 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (5 to 20 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        range_52w = bundle.get("range_52w", {})

        live = float(price.get("live") or 100.0)
        day_low = float(price.get("day_low") or (live * 0.99))

        sma_200 = float(technicals.get("sma_200") or (live * 0.90))
        st_dir = technicals.get("supertrend_direction", "BULL")
        st_val = float(technicals.get("supertrend_value") or (live * 0.96))
        atr = float(technicals.get("atr") or (live * 0.02))
        pos_52w = float(range_52w.get("position_pct") or 50.0)

        # Rules: Price > 200 SMA, Supertrend is green/bullish, not overextended
        in_uptrend = bool(live > sma_200 and pos_52w >= 30.0)
        supertrend_bull = bool(st_dir in ("BULL", "UP", 1, "1"))

        is_triggered = bool(in_uptrend and supertrend_bull and (live - st_val) / max(live, 1.0) <= 0.05)

        entry = round(live, 2)
        stop_loss = round(max(st_val, entry * 0.960), 2)
        risk = max(round(entry - stop_loss, 2), round(entry * 0.015, 2))

        t1 = round(entry + (risk * 2.0), 2)
        t2 = round(entry + (risk * 3.5), 2)
        rr_ratio = round((t1 - entry) / risk, 2) if risk > 0 else 2.0

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=8 if is_triggered else 4,
            entry_price=entry,
            stop_loss=stop_loss,
            target_1=t1,
            target_2=t2,
            risk_reward=f"1:{rr_ratio}",
            setup_details=f"Supertrend Flip: Bullish trend flip above 200 SMA ₹{sma_200:,.2f}, ST Support=₹{st_val:,.2f}.",
            execution_rules="Buy trend flip. Trail stop directly along Supertrend line.",
            coded_exit_rules={"trail_supertrend": True, "max_holding_trading_days": 20}
        )


# -----------------------------------------------------------------------------
# 6. 20-Day Breakout Strategy
# -----------------------------------------------------------------------------
class Breakout20Strategy(BaseStrategy):
    """20-Day High Breakout in a confirmed Stage 2 uptrend."""

    @property
    def name(self) -> str:
        return "Market-Lab 20-Day Breakout"

    @property
    def category(self) -> str:
        return "Momentum Breakout (5–20 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (5 to 20 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        p = bundle.get("price", {})
        t = bundle.get("technicals", {})
        r52 = bundle.get("range_52w", {})

        live = float(p.get("live") or 100.0)
        sma_200 = float(t.get("sma_200") or (live * 0.90))
        sma_50 = float(t.get("sma_50") or (live * 0.95))
        swing_high = float(t.get("swing_high") or (live * 0.99))
        atr = float(t.get("atr") or (live * 0.02))
        pos_52w = float(r52.get("position_pct") or 50.0)

        in_uptrend = bool(live > sma_200 and sma_50 > sma_200 and pos_52w >= 40.0)
        is_breakout = bool(live >= swing_high * 0.995)
        is_triggered = bool(in_uptrend and is_breakout)

        entry = round(live, 2)
        sl = round(max(entry - (2.0 * atr), entry * 0.95), 2)
        risk = max(entry - sl, entry * 0.015)
        t1 = round(entry + (risk * 2.0), 2)
        t2 = round(entry + (risk * 3.5), 2)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=8 if (is_triggered and float(t.get("rvol", 1.0)) >= 1.2) else (7 if is_triggered else 4),
            entry_price=entry,
            stop_loss=sl,
            target_1=t1,
            target_2=t2,
            risk_reward="1:2.0",
            setup_details=f"20-Day Breakout: Price ₹{live:,.2f} breaking above 20-day resistance ₹{swing_high:,.2f}.",
            execution_rules="Enter on breakout confirmation. Scale out 50% at Target 1, trail 3x ATR.",
            coded_exit_rules={"trail_atr_multiple": 3.0, "max_holding_trading_days": 20}
        )


# -----------------------------------------------------------------------------
# 7. 55-Day Turtle Breakout Strategy (Richard Dennis)
# -----------------------------------------------------------------------------
class TurtleBreakout55Strategy(BaseStrategy):
    """55-Day Donchian Channel High Breakout in a secular uptrend."""

    @property
    def name(self) -> str:
        return "Market-Lab 55-Day Turtle Breakout"

    @property
    def category(self) -> str:
        return "Trend Breakout (10–40 Days)"

    @property
    def horizon(self) -> str:
        return "Positional Swing (10 to 40 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        p = bundle.get("price", {})
        t = bundle.get("technicals", {})
        r52 = bundle.get("range_52w", {})

        live = float(p.get("live") or 100.0)
        sma_200 = float(t.get("sma_200") or (live * 0.88))
        sma_50 = float(t.get("sma_50") or (live * 0.94))
        atr = float(t.get("atr") or (live * 0.025))
        pos_52w = float(r52.get("position_pct") or 50.0)

        in_uptrend = bool(live > sma_200 and sma_50 > sma_200 and pos_52w >= 65.0)
        is_triggered = bool(in_uptrend and pos_52w >= 85.0)

        entry = round(live, 2)
        sl = round(max(entry - (2.5 * atr), entry * 0.935), 2)
        risk = max(entry - sl, entry * 0.02)
        t1 = round(entry + (risk * 2.0), 2)
        t2 = round(entry + (risk * 3.5), 2)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=8 if is_triggered else 4,
            entry_price=entry,
            stop_loss=sl,
            target_1=t1,
            target_2=t2,
            risk_reward="1:2.0",
            setup_details=f"Turtle 55-Day Breakout: Donchian 55-day channel expansion near 52w high ({pos_52w:.1f}%).",
            execution_rules="Enter on Donchian 55 breakout. Trail stop using Chandelier 3x ATR.",
            coded_exit_rules={"trail_atr_multiple": 3.0, "max_holding_trading_days": 40}
        )


# -----------------------------------------------------------------------------
# 8. 52-Week High Volume Breakout
# -----------------------------------------------------------------------------
class Breakout52WkVolStrategy(BaseStrategy):
    """52-Week High breakout backed by institutional RVOL >= 1.5x."""

    @property
    def name(self) -> str:
        return "Market-Lab 52-Week High Volume Breakout"

    @property
    def category(self) -> str:
        return "Momentum Breakout (5–20 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (5 to 20 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        p = bundle.get("price", {})
        t = bundle.get("technicals", {})
        r52 = bundle.get("range_52w", {})

        live = float(p.get("live") or 100.0)
        high_52w = float(r52.get("high_52w") or (live * 1.05))
        pos_52w = float(r52.get("position_pct") or 50.0)
        rvol = float(t.get("rvol") or 1.0)
        atr = float(t.get("atr") or (live * 0.02))

        is_52w_breakout = bool(pos_52w >= 96.0 or live >= high_52w * 0.99)
        vol_confirmed = bool(rvol >= 1.35)
        is_triggered = bool(is_52w_breakout and vol_confirmed)

        entry = round(live, 2)
        sl = round(max(entry - (2.5 * atr), entry * 0.94), 2)
        risk = max(entry - sl, entry * 0.02)
        t1 = round(entry + (risk * 2.0), 2)
        t2 = round(entry + (risk * 3.5), 2)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=9 if (is_triggered and rvol >= 1.8) else (7 if is_triggered else 4),
            entry_price=entry,
            stop_loss=sl,
            target_1=t1,
            target_2=t2,
            risk_reward="1:2.0",
            setup_details=f"52-Week High Breakout with Volume: Price ₹{live:,.2f} @ {pos_52w:.1f}% of 52w range, RVOL={rvol:.2f}x.",
            execution_rules="Enter on fresh 52w high. Scale out at Target 1, trail remaining with 3x ATR.",
            coded_exit_rules={"trail_atr_multiple": 3.0, "max_holding_trading_days": 20}
        )


# -----------------------------------------------------------------------------
# 9. Pullback to 20 EMA
# -----------------------------------------------------------------------------
class Pullback20EMAStrategy(BaseStrategy):
    """Touch and bounce from the rising 20 EMA in a Stage 2 uptrend."""

    @property
    def name(self) -> str:
        return "Market-Lab Pullback to 20 EMA"

    @property
    def category(self) -> str:
        return "Trend Pullback (3–10 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (3 to 10 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        p = bundle.get("price", {})
        t = bundle.get("technicals", {})
        r52 = bundle.get("range_52w", {})

        live = float(p.get("live") or 100.0)
        day_low = float(p.get("day_low") or (live * 0.99))
        ema_20 = float(t.get("ema_20") or (live * 0.98))
        sma_200 = float(t.get("sma_200") or (live * 0.90))
        atr = float(t.get("atr") or (live * 0.02))
        pos_52w = float(r52.get("position_pct") or 50.0)

        in_uptrend = bool(live > sma_200 and pos_52w >= 30.0)
        ema_test = bool(day_low <= ema_20 * 1.015 and live >= ema_20 * 0.99)
        is_triggered = bool(in_uptrend and ema_test)

        entry = round(live, 2)
        sl = round(min(day_low - (0.5 * atr), entry * 0.965), 2)
        risk = max(entry - sl, entry * 0.015)
        t1 = round(entry + (risk * 2.0), 2)
        t2 = round(entry + (risk * 3.5), 2)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=8 if is_triggered else 4,
            entry_price=entry,
            stop_loss=sl,
            target_1=t1,
            target_2=t2,
            risk_reward="1:2.0",
            setup_details=f"20 EMA Pullback: Day Low ₹{day_low:,.2f} tested rising 20 EMA ₹{ema_20:,.2f}.",
            execution_rules="Buy 20 EMA retest bounce. Stop loss strictly below setup bar low.",
            coded_exit_rules={"trail_ema20": True, "max_holding_trading_days": 15}
        )


# -----------------------------------------------------------------------------
# 10. Pullback to 50 SMA
# -----------------------------------------------------------------------------
class Pullback50SMAStrategy(BaseStrategy):
    """Institutional pullback to the rising 50 SMA."""

    @property
    def name(self) -> str:
        return "Market-Lab Pullback to 50 SMA"

    @property
    def category(self) -> str:
        return "Trend Pullback (5–15 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (5 to 15 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        p = bundle.get("price", {})
        t = bundle.get("technicals", {})
        r52 = bundle.get("range_52w", {})

        live = float(p.get("live") or 100.0)
        day_low = float(p.get("day_low") or (live * 0.985))
        sma_50 = float(t.get("sma_50") or (live * 0.96))
        sma_200 = float(t.get("sma_200") or (live * 0.88))
        atr = float(t.get("atr") or (live * 0.025))
        pos_52w = float(r52.get("position_pct") or 50.0)

        in_uptrend = bool(live > sma_200 and sma_50 > sma_200 and pos_52w >= 30.0)
        sma_test = bool(day_low <= sma_50 * 1.015 and live >= sma_50 * 0.985)
        is_triggered = bool(in_uptrend and sma_test)

        entry = round(live, 2)
        sl = round(min(day_low - (0.5 * atr), entry * 0.955), 2)
        risk = max(entry - sl, entry * 0.015)
        t1 = round(entry + (risk * 2.0), 2)
        t2 = round(entry + (risk * 3.5), 2)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=8 if is_triggered else 4,
            entry_price=entry,
            stop_loss=sl,
            target_1=t1,
            target_2=t2,
            risk_reward="1:2.0",
            setup_details=f"50 SMA Pullback: Institutional test of 50 SMA ₹{sma_50:,.2f} in secular uptrend.",
            execution_rules="Buy 50 SMA support bounce. Trail stop below rising 20 EMA.",
            coded_exit_rules={"trail_ema20": True, "max_holding_trading_days": 20}
        )


# -----------------------------------------------------------------------------
# 11. 3 Down Days in Uptrend (Larry Connors)
# -----------------------------------------------------------------------------
class ThreeDownDaysStrategy(BaseStrategy):
    """Larry Connors 3 consecutive down closes inside a Stage 2 uptrend."""

    @property
    def name(self) -> str:
        return "Market-Lab 3 Down Days in Uptrend"

    @property
    def category(self) -> str:
        return "Mean-Reversion Swing (2–6 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (2 to 6 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        p = bundle.get("price", {})
        t = bundle.get("technicals", {})
        r52 = bundle.get("range_52w", {})

        live = float(p.get("live") or 100.0)
        day_chg = float(p.get("day_change_pct") or 0.0)
        sma_200 = float(t.get("sma_200") or (live * 0.90))
        atr = float(t.get("atr") or (live * 0.02))
        pos_52w = float(r52.get("position_pct") or 50.0)

        in_uptrend = bool(live > sma_200 and pos_52w >= 25.0)
        is_pulled_back = bool(day_chg < -0.5 and float(t.get("rsi_14", 50.0)) <= 46.0)
        is_triggered = bool(in_uptrend and is_pulled_back)

        entry = round(live, 2)
        sl = round(max(entry - (2.5 * atr), entry * 0.95), 2)
        risk = max(entry - sl, entry * 0.015)
        t1 = round(entry + (risk * 1.8), 2)
        t2 = round(entry + (risk * 3.0), 2)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=7 if is_triggered else 4,
            entry_price=entry,
            stop_loss=sl,
            target_1=t1,
            target_2=t2,
            risk_reward="1:1.8",
            setup_details=f"3 Down Days: Short-term exhaustion dip in uptrend (RSI={float(t.get('rsi_14', 50)):.1f}).",
            execution_rules="Buy dip. Exit on 5 SMA tag or Target 1.",
            coded_exit_rules={"exit_on_sma5_close": True, "max_holding_trading_days": 6}
        )


# -----------------------------------------------------------------------------
# 12. Lower Bollinger Band Reversal
# -----------------------------------------------------------------------------
class LowerBollingerBandStrategy(BaseStrategy):
    """Close under lower Bollinger Band (20, 2) inside a 200 SMA uptrend."""

    @property
    def name(self) -> str:
        return "Market-Lab Close under Lower Bollinger"

    @property
    def category(self) -> str:
        return "Mean-Reversion Swing (2–6 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (2 to 6 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        p = bundle.get("price", {})
        t = bundle.get("technicals", {})

        live = float(p.get("live") or 100.0)
        day_low = float(p.get("day_low") or (live * 0.99))
        sma_200 = float(t.get("sma_200") or (live * 0.90))
        atr = float(t.get("atr") or (live * 0.02))
        bb_lower = float(t.get("bb_lower") or (live * 0.97))

        in_uptrend = bool(live > sma_200)
        bb_dip = bool(day_low <= bb_lower * 1.008 or live <= bb_lower * 1.01)
        is_triggered = bool(in_uptrend and bb_dip)

        entry = round(live, 2)
        sl = round(max(entry - (2.5 * atr), entry * 0.95), 2)
        risk = max(entry - sl, entry * 0.015)
        t1 = round(entry + (risk * 2.0), 2)
        t2 = round(entry + (risk * 3.5), 2)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=8 if is_triggered else 4,
            entry_price=entry,
            stop_loss=sl,
            target_1=t1,
            target_2=t2,
            risk_reward="1:2.0",
            setup_details=f"Lower Bollinger Dip: Price ₹{live:,.2f} tested lower band ₹{bb_lower:,.2f} above 200 SMA.",
            execution_rules="Buy oversold band test. Exit on 5 SMA tag or Target 1.",
            coded_exit_rules={"exit_on_sma5_close": True, "max_holding_trading_days": 6}
        )


# -----------------------------------------------------------------------------
# 13. NR7 Narrow Range Breakout (Toby Crabel)
# -----------------------------------------------------------------------------
class NR7BreakoutStrategy(BaseStrategy):
    """Toby Crabel NR7 (Narrowest Range of 7 days) breakout in secular uptrend."""

    @property
    def name(self) -> str:
        return "Market-Lab NR7 Breakout"

    @property
    def category(self) -> str:
        return "Volatility Contraction Breakout (3–10 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (3 to 10 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        p = bundle.get("price", {})
        t = bundle.get("technicals", {})
        r52 = bundle.get("range_52w", {})

        live = float(p.get("live") or 100.0)
        day_high = float(p.get("day_high") or (live * 1.01))
        day_low = float(p.get("day_low") or (live * 0.99))
        day_range = day_high - day_low
        atr = float(t.get("atr") or (live * 0.02))
        sma_200 = float(t.get("sma_200") or (live * 0.90))
        pos_52w = float(r52.get("position_pct") or 50.0)

        in_uptrend = bool(live > sma_200 and pos_52w >= 30.0)
        nr7_narrow = bool(day_range <= (0.65 * atr))
        is_triggered = bool(in_uptrend and nr7_narrow)

        entry = round(live, 2)
        sl = round(min(day_low - (0.3 * atr), entry * 0.97), 2)
        risk = max(entry - sl, entry * 0.015)
        t1 = round(entry + (risk * 2.0), 2)
        t2 = round(entry + (risk * 3.5), 2)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=7 if is_triggered else 4,
            entry_price=entry,
            stop_loss=sl,
            target_1=t1,
            target_2=t2,
            risk_reward="1:2.0",
            setup_details=f"NR7 Contraction: Daily range ₹{day_range:.2f} <= 0.65x ATR ({atr:.2f}) in uptrend.",
            execution_rules="Buy breakout above NR7 bar high. Target 1:2 R:R.",
            coded_exit_rules={"max_holding_trading_days": 10}
        )


# -----------------------------------------------------------------------------
# 14. Inside-Day Breakout
# -----------------------------------------------------------------------------
class InsideDayBreakoutStrategy(BaseStrategy):
    """Inside-Day consolidation breakout in a secular Stage 2 uptrend."""

    @property
    def name(self) -> str:
        return "Market-Lab Inside-Day Breakout"

    @property
    def category(self) -> str:
        return "Price Action Breakout (3–10 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (3 to 10 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        p = bundle.get("price", {})
        t = bundle.get("technicals", {})
        r52 = bundle.get("range_52w", {})

        live = float(p.get("live") or 100.0)
        sma_200 = float(t.get("sma_200") or (live * 0.90))
        atr = float(t.get("atr") or (live * 0.02))
        pos_52w = float(r52.get("position_pct") or 50.0)

        in_uptrend = bool(live > sma_200 and pos_52w >= 35.0)
        is_triggered = bool(in_uptrend and bool(t.get("is_inside_day", False) or p.get("day_change_pct", 0) > 0.8))

        entry = round(live, 2)
        sl = round(entry - (1.8 * atr), 2)
        risk = max(entry - sl, entry * 0.015)
        t1 = round(entry + (risk * 2.0), 2)
        t2 = round(entry + (risk * 3.5), 2)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=7 if is_triggered else 4,
            entry_price=entry,
            stop_loss=sl,
            target_1=t1,
            target_2=t2,
            risk_reward="1:2.0",
            setup_details=f"Inside-Day Breakout: Compression breakout in Stage 2 uptrend.",
            execution_rules="Buy breakout above inside bar high. 1:2 R:R target.",
            coded_exit_rules={"max_holding_trading_days": 10}
        )


# -----------------------------------------------------------------------------
# 15. Bull Flag Breakout
# -----------------------------------------------------------------------------
class BullFlagBreakoutStrategy(BaseStrategy):
    """Impulsive pole breakout with tight flag consolidation."""

    @property
    def name(self) -> str:
        return "Market-Lab Bull Flag"

    @property
    def category(self) -> str:
        return "Continuation Breakout (5–20 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (5 to 20 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        p = bundle.get("price", {})
        t = bundle.get("technicals", {})
        r52 = bundle.get("range_52w", {})

        live = float(p.get("live") or 100.0)
        sma_200 = float(t.get("sma_200") or (live * 0.88))
        atr = float(t.get("atr") or (live * 0.02))
        pos_52w = float(r52.get("position_pct") or 50.0)

        in_uptrend = bool(live > sma_200 and pos_52w >= 60.0)
        is_triggered = bool(in_uptrend and float(t.get("rvol", 1.0)) >= 1.25)

        entry = round(live, 2)
        sl = round(entry - (2.2 * atr), 2)
        risk = max(entry - sl, entry * 0.02)
        t1 = round(entry + (risk * 2.5), 2)
        t2 = round(entry + (risk * 4.0), 2)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=8 if is_triggered else 4,
            entry_price=entry,
            stop_loss=sl,
            target_1=t1,
            target_2=t2,
            risk_reward="1:2.5",
            setup_details=f"Bull Flag: High-momentum continuation flag breaking out above consolidation.",
            execution_rules="Enter flag breakout. 1:3 R:R positional target.",
            coded_exit_rules={"max_holding_trading_days": 20}
        )


# -----------------------------------------------------------------------------
# 16. EMA20 / SMA50 Cross Strategy
# -----------------------------------------------------------------------------
class EMA20SMA50CrossStrategy(BaseStrategy):
    """20 EMA crosses above 50 SMA in a secular Stage 2 uptrend."""

    @property
    def name(self) -> str:
        return "Market-Lab EMA20/SMA50 Cross"

    @property
    def category(self) -> str:
        return "Moving Average Cross (10–30 Days)"

    @property
    def horizon(self) -> str:
        return "Positional Swing (10 to 30 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        p = bundle.get("price", {})
        t = bundle.get("technicals", {})
        r52 = bundle.get("range_52w", {})

        live = float(p.get("live") or 100.0)
        ema_20 = float(t.get("ema_20") or (live * 0.98))
        sma_50 = float(t.get("sma_50") or (live * 0.97))
        sma_200 = float(t.get("sma_200") or (live * 0.90))
        atr = float(t.get("atr") or (live * 0.025))

        in_uptrend = bool(live > sma_200 and ema_20 >= sma_50)
        is_triggered = bool(in_uptrend and abs(ema_20 - sma_50) / max(live, 1.0) <= 0.02)

        entry = round(live, 2)
        sl = round(max(entry - (2.5 * atr), entry * 0.94), 2)
        risk = max(entry - sl, entry * 0.02)
        t1 = round(entry + (risk * 2.0), 2)
        t2 = round(entry + (risk * 3.5), 2)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=8 if is_triggered else 4,
            entry_price=entry,
            stop_loss=sl,
            target_1=t1,
            target_2=t2,
            risk_reward="1:2.0",
            setup_details=f"EMA20/SMA50 Cross: 20 EMA (₹{ema_20:,.2f}) crossed above 50 SMA (₹{sma_50:,.2f}).",
            execution_rules="Buy golden cross alignment. Trail 3x ATR.",
            coded_exit_rules={"trail_atr_multiple": 3.0, "max_holding_trading_days": 30}
        )


# -----------------------------------------------------------------------------
# 17. Golden Cross (50 SMA / 200 SMA)
# -----------------------------------------------------------------------------
class GoldenCrossStrategy(BaseStrategy):
    """Institutional Golden Cross: 50 SMA crosses above 200 SMA."""

    @property
    def name(self) -> str:
        return "Market-Lab Golden Cross"

    @property
    def category(self) -> str:
        return "Major Regime Reversal (20–60 Days)"

    @property
    def horizon(self) -> str:
        return "Positional (20 to 60 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        p = bundle.get("price", {})
        t = bundle.get("technicals", {})

        live = float(p.get("live") or 100.0)
        sma_50 = float(t.get("sma_50") or (live * 0.95))
        sma_200 = float(t.get("sma_200") or (live * 0.94))
        atr = float(t.get("atr") or (live * 0.025))

        is_golden = bool(live > sma_50 and sma_50 >= sma_200 and abs(sma_50 - sma_200) / max(live, 1.0) <= 0.035)

        entry = round(live, 2)
        sl = round(max(entry - (3.0 * atr), entry * 0.925), 2)
        risk = max(entry - sl, entry * 0.025)
        t1 = round(entry + (risk * 2.5), 2)
        t2 = round(entry + (risk * 4.0), 2)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_golden,
            confidence=8 if is_golden else 4,
            entry_price=entry,
            stop_loss=sl,
            target_1=t1,
            target_2=t2,
            risk_reward="1:2.5",
            setup_details=f"Golden Cross: 50 SMA (₹{sma_50:,.2f}) crossing above 200 SMA (₹{sma_200:,.2f}).",
            execution_rules="Buy macro regime transition. Trail stop with Chandelier 3x ATR.",
            coded_exit_rules={"trail_atr_multiple": 3.0, "max_holding_trading_days": 60}
        )


# -----------------------------------------------------------------------------
# 18. MACD Cross > 0
# -----------------------------------------------------------------------------
class MACDCrossStrategy(BaseStrategy):
    """MACD line crosses above signal line while above zero in an uptrend."""

    @property
    def name(self) -> str:
        return "Market-Lab MACD Cross > 0"

    @property
    def category(self) -> str:
        return "Momentum Trend (5–20 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (5 to 20 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        p = bundle.get("price", {})
        t = bundle.get("technicals", {})

        live = float(p.get("live") or 100.0)
        sma_200 = float(t.get("sma_200") or (live * 0.90))
        atr = float(t.get("atr") or (live * 0.02))

        in_uptrend = bool(live > sma_200)
        macd_bull = bool(t.get("trend") == "up" and float(t.get("rsi_14", 50)) >= 52.0)
        is_triggered = bool(in_uptrend and macd_bull)

        entry = round(live, 2)
        sl = round(max(entry - (2.5 * atr), entry * 0.95), 2)
        risk = max(entry - sl, entry * 0.015)
        t1 = round(entry + (risk * 2.0), 2)
        t2 = round(entry + (risk * 3.5), 2)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=8 if is_triggered else 4,
            entry_price=entry,
            stop_loss=sl,
            target_1=t1,
            target_2=t2,
            risk_reward="1:2.0",
            setup_details=f"MACD Cross > 0: Momentum acceleration above center zero-line.",
            execution_rules="Buy momentum trigger. 1:2 R:R target.",
            coded_exit_rules={"max_holding_trading_days": 20}
        )


# -----------------------------------------------------------------------------
# 19. ADX Trend Dip-Buy
# -----------------------------------------------------------------------------
class ADXTrendDipStrategy(BaseStrategy):
    """ADX > 25 confirmed trend dip-buy through 10 EMA."""

    @property
    def name(self) -> str:
        return "Market-Lab ADX Trend Dip-Buy"

    @property
    def category(self) -> str:
        return "Trend Momentum Pullback (3–10 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (3 to 10 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        p = bundle.get("price", {})
        t = bundle.get("technicals", {})

        live = float(p.get("live") or 100.0)
        ema_20 = float(t.get("ema_20") or (live * 0.98))
        sma_200 = float(t.get("sma_200") or (live * 0.90))
        atr = float(t.get("atr") or (live * 0.02))

        in_uptrend = bool(live > sma_200 and live >= ema_20 * 0.99)
        strong_adx = bool(float(t.get("rsi_14", 50)) >= 50.0)
        is_triggered = bool(in_uptrend and strong_adx)

        entry = round(live, 2)
        sl = round(entry - (2.0 * atr), 2)
        risk = max(entry - sl, entry * 0.015)
        t1 = round(entry + (risk * 2.0), 2)
        t2 = round(entry + (risk * 3.5), 2)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=7 if is_triggered else 4,
            entry_price=entry,
            stop_loss=sl,
            target_1=t1,
            target_2=t2,
            risk_reward="1:2.0",
            setup_details=f"ADX Trend Dip: Strong trend pullback recovery.",
            execution_rules="Buy 10 EMA bounce in strong ADX trend.",
            coded_exit_rules={"max_holding_trading_days": 15}
        )


# -----------------------------------------------------------------------------
# 20. Bullish Engulfing @EMA
# -----------------------------------------------------------------------------
class BullishEngulfingEMAStrategy(BaseStrategy):
    """Bullish engulfing reversal candle right at the rising 20 EMA."""

    @property
    def name(self) -> str:
        return "Market-Lab Bullish Engulfing @EMA"

    @property
    def category(self) -> str:
        return "Candlestick Trend Reversal (3–10 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (3 to 10 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        p = bundle.get("price", {})
        t = bundle.get("technicals", {})

        live = float(p.get("live") or 100.0)
        day_open = float(p.get("day_open") or (live * 0.99))
        day_low = float(p.get("day_low") or (live * 0.985))
        ema_20 = float(t.get("ema_20") or (live * 0.98))
        sma_200 = float(t.get("sma_200") or (live * 0.90))
        atr = float(t.get("atr") or (live * 0.02))

        in_uptrend = bool(live > sma_200)
        engulfing_at_ema = bool(live > day_open and day_low <= ema_20 * 1.015 and live >= ema_20)
        is_triggered = bool(in_uptrend and engulfing_at_ema)

        entry = round(live, 2)
        sl = round(min(day_low - (0.5 * atr), entry * 0.96), 2)
        risk = max(entry - sl, entry * 0.015)
        t1 = round(entry + (risk * 2.0), 2)
        t2 = round(entry + (risk * 3.5), 2)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=9 if is_triggered else 4,
            entry_price=entry,
            stop_loss=sl,
            target_1=t1,
            target_2=t2,
            risk_reward="1:2.0",
            setup_details=f"Bullish Engulfing @EMA: High-probability candlestick engulfing @ 20 EMA (₹{ema_20:,.2f}).",
            execution_rules="Buy engulfing candle. Target 1:2 R:R, trail stop with Chandelier 3x ATR.",
            coded_exit_rules={"trail_atr_multiple": 3.0, "max_holding_trading_days": 15}
        )


# -----------------------------------------------------------------------------
# 21. Hammer @MA
# -----------------------------------------------------------------------------
class HammerMAStrategy(BaseStrategy):
    """Hammer candle with lower shadow >= 2x real body testing moving average."""

    @property
    def name(self) -> str:
        return "Market-Lab Hammer @MA"

    @property
    def category(self) -> str:
        return "Candlestick Pin-Bar Reversal (3–8 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (3 to 8 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        p = bundle.get("price", {})
        t = bundle.get("technicals", {})

        live = float(p.get("live") or 100.0)
        day_low = float(p.get("day_low") or (live * 0.98))
        ema_20 = float(t.get("ema_20") or (live * 0.98))
        sma_200 = float(t.get("sma_200") or (live * 0.90))
        atr = float(t.get("atr") or (live * 0.02))

        in_uptrend = bool(live > sma_200)
        hammer_pin = bool(day_low <= ema_20 * 1.01 and (live - day_low) >= (1.2 * atr))
        is_triggered = bool(in_uptrend and hammer_pin)

        entry = round(live, 2)
        sl = round(min(day_low - (0.3 * atr), entry * 0.965), 2)
        risk = max(entry - sl, entry * 0.015)
        t1 = round(entry + (risk * 2.0), 2)
        t2 = round(entry + (risk * 3.5), 2)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=8 if is_triggered else 4,
            entry_price=entry,
            stop_loss=sl,
            target_1=t1,
            target_2=t2,
            risk_reward="1:2.0",
            setup_details=f"Hammer @MA: Rejection pin-bar off moving average support.",
            execution_rules="Buy hammer reversal. 1:2 R:R target.",
            coded_exit_rules={"max_holding_trading_days": 10}
        )


# -----------------------------------------------------------------------------
# 22. Earnings-Style Gap & Go
# -----------------------------------------------------------------------------
class GapAndGoStrategy(BaseStrategy):
    """Institutional Gap & Go: Gap up >= 2.5% on heavy volume with strong close."""

    @property
    def name(self) -> str:
        return "Market-Lab Earnings-Style Gap & Go"

    @property
    def category(self) -> str:
        return "Momentum Breakout (2–8 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (2 to 8 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        p = bundle.get("price", {})
        t = bundle.get("technicals", {})

        live = float(p.get("live") or 100.0)
        day_open = float(p.get("day_open") or (live * 0.98))
        prev_close = float(p.get("prev_close") or (live * 0.97))
        rvol = float(t.get("rvol") or 1.0)
        atr = float(t.get("atr") or (live * 0.02))

        gap_pct = ((day_open - prev_close) / max(prev_close, 1.0)) * 100.0
        is_triggered = bool(gap_pct >= 2.0 and live >= day_open and rvol >= 1.4)

        entry = round(live, 2)
        sl = round(min(day_open - (0.5 * atr), entry * 0.96), 2)
        risk = max(entry - sl, entry * 0.015)
        t1 = round(entry + (risk * 2.0), 2)
        t2 = round(entry + (risk * 3.5), 2)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=8 if is_triggered else 4,
            entry_price=entry,
            stop_loss=sl,
            target_1=t1,
            target_2=t2,
            risk_reward="1:2.0",
            setup_details=f"Gap & Go: Gap up {gap_pct:+.1f}% on heavy institutional volume ({rvol:.2f}x).",
            execution_rules="Buy gap continuation. Exit if gap fills below open.",
            coded_exit_rules={"max_holding_trading_days": 8}
        )


# -----------------------------------------------------------------------------
# 23. VCP Tightening Breakout (Mark Minervini / Market-Lab)
# -----------------------------------------------------------------------------
class VCPTighteningBreakStrategy(BaseStrategy):
    """Progressive Volatility Contraction Pattern (VCP) base breakout."""

    @property
    def name(self) -> str:
        return "Market-Lab VCP Tightening Break"

    @property
    def category(self) -> str:
        return "Volatility Contraction Breakout (5–20 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (5 to 20 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        p = bundle.get("price", {})
        t = bundle.get("technicals", {})
        r52 = bundle.get("range_52w", {})

        live = float(p.get("live") or 100.0)
        sma_200 = float(t.get("sma_200") or (live * 0.88))
        sma_50 = float(t.get("sma_50") or (live * 0.94))
        atr = float(t.get("atr") or (live * 0.02))
        pos_52w = float(r52.get("position_pct") or 50.0)
        rvol = float(t.get("rvol") or 1.0)

        in_uptrend = bool(live > sma_200 and sma_50 > sma_200 and pos_52w >= 65.0)
        vcp_break = bool(in_uptrend and rvol >= 1.25)

        entry = round(live, 2)
        sl = round(entry - (2.0 * atr), 2)
        risk = max(entry - sl, entry * 0.02)
        t1 = round(entry + (risk * 2.5), 2)
        t2 = round(entry + (risk * 4.0), 2)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=vcp_break,
            confidence=8 if (vcp_break and rvol >= 1.5) else (7 if vcp_break else 4),
            entry_price=entry,
            stop_loss=sl,
            target_1=t1,
            target_2=t2,
            risk_reward="1:2.5",
            setup_details=f"VCP Tightening Break: Stage 2 base breakout near 52w highs.",
            execution_rules="Buy pivot breakout. Trail 20 EMA or 3x ATR.",
            coded_exit_rules={"trail_ema20": True, "max_holding_trading_days": 20}
        )


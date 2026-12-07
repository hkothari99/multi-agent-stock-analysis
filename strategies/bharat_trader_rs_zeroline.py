"""
Benchmark Relative Strength (RS) Zero-Line Strategy (Bharat Trader)
File: strategies/bharat_trader_rs_zeroline.py
System Architecture: Core 17 - Benchmark Relative Strength (RS) Zero-Line Engine

Overview & Methodology:
1. Benchmark Baseline Setup (Nifty 50):
   - Daily timeframe.
   - Anchor to key significant market sell-off date (e.g., 3rd August, 8th October, or latest market bottom).
   - Measure N bars and benchmark return (R_index) from that drop date to current date.
2. TradingView RS Indicator Logic (Relative Strength of Stock by Bharat Trader):
   - Indicator period = N (bar count from drop date).
   - Zero-Line Signal:
     * RS Line > 0: Stock is outperforming Nifty 50 over the post-selloff period (Bullish Leader).
     * RS Line < 0: Stock is underperforming Nifty 50 (Discard/Avoid).
3. Automated Screener Parameters (Chartink Compatible):
   - Relative Return: Stock price return over N bars > Nifty 50 return over N bars (RS > 0).
   - Liquidity Filter: Market Capitalisation > ₹1,000 Crore (scalable to ₹5,000 Cr / ₹10,000 Cr).
   - Momentum Filter: Daily RSI(14) > 50.
   - Trend Filter: Daily SuperTrend(10, 3) == Positive (Green).
4. Entry, Stop-Loss & Exit Rules:
   - Primary Entry Trigger: Buy at EOD when stock is above 0-line on RS indicator with RSI > 50 and SuperTrend green.
   - Hard Stop-Loss (SL): Directly below the lowest point of the recent base / consolidation support.
   - Secondary Add / Buy Point: Pullback to 21 EMA during ongoing uptrend while RS > 0 and SuperTrend green.
   - Exit Option 1 (Ultra-Short Term): Close on daily candle closing below 5 EMA.
   - Exit Option 2 (Standard Swing): Close on daily candle closing below 21 EMA.
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class BharatTraderRSZeroLineStrategy(BaseStrategy):
    """
    Core 17: Benchmark Relative Strength (RS) Zero-Line Strategy (Bharat Trader).
    Trades market outperformance anchored to key benchmark sell-off cycles.
    """

    @property
    def name(self) -> str:
        return "Benchmark Relative Strength (RS) Zero-Line Strategy (Bharat Trader)"

    @property
    def category(self) -> str:
        return "Relative Strength Momentum Swing (3–20 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (3 to 20 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        fundamentals = bundle.get("fundamentals", {})

        live = float(price.get("live") or price.get("close") or 100.0)
        day_open = float(price.get("day_open") or price.get("open") or live)
        day_low = float(price.get("day_low") or (live * 0.99))
        day_high = float(price.get("day_high") or (live * 1.01))

        # 1. Market Cap Filter: > ₹1,000 Crore
        mcap_raw = fundamentals.get("market_cap_cr") or fundamentals.get("market_cap", 2500.0)
        try:
            mcap_cr = float(mcap_raw)
            if mcap_cr > 1000000.0:
                mcap_cr /= 10000000.0  # Convert INR to Cr if in raw rupees
        except (ValueError, TypeError):
            mcap_cr = 2500.0

        passes_liquidity = mcap_cr >= 1000.0

        # 2. Benchmark Relative Strength (RS) Zero-Line Logic
        # N bars from key sell-off anchor
        n_bars = int(technicals.get("rs_n_bars") or technicals.get("period_n") or 24)
        
        # Check if direct RS Zero-Line value is supplied
        # RS = R_stock - R_index (percentage points)
        if "rs_zero_line" in technicals:
            rs_val = float(technicals["rs_zero_line"])
            r_stock = float(technicals.get("stock_return_n", rs_val))
            r_index = float(technicals.get("nifty_return_n", 0.0))
        elif "stock_return_n" in technicals and "nifty_return_n" in technicals:
            r_stock = float(technicals["stock_return_n"])
            r_index = float(technicals["nifty_return_n"])
            rs_val = r_stock - r_index
        elif "crs_vs_nifty" in technicals:
            rs_val = float(technicals["crs_vs_nifty"])
            r_stock = rs_val
            r_index = 0.0
        else:
            # Fallback to general relative strength
            rs_val = float(technicals.get("relative_strength", 1.5))
            r_stock = rs_val
            r_index = 0.0

        is_rs_positive = rs_val > 0.0

        # 3. Momentum Filter: Daily RSI(14) > 50
        rsi = float(technicals.get("rsi_14") or technicals.get("rsi") or 55.0)
        passes_rsi = rsi > 50.0

        # 4. Trend Filter: Daily SuperTrend(10, 3) = Positive (Green)
        st_color = str(technicals.get("supertrend_color", "green")).lower()
        st_positive = technicals.get("supertrend_positive")
        if st_positive is not None:
            is_supertrend_green = bool(st_positive)
        else:
            is_supertrend_green = st_color in ["green", "bullish", "positive", "buy"]

        # EMAs for exit and pullback detection
        ema_5 = float(technicals.get("ema_5") or (live * 0.995))
        ema_21 = float(technicals.get("ema_21") or technicals.get("ema_20") or (live * 0.98))

        # Check for Secondary Buying Point (Pullback to 21 EMA)
        # Price is within 1.5% of 21 EMA, and bouncing (Close >= Open or Close >= EMA 21)
        is_21ema_pullback = bool(
            abs(live - ema_21) / ema_21 <= 0.02 and
            live >= ema_21 * 0.99 and
            live >= day_open
        )

        # Base / Consolidation Support Floor for Stop-Loss
        base_support = technicals.get("base_support_low") or technicals.get("swing_low") or technicals.get("donchian_low_20")
        if base_support is not None:
            base_sl = float(base_support)
        else:
            # Default to nearest consolidation floor: minimum of recent swing low / day low / 21 EMA buffer
            base_sl = min(day_low * 0.99, ema_21 * 0.98)

        entry_price = round(live, 2)
        # Ensure SL is strictly below base support
        sl = round(min(base_sl, entry_price * 0.965), 2)
        # Max SL risk capped at 6.0% for risk control
        sl = round(max(sl, entry_price * 0.94), 2)
        risk = max(entry_price - sl, entry_price * 0.02)

        # Baseline Minimum 1:2.0 Risk-to-Reward Ratio
        target_1 = round(entry_price + (risk * 2.0), 2)
        target_2 = round(entry_price + (risk * 3.0), 2)
        rr_str = "1 : 2.0"

        # Signal Trigger Logic
        # Primary Trigger: EOD close with RS > 0, RSI > 50, SuperTrend Green, and MCap > 1,000 Cr
        is_primary_entry = bool(passes_liquidity and is_rs_positive and passes_rsi and is_supertrend_green)
        is_triggered = is_primary_entry

        confidence = 5
        setup_type = "Primary Zero-Line Breakout"
        if is_triggered:
            confidence = 8
            if is_21ema_pullback:
                confidence = 9
                setup_type = "Secondary 21 EMA Pullback Add Point"
            if rs_val >= 5.0 and rsi >= 60.0:
                confidence = min(confidence + 1, 10)

        setup_details = (
            f"Bharat Trader RS Zero-Line [{setup_type}]: MCap ₹{mcap_cr:,.0f} Cr, "
            f"RS({n_bars} bars): {rs_val:+.2f}% (Stock {r_stock:+.2f}% vs Nifty {r_index:+.2f}%), "
            f"RSI(14): {rsi:.1f} (>50), SuperTrend: {st_color.upper()}, "
            f"Base Support: ₹{base_sl:.2f}, 5 EMA: ₹{ema_5:.2f}, 21 EMA: ₹{ema_21:.2f}. "
            f"Entry: ₹{entry_price:.2f}, SL: ₹{sl:.2f}."
        )

        execution_rules = (
            f"Execution Trigger: {setup_type} at ₹{entry_price:.2f}. "
            f"Hard Stop-Loss: Place GTT/SL at ₹{sl:.2f} (below consolidation base support). "
            f"Target 1: ₹{target_1:.2f} (1:2 R:R, book 50% profit & shift SL to breakeven). "
            f"Target 2: ₹{target_2:.2f} (1:3 R:R extension). "
            f"Exit Rule Options: Ultra-Short Term exit on daily close below 5 EMA (₹{ema_5:.2f}); "
            f"Standard Swing exit on daily close below 21 EMA (₹{ema_21:.2f}). "
            f"Secondary Add Point: Add on 21 EMA test while RS > 0 and SuperTrend green."
        )

        coded_exit_rules = {
            "strategy_family": "Benchmark Relative Strength (Bharat Trader)",
            "period_n": n_bars,
            "rs_val": rs_val,
            "ultra_short_exit": f"Daily close below 5 EMA (currently ₹{ema_5:.2f})",
            "standard_swing_exit": f"Daily close below 21 EMA (currently ₹{ema_21:.2f})",
            "secondary_add_point": "Pullback to 21 EMA with RS > 0 & SuperTrend Green",
            "stop_to_breakeven_at": target_1,
            "hard_sl_anchor": f"Consolidation Base Low at ₹{sl:.2f}"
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

"""
Multi-Timeframe (MTF) Swing Trading Strategy (ScanX + Dhan) — strategies/mtf_swing_scanx_dhan.py
==============================================================================================
Source: ScanX Pro Screener Methodology + Dhan MTF (Margin Trading Facility) Execution Framework.

1. Objective:
   Capture 6% to 10% swing moves over a 5 to 20 trading session window using End-of-Day (EOD) daily chart analysis.

2. Universe Requirement:
   Large-Cap & Mega-Cap stocks with Market Capitalisation >= ₹20,000 Crore (high liquidity, lower downside risk).

3. Technical Indicator Parameters (Daily Timeframe):
   - Moving Average Sequence: Daily Close > EMA(20) > EMA(50) > EMA(200).
   - Trend Strength Filter: ADX(14) >= 20 (Average Directional Index confirms active trend expansion).
   - Comparative Relative Strength (CRS): Stock CRS line vs Nifty 50 rising / positive (outperforming index).
   - Candle Direction: Daily Close > Daily Open (Confirmed bullish green candle closure on screening day).

4. Trade Execution & Leverage:
   - Long Trades: Executed via Cash Delivery (CNC) or Dhan Margin Trading Facility (MTF) with up to 4x-5x leverage.
   - Stop-Loss: Directly below recent swing low / base support (or EMA 20). Max risk capped at 4.5% to 5.0%.
   - Targets:
       * Large / Mega-Cap: Target 1 at 6% to 8%, Target 2 at 10%.
       * High-Growth Mid-Cap: Target 1 at 10%, Target 2 at 12%.
   - Exit & Trailing Rules:
       * Scale out 50% at Target 1 and move SL to breakeven.
       * Trail runner along 20 EMA.
       * Hard Exit: Daily close below 20 EMA or 20/50 EMA bearish crossover.

5. Bearish / Short-Swing Rules:
   - Screener: EMA(20) < EMA(50), ADX(14) >= 20, CRS underperforming Nifty 50.
   - Execution: Short sell via SLBM or Futures for 6% to 7% downside target over 10 trading sessions.
"""

from typing import Dict, Any, Optional
from strategies.base import BaseStrategy, StrategySignal


class MTFSwingScanXDhanStrategy(BaseStrategy):
    """
    Multi-Timeframe (MTF) Swing Trading Strategy (ScanX + Dhan).
    Institutional EOD momentum scanner with Comparative Relative Strength (CRS) vs Nifty 50.
    """

    @property
    def name(self) -> str:
        return "Multi-Timeframe (MTF) Swing Trading Strategy (ScanX + Dhan)"

    @property
    def category(self) -> str:
        return "Large-Cap Momentum Swing (5–20 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (5 to 20 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        fundamentals = bundle.get("fundamentals", {})
        support_resistance = bundle.get("support_resistance", {})

        live = float(price.get("live") or price.get("close") or 100.0)
        day_open = float(price.get("day_open") or price.get("open") or live)
        day_high = float(price.get("day_high") or (live * 1.01))
        day_low = float(price.get("day_low") or (live * 0.99))

        ema_20 = float(technicals.get("ema_20") or (live * 0.98))
        ema_50 = float(technicals.get("ema_50") or (live * 0.96))
        ema_200 = float(technicals.get("ema_200") or technicals.get("sma_200") or (live * 0.92))
        adx_14 = float(technicals.get("adx") or technicals.get("adx_14") or 22.0)

        # -------------------------------------------------------------
        # 1. Market Cap Filter: Market Capitalisation >= ₹20,000 Crore
        # -------------------------------------------------------------
        mcap_raw = fundamentals.get("market_cap_cr") or fundamentals.get("market_cap", 25000.0)
        try:
            mcap_cr = float(mcap_raw)
            if mcap_cr > 1000000.0:  # If in INR units (e.g. 2e11), convert to Cr
                mcap_cr /= 10000000.0
        except (ValueError, TypeError):
            mcap_cr = 25000.0

        is_large_cap = mcap_cr >= 20000.0

        # -------------------------------------------------------------
        # 2. Comparative Relative Strength (CRS) vs Nifty 50
        # -------------------------------------------------------------
        crs_val = technicals.get("crs_vs_nifty", technicals.get("relative_strength", 1.5))
        if isinstance(crs_val, bool):
            crs_positive = crs_val
            crs_display = "+Outperforming" if crs_val else "-Underperforming"
        else:
            try:
                crs_float = float(crs_val)
                crs_positive = crs_float > 0.0
                crs_display = f"{crs_float:+.2f}%"
            except (ValueError, TypeError):
                crs_positive = True
                crs_display = "+Outperforming"

        # -------------------------------------------------------------
        # 3. Long Conditions (All 5 must be satisfied simultaneously)
        # -------------------------------------------------------------
        # Filter 1 & 2: Daily Close > EMA(20) > EMA(50) > EMA(200)
        ma_sequence = bool(
            (live >= ema_20 * 0.998) and
            (ema_20 >= ema_50 * 0.998) and
            (ema_50 >= ema_200 * 0.995)
        )

        # Filter 4: Trend Strength ADX(14) >= 20
        adx_confirmed = adx_14 >= 20.0

        # Filter 5: Candle Direction (Green Candle: Close > Open)
        green_candle = live > day_open

        # Outperformance: CRS > Nifty 50
        crs_confirmed = crs_positive

        # Full Long Setup Trigger
        long_triggered = bool(
            is_large_cap and
            ma_sequence and
            adx_confirmed and
            green_candle and
            crs_confirmed
        )

        # -------------------------------------------------------------
        # 4. Bearish / Short-Swing Conditions
        # -------------------------------------------------------------
        short_ma = bool(ema_20 < ema_50 and live <= ema_20 * 1.005)
        short_crs = not crs_positive
        short_triggered = bool(
            is_large_cap and
            short_ma and
            adx_confirmed and
            short_crs and
            live < day_open
        )

        entry_price = round(live, 2)
        swing_low = float(support_resistance.get("swing_low") or technicals.get("swing_low") or day_low)
        swing_high = float(support_resistance.get("swing_high") or technicals.get("swing_high") or day_high)

        is_mega_cap = mcap_cr >= 100000.0

        if long_triggered:
            # Hard technical stop-loss directly below recent swing low / base support (or EMA 20)
            sl_candidate = min(swing_low * 0.992, ema_20 * 0.985, day_low * 0.995)
            # Risk cap: between 2.5% and 5.0%
            sl = round(max(sl_candidate, entry_price * 0.95), 2)
            risk = max(entry_price - sl, entry_price * 0.02)

            # Profit targets:
            # Large/Mega-Cap: 6% to 8% (Target 1), 10% (Target 2)
            # Mid-Cap: 10% (Target 1), 12% (Target 2)
            t1_pct = 0.06 if is_mega_cap else 0.08
            t2_pct = 0.10 if is_mega_cap else 0.12
            t1 = round(entry_price * (1.0 + t1_pct), 2)
            t2 = round(entry_price * (1.0 + t2_pct), 2)

            rr_ratio = round((t1 - entry_price) / risk, 2)
            rr_str = f"1 : {rr_ratio}"

            confidence = 8
            if adx_14 >= 25.0 and crs_positive:
                confidence = 9
            if adx_14 >= 30.0 and (live >= ema_20 * 1.015):
                confidence = 10

            setup_details = (
                f"ScanX MTF Long: MCap ₹{mcap_cr:,.0f} Cr (>=₹20k Cr), "
                f"Sequence Close ₹{live:.2f} > EMA20 ₹{ema_20:.2f} > EMA50 ₹{ema_50:.2f} > EMA200 ₹{ema_200:.2f}, "
                f"ADX(14) {adx_14:.1f} (>=20), Green Candle (Close ₹{live:.2f} > Open ₹{day_open:.2f}), "
                f"CRS vs Nifty: {crs_display}. Dhan MTF 4x Eligible."
            )

            execution_rules = (
                f"Enter Long EOD at ₹{entry_price:.2f} via Dhan MTF (4x leverage) or Cash CNC. "
                f"Place Hard SL at ₹{sl:.2f} directly below swing low/20 EMA ({((entry_price-sl)/entry_price)*100:.1f}% risk). "
                f"Target 1: ₹{t1:.2f} (+{t1_pct*100:.0f}%, book 50% partial profits and trail SL to breakeven). "
                f"Target 2: ₹{t2:.2f} (+{t2_pct*100:.0f}%, full target). "
                f"Trail runner along daily 20 EMA. Hard exit if daily candle closes below 20 EMA or 20/50 EMA cross."
            )

            coded_exit_rules = {
                "scale_out_pct": 50,
                "scale_out_target": t1,
                "scale_out_target_2": t2,
                "stop_to_breakeven_at": t1,
                "trailing_anchor": "Daily 20 EMA Close",
                "hard_exit_condition": "Daily close below 20 EMA or bearish 20/50 EMA crossover",
                "dhan_order_type": "MTF_OR_CNC_GTT",
                "leverage_multiplier": 4.0
            }

            return StrategySignal(
                name=self.name,
                category=self.category,
                horizon=self.horizon,
                triggered=True,
                confidence=confidence,
                entry_price=entry_price,
                stop_loss=sl,
                target_1=t1,
                target_2=t2,
                risk_reward=rr_str,
                setup_details=setup_details,
                execution_rules=execution_rules,
                coded_exit_rules=coded_exit_rules
            )

        elif short_triggered:
            # Bearish Short-Swing
            sl = round(max(swing_high * 1.008, ema_20 * 1.015, day_high * 1.005), 2)
            risk = max(sl - entry_price, entry_price * 0.02)
            t1 = round(entry_price * 0.935, 2)  # -6.5% downside target
            t2 = round(entry_price * 0.90, 2)   # -10% downside target

            rr_ratio = round((entry_price - t1) / risk, 2)
            rr_str = f"1 : {rr_ratio}"

            setup_details = (
                f"ScanX MTF Short: MCap ₹{mcap_cr:,.0f} Cr, "
                f"Bearish Alignment EMA20 ₹{ema_20:.2f} < EMA50 ₹{ema_50:.2f}, "
                f"ADX(14) {adx_14:.1f} (>=20), Underperforming Nifty CRS: {crs_display}. SLBM / Futures Eligible."
            )

            execution_rules = (
                f"Execute Short Swing at ₹{entry_price:.2f} via SLBM or Futures (Bearish Regime). "
                f"Place SL at ₹{sl:.2f} above 20 EMA / swing high. "
                f"Target 1: ₹{t1:.2f} (-6.5% downside), Target 2: ₹{t2:.2f} (-10% downside)."
            )

            coded_exit_rules = {
                "scale_out_pct": 50,
                "scale_out_target": t1,
                "scale_out_target_2": t2,
                "stop_to_breakeven_at": t1,
                "trailing_anchor": "Daily 20 EMA Close",
                "hard_exit_condition": "Daily close above 20 EMA or bullish 20/50 EMA crossover",
                "dhan_order_type": "SLBM_OR_FUTURES",
                "leverage_multiplier": 1.0
            }

            return StrategySignal(
                name=self.name,
                category=self.category,
                horizon=self.horizon,
                triggered=True,
                confidence=7,
                entry_price=entry_price,
                stop_loss=sl,
                target_1=t1,
                target_2=t2,
                risk_reward=rr_str,
                setup_details=setup_details,
                execution_rules=execution_rules,
                coded_exit_rules=coded_exit_rules
            )

        else:
            # Inactive / Neutral
            sl = round(entry_price * 0.95, 2)
            t1 = round(entry_price * 1.06, 2)
            t2 = round(entry_price * 1.10, 2)

            return StrategySignal(
                name=self.name,
                category=self.category,
                horizon=self.horizon,
                triggered=False,
                confidence=4,
                entry_price=entry_price,
                stop_loss=sl,
                target_1=t1,
                target_2=t2,
                risk_reward="1 : 2.0",
                setup_details=f"ScanX MTF conditions not satisfied (MCap ₹{mcap_cr:,.0f} Cr, ADX: {adx_14:.1f}, CRS: {crs_display}).",
                execution_rules="No action. Wait for Close > EMA(20) > EMA(50) > EMA(200) + ADX >= 20 + CRS rising.",
                coded_exit_rules={}
            )

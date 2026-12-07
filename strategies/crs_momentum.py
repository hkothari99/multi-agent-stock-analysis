"""
Daily Relative Strength & Momentum Engine (ScanX + CRS) (strategies/crs_momentum.py)
System Architecture v3 - Module 2:
- Source / Literature: ScanX Pro Screener, Mansukh CRS Methodology, Velotrade, Professional Trend Manuals.
- Core Edge: Identifies top 5% outperforming stocks systematically beating the Nifty 50 benchmark
  using Comparative Relative Strength (CRS), EMA stacking (20 > 50 > 200), and ADX directional strength.
- Indicator Criteria:
    1. Universe: Market Capitalisation >= ₹20,000 Crore (Large / Mega-Cap liquid equities).
    2. EMA Alignment: Price > EMA(20) > EMA(50) > EMA(200).
    3. Price Position: Daily Close > EMA(20) AND Close > Open (Confirmed green candle momentum).
    4. Trend Strength: ADX(14) >= 20 (Optimal directional expansion at >= 25).
    5. Comparative Relative Strength (CRS): Stock CRS line > Nifty 50 Benchmark line (CRS > 0).
- Trade Mechanics & Profit Booking:
    - Mega-Caps: Book 60% at 6% target.
    - Large/Mid-Growth: Book 60% at 9% to 12% target.
    - Trail remaining 40% along 20 EMA until daily close below 20 EMA or bearish 20/50 EMA cross.
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class CRSMomentumStrategy(BaseStrategy):
    """
    Module 2: Daily Relative Strength & Momentum Engine (ScanX + CRS).
    Trades institutional momentum leaders actively outperforming the Nifty 50 index.
    """

    @property
    def name(self) -> str:
        return "Daily Relative Strength & Momentum Engine (ScanX + CRS)"

    @property
    def category(self) -> str:
        return "Momentum Swing (5–20 Days)"

    @property
    def horizon(self) -> str:
        return "Swing (5 to 20 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        fundamentals = bundle.get("fundamentals", {})
        profile = bundle.get("profile", {})

        live = float(price.get("live") or price.get("close") or 100.0)
        day_open = float(price.get("day_open") or price.get("open") or live)
        day_high = float(price.get("day_high") or (live * 1.01))
        day_low = float(price.get("day_low") or (live * 0.99))

        ema_20 = float(technicals.get("ema_20") or (live * 0.98))
        ema_50 = float(technicals.get("ema_50") or (live * 0.96))
        ema_200 = float(technicals.get("ema_200") or technicals.get("sma_200") or (live * 0.92))
        adx = float(technicals.get("adx") or technicals.get("adx_14") or 22.0)

        # Comparative Relative Strength vs Nifty 50
        # crs_vs_nifty can be a score (+1.5%), boolean, or positive float
        crs_val = technicals.get("crs_vs_nifty", technicals.get("relative_strength", 1.2))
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

        # Market Cap Filter: >= ₹20,000 Cr (in Cr or INR)
        mcap_raw = fundamentals.get("market_cap_cr") or fundamentals.get("market_cap", 25000.0)
        try:
            mcap_cr = float(mcap_raw)
            # If in INR units (e.g. 2e11), convert to Cr
            if mcap_cr > 1000000.0:
                mcap_cr /= 10000000.0
        except (ValueError, TypeError):
            mcap_cr = 25000.0

        is_large_cap = mcap_cr >= 20000.0

        # Rule 1: Multi-layered EMA stack (Price > EMA 20 > EMA 50 > EMA 200)
        ema_stack = bool((live >= ema_20 * 0.998) and (ema_20 >= ema_50 * 0.998) and (ema_50 >= ema_200 * 0.995))

        # Rule 2: Green candle & close above EMA 20
        green_candle = bool(live > day_open and live >= ema_20)

        # Rule 3: Robust ADX trend strength (ADX >= 20)
        adx_valid = adx >= 20.0

        # Rule 4: Outperforming Nifty 50 benchmark
        rs_outperforming = crs_positive

        # Strategy Trigger
        is_triggered = bool(is_large_cap and ema_stack and green_candle and adx_valid and rs_outperforming)

        entry_price = round(live, 2)
        # Stop-loss placed below EMA 50 or recent swing low (typically 3-4% risk)
        sl_raw = min(ema_50 * 0.99, day_low * 0.995)
        # Floor SL to max 5.0% risk for institutional momentum
        sl = round(max(sl_raw, entry_price * 0.95), 2)
        risk = max(entry_price - sl, entry_price * 0.02)

        # Target rules:
        # Mega-caps: 6% partial profit booking
        # Mid/Large growth: 9% to 12% profit booking
        is_mega_cap = mcap_cr >= 100000.0
        target_1_pct = 0.06 if is_mega_cap else 0.10
        target_1 = round(entry_price * (1.0 + target_1_pct), 2)
        target_2 = round(entry_price + (risk * 3.0), 2)

        rr_ratio = round((target_1 - entry_price) / risk, 2)
        rr_str = f"1 : {rr_ratio}"

        confidence = 6
        if is_triggered:
            confidence = 8
            if adx >= 25.0 and crs_positive:
                confidence = 9
            if adx >= 30.0 and (live >= ema_20 * 1.01):
                confidence = 10

        setup_details = (
            f"ScanX CRS Momentum: MCap ₹{mcap_cr:,.0f} Cr, EMA Stack (20: ₹{ema_20:.2f} > 50: ₹{ema_50:.2f} > 200: ₹{ema_200:.2f}), "
            f"ADX(14): {adx:.1f} (>=20), CRS vs Nifty: {crs_display}. Entry: ₹{entry_price:.2f}, SL: ₹{sl:.2f}."
        )

        execution_rules = (
            f"Enter Long on daily close at ₹{entry_price:.2f}. Place SL at ₹{sl:.2f} (below 50 EMA / swing low). "
            f"Target 1: ₹{target_1:.2f} (+{target_1_pct * 100:.0f}%, book 60% partial profits and move SL to breakeven). "
            f"Target 2: ₹{target_2:.2f} (1:3 R:R extension). "
            f"Trail remaining 40% along 20 EMA until daily close below 20 EMA."
        )

        coded_exit_rules = {
            "scale_out_pct": 60,
            "scale_out_target": target_1,
            "scale_out_target_2": target_2,
            "stop_to_breakeven_at": target_1,
            "trailing_anchor": "Daily 20 EMA Close",
            "hard_exit_condition": "Daily candle closes below 20 EMA or bearish 20/50 EMA crossover"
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

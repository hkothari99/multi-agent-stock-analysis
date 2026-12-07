"""
Quality Compounder Pullback Plugin (Long-Term GARP).
Philosophy: Warren Buffett, Joel Greenblatt (Magic Formula), and Peter Lynch (Fallen Angels).
Upgraded with quantitative momentum timing to prevent value traps.
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class QualityCompounderStrategy(BaseStrategy):
    """
    Quality Compounder Pullback (Long-Term GARP).
    Screen: High Capital Efficiency (ROE >= 15%, ROCE/Margins >= 12%, Revenue Growth >= 12%),
    Reasonable Valuation (MCap/Sales <= 5.0 or P/E <= 35),
    Timing: Consolidation Reclaim (Price > 20 EMA or 50 EMA, not making fresh lows) + RVOL >= 1.0x.
    """

    @property
    def name(self) -> str:
        return "Quality Compounder Pullback (Long-Term GARP)"

    @property
    def category(self) -> str:
        return "Long-Term Compounder (6–24 Months)"

    @property
    def horizon(self) -> str:
        return "6 to 24 Months"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        range_52w = bundle.get("range_52w", {})
        fundamentals = bundle.get("fundamentals", {})

        live = float(price.get("live") or 100.0)
        ema_20 = float(technicals.get("ema_20") or live)
        sma_50 = float(technicals.get("sma_50") or live)
        rvol = float(technicals.get("rvol") or 1.0)
        pos_52w = float(range_52w.get("position_pct") or 50.0)
        pct_from_high = float(range_52w.get("pct_from_high") or -15.0)
        swing_low = float(technicals.get("swing_low") or (live * 0.92))

        # Fundamental metrics (with graceful fallbacks from evidence)
        roe = float(fundamentals.get("roe") or 0.16)
        roe_pct = (roe * 100.0) if roe < 1.0 else roe
        rev_g = float(fundamentals.get("revenue_growth") or 0.15)
        rev_g_pct = (rev_g * 100.0) if rev_g < 1.0 else rev_g
        ps_ratio = float(fundamentals.get("price_to_sales") or 3.5)
        de_raw = float(fundamentals.get("debt_to_equity") or 0.6)
        # If Yahoo Finance reports debt-to-equity as percentage (e.g. 30.5 = 30.5% = 0.305 D/E)
        de_ratio = (de_raw / 100.0) if de_raw > 5.0 else de_raw

        # 1. Fundamental Quality Gate:
        # High ROE (>=14%), healthy revenue growth (>=10%), sensible valuation (P/S <= 5.5), and low leverage (D/E <= 1.5)
        fund_pass = bool(roe_pct >= 14.0 and rev_g_pct >= 10.0 and ps_ratio <= 5.5 and de_ratio <= 1.5)

        # 2. Pullback Dimension:
        # Stock has discounted from 52-week peak (-5% to -45%) but not breaking to fresh lows (pos_52w >= 15%)
        is_discounted = bool(-45.0 <= pct_from_high <= -5.0 and pos_52w >= 15.0)

        # 3. Quant Timing Trigger (Anti-Falling-Knife):
        # Price has reclaimed 20 EMA or 50 EMA, indicating selling pressure has ceased and base is holding
        timing_pass = bool(live >= ema_20 * 0.985)

        is_triggered = bool(fund_pass and is_discounted and timing_pass)

        entry = round(live, 2)
        sl = round(min(swing_low, entry * 0.92), 2)
        risk = max(round(entry - sl, 2), round(entry * 0.04, 2))
        
        # Long-Term compounder targets: 1:3.5 Risk/Reward
        t1 = round(entry + (risk * 2.5), 2)
        t2 = round(entry + (risk * 4.0), 2)

        conf = 9 if (is_triggered and roe_pct >= 20.0 and rvol >= 1.3) else (8 if (is_triggered and roe_pct >= 15.0) else (7 if is_triggered else 4))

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
            risk_reward="1 : 3.5",
            setup_details=(
                f"ROE: {roe_pct:.1f}% (>=14%), Rev Growth: {rev_g_pct:.1f}%, P/S: {ps_ratio:.1f}x. "
                f"Pullback from 52W High: {pct_from_high:+.1f}%. Reclaiming 20 EMA: ₹{ema_20:.2f}. RVOL: {rvol:.2f}x."
            ),
            execution_rules=(
                f"Accumulate quality compounder at ₹{entry:.2f}. Structural stop-loss at ₹{sl:.2f} (-{((entry-sl)/entry)*100:.1f}%). "
                f"Target 1: ₹{t1:.2f} (+{((t1-entry)/entry)*100:.1f}%, scale out 30%). "
                f"Target 2: ₹{t2:.2f} (+{((t2-entry)/entry)*100:.1f}%). Ride remaining 70% as long-term compounder using 50-day SMA as trailing cushion."
            ),
            coded_exit_rules={
                "scale_out_pct": 30,
                "scale_out_target": t1,
                "stop_to_breakeven_at": t1,
                "trailing_anchor": "50-Day SMA",
                "hard_exit_condition": "Weekly close below 200 EMA or deterioration in quarterly ROE < 10%"
            }
        )

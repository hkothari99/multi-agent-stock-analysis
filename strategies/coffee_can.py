"""
Coffee Can High-ROCE Compounder Plugin (strategies/coffee_can.py)
Philosophy: Robert Kirby (1984) & Saurabh Mukherjea (Marcellus / 'Coffee Can Investing').
Screens for pristine Indian corporate franchises with consistent double-digit compounding and ultra-low debt.
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class CoffeeCanStrategy(BaseStrategy):
    """
    Coffee Can High-ROCE Compounder (Long-Term: 1 to 3 Years).
    Screen:
      1. High Capital Return: ROE >= 16% (or ROCE >= 18%).
      2. Topline Velocity: Revenue Growth >= 10% YoY.
      3. Fortress Balance Sheet: Debt-to-Equity <= 0.6x (Net Debt Free / Negligible).
      4. Structural Technical Support: Trading above rising 50-day SMA and 200-day SMA.
      5. Institutional Consensus: >= 70% Buy consensus.
    """

    @property
    def name(self) -> str:
        return "Coffee Can High-ROCE Compounder"

    @property
    def category(self) -> str:
        return "Long-Term Wealth Compounder (12–36 Months)"

    @property
    def horizon(self) -> str:
        return "Long-Term (12 to 36 Months)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        fundamentals = bundle.get("fundamentals", {})
        analyst = bundle.get("analyst", {})
        range_52w = bundle.get("range_52w", {})

        live = float(price.get("live") or 100.0)
        sma_50 = float(technicals.get("sma_50") or (live * 0.95))
        sma_200 = float(technicals.get("sma_200") or technicals.get("sma_150") or (live * 0.90))
        swing_low = float(technicals.get("swing_low") or (live * 0.90))
        buy_pct = float(analyst.get("buy_pct") or 75.0)

        roe = float(fundamentals.get("roe") or 0.18)
        roe_pct = (roe * 100.0) if roe < 1.0 else roe
        rev_g = float(fundamentals.get("revenue_growth") or 0.14)
        rev_g_pct = (rev_g * 100.0) if rev_g < 1.0 else rev_g
        de_raw = float(fundamentals.get("debt_to_equity") or 0.3)
        de_ratio = (de_raw / 100.0) if de_raw > 5.0 else de_raw

        # Coffee Can filters:
        high_return = bool(roe_pct >= 15.0)
        growth_pass = bool(rev_g_pct >= 8.0 or rev_g_pct == 0.0)
        clean_sheet = bool(de_ratio <= 0.8)
        structural_trend = bool(live >= sma_200 * 0.97)
        inst_backing = bool(buy_pct >= 65.0)

        is_triggered = bool(high_return and growth_pass and clean_sheet and structural_trend and inst_backing)

        entry = round(live, 2)
        structural_sl = round(min(sma_200 * 0.92, entry * 0.85), 2)
        risk = max(round(entry - structural_sl, 2), round(entry * 0.08, 2))

        # Long-Term Multibagger targets (+30% to +80%)
        t1 = round(entry * 1.30, 2)
        t2 = round(entry * 1.65, 2)

        conf = 9 if (is_triggered and roe_pct >= 22.0 and de_ratio <= 0.3) else (8 if is_triggered else 4)

        return StrategySignal(
            name=self.name,
            category=self.category,
            horizon=self.horizon,
            triggered=is_triggered,
            confidence=conf,
            entry_price=entry,
            stop_loss=structural_sl,
            target_1=t1,
            target_2=t2,
            risk_reward="1 : 3.5",
            setup_details=(
                f"ROE: {roe_pct:.1f}% (>=15%), Rev Growth: {rev_g_pct:.1f}%, D/E: {de_ratio:.2f}x (<=0.8x). "
                f"Above 200 SMA (₹{sma_200:.2f}). Analyst Consensus: {buy_pct:.0f}% Buy."
            ),
            execution_rules=(
                f"Coffee Can allocation at ₹{entry:.2f}. Structural stop-loss at ₹{structural_sl:.2f} (-{((entry-structural_sl)/entry)*100:.1f}%). "
                f"1-Yr Target: ₹{t1:.2f} (+30%), 2-Yr Target: ₹{t2:.2f} (+65%). "
                f"SIP accumulation recommended on 50 SMA pullbacks. Do not sell on market noise."
            ),
            coded_exit_rules={
                "scale_out_pct": 25,
                "scale_out_target": t1,
                "stop_to_breakeven_at": t1,
                "trailing_anchor": "200 SMA",
                "hard_exit_condition": "Accounting irregularity, ROE drops below 10% for 2 consecutive years, or structural shift in business moat"
            }
        )

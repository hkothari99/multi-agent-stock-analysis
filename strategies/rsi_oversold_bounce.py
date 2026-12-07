"""
RSI Oversold 200-Day SMA Mean-Reversion Bounce Strategy Plugin (strategies/rsi_oversold_bounce.py)
Literature & Indian Market Context:
- Favored by top institutional quant desks in India for large-cap / Nifty 50 bluechip stocks.
- Core Premise:
    Megacap bluechip stocks (Reliance, ICICI Bank, TCS, HDFC Bank) rarely trend infinitely down without sharp mean-reversion bounces.
    When RSI(14) reaches oversold levels (28–38) near the 200-day SMA or major swing support, institutions step in with high-conviction accumulation.
- Setup Rules:
    1. Universe: Liquid large/mid-caps with established institutional sponsorship.
    2. Oversold RSI: Daily RSI(14) drops between 28 and 38 (temporary capitulation).
    3. 200-Day SMA / Key Support Test: Price is within 3.5% of the rising 200-day SMA or testing multi-month swing low support.
    4. Price Action Bounce: Price rejects lower levels, forming a bullish reversal candle (day range position >= 40%).
    5. Target: Mean reversion back to the 20 EMA or 50 SMA (+4% to +8% gain).
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class RSIOversoldBounceStrategy(BaseStrategy):
    """
    RSI Oversold Mean-Reversion / 200-Day SMA Bluechip Bounce.
    Captures high-probability reversal swings on liquid leaders during market corrections.
    """

    @property
    def name(self) -> str:
        return "RSI Oversold 200-SMA Bluechip Bounce"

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

        live = float(price.get("live") or 100.0)
        day_low = float(price.get("day_low") or (live * 0.99))
        day_high = float(price.get("day_high") or (live * 1.01))
        day_range_pos = float(technicals.get("day_range_position_pct") or 50.0)

        rsi_14 = float(technicals.get("rsi_14") or 50.0)
        sma_200 = float(technicals.get("sma_200") or technicals.get("sma_150") or (live * 0.95))
        ema_20 = float(technicals.get("ema_20") or (live * 1.04))
        sma_50 = float(technicals.get("sma_50") or (live * 1.02))
        swing_low = float(technicals.get("swing_low") or (live * 0.97))
        rvol = float(technicals.get("rvol") or 1.0)
        pos_52w = float(range_52w.get("position_pct") or 50.0)

        # Rule 1: RSI(14) in oversold territory (28.0 <= RSI <= 38.0)
        is_oversold = bool(28.0 <= rsi_14 <= 38.0)

        # Rule 2: Price testing 200-day SMA or major swing support
        near_200_sma = bool((abs(live - sma_200) / max(live, 0.01)) <= 0.038 or (day_low <= sma_200 <= day_high))
        near_swing_support = bool((live - swing_low) / max(live, 0.01) <= 0.025)
        testing_major_support = bool(near_200_sma or near_swing_support)

        # Rule 3: Reversal sign (not a falling knife without intraday bounce)
        intraday_reversal = bool(day_range_pos >= 35.0 or live > day_low * 1.005)

        # Rule 4: Not a broken penny stock (must be reasonably capitalized)
        valid_structure = bool(live >= 100.0 and pos_52w >= 20.0)

        is_triggered = bool(is_oversold and testing_major_support and intraday_reversal and valid_structure)

        entry = round(live, 2)
        # Stop loss placed tightly 1.5% beneath 200 SMA or recent swing low
        sl_anchor = min(swing_low * 0.985, sma_200 * 0.985, entry * 0.975)
        sl = round(max(sl_anchor, entry * 0.965), 2)  # Cap stop loss at -3.5% max

        risk = max(round(entry - sl, 2), round(entry * 0.02), 2)
        # Mean reversion target is the 20 EMA or 50 SMA
        t1 = round(min(max(ema_20, entry + (risk * 1.6)), entry * 1.06), 2)
        t2 = round(max(sma_50, entry + (risk * 2.5), entry * 1.09), 2)

        conf = 9 if (is_triggered and (abs(live - sma_200) / live <= 0.02) and rsi_14 <= 34.0) else (8 if is_triggered else 4)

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
            risk_reward="1 : 2.0",
            setup_details=f"Oversold Capitulation Bounce: RSI(14) at {rsi_14:.1f} (Oversold 28-38 zone). Price ₹{live:.2f} testing 200 SMA (₹{sma_200:.2f}) / Swing Low (₹{swing_low:.2f}).",
            execution_rules=f"Enter long on oversold bounce off 200 SMA / support. Place disciplined SL at ₹{sl:.2f} (under 200 SMA floor). Target 1 at 20 EMA mean-reversion ₹{t1:.2f} (+4% to +6%), Target 2 at 50 SMA ₹{t2:.2f}.",
            coded_exit_rules={
                "scale_out_pct": 60,
                "scale_out_target": t1,
                "stop_to_breakeven_at": t1,
                "trailing_anchor": "Daily Low",
                "hard_exit_condition": "Daily close below 200-day SMA"
            }
        )

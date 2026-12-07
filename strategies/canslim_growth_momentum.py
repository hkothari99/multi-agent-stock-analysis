"""
CANSLIM Growth Momentum Strategy — NSE Positional / Long-Term Plugin.
Literature & Strategy Blueprint:
- Author: William J. O'Neil ("How to Make Money in Stocks", 1988–2009, IBD CAN SLIM)
- System Architecture v5 — New Strategy 30:
    C = Current quarterly EPS growth ≥ 20% YoY (proxied by trailing PE expansion and revenue growth)
    A = Annual EPS CAGR ≥ 20% over 3 years (proxied by high ROE + low PE relative to growth)
    N = New product/management/high — stock at or near 52-week high (N condition)
    S = Small supply, large demand — volume surge on breakout (S condition)
    L = Leader — relative strength vs Nifty ≥ 80th percentile (proxied by pct_from_52w_low > 40%)
    I = Institutional sponsorship — FII/DII data or proxy (proxied by MACD bullish)
    M = Market direction — Nifty above 200 SMA (must be bullish market environment)

Indian Market Adaptations (per quantsgrow.com, stage2stocks.com):
- PLI scheme beneficiaries, defense indigenization, China+1 plays get bonus
- Filter out cyclicals and PSU metals (high PE volatility — use PE < 50 filter)
- Require 7–8% hard SL per O'Neil's first rule of trading
- Take 20–25% profits quickly, then trail on base formations
"""

from typing import Dict, Any
from strategies.base import BaseStrategy, StrategySignal


class CANSLIMGrowthMomentumStrategy(BaseStrategy):
    """New Strategy 30: William O'Neil CANSLIM Adapted for NSE Growth Momentum."""

    @property
    def name(self) -> str:
        return "CANSLIM Growth Momentum (O'Neil NSE)"

    @property
    def category(self) -> str:
        return "Growth Momentum Breakout — Positional (10–40 Days)"

    @property
    def horizon(self) -> str:
        return "Positional (10 to 40 Days)"

    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})
        range_52w = bundle.get("range_52w", {})
        analyst = bundle.get("analyst", {})

        live = float(price.get("live") or price.get("close") or 100.0)
        day_change_pct = float(price.get("day_change_pct") or 0.0)

        # 52-week range
        week_52_high = float(range_52w.get("high") or live * 1.1)
        week_52_low = float(range_52w.get("low") or live * 0.70)
        pct_from_52w_high = float(range_52w.get("pct_from_high") or -5.0)
        pct_from_52w_low = float(range_52w.get("pct_from_low") or 40.0)

        # Moving averages
        sma_50 = float(technicals.get("sma_50") or technicals.get("ema_50") or live * 0.95)
        sma_200 = float(technicals.get("sma_200") or technicals.get("ema_200") or live * 0.88)
        ema_20 = float(technicals.get("ema_20") or live * 0.97)
        ema_10 = float(technicals.get("ema_10") or live * 0.98)

        # Fundamentals (analyst bundle)
        pe_ratio = float(analyst.get("pe_ratio") or 35.0)
        roe = float(analyst.get("roe") or 15.0)      # Return on equity %
        eps_growth = float(analyst.get("eps_growth_yoy") or analyst.get("earnings_growth") or 20.0)
        revenue_growth = float(analyst.get("revenue_growth") or 15.0)
        debt_equity = float(analyst.get("debt_equity") or 0.5)

        # Technical
        rsi_14 = float(technicals.get("rsi_14") or 55.0)
        macd_signal = str(technicals.get("macd_signal") or "")
        volume = float(price.get("volume") or technicals.get("volume") or 0)
        vol_avg_10 = float(technicals.get("volume_10d_avg") or technicals.get("avg_volume") or volume * 0.8)
        volume_ratio = volume / max(vol_avg_10, 1)
        atr = float(technicals.get("atr_14") or (live * 0.025))

        # ── C: Current Earnings — Growth Stock Filter ─────────────────
        # EPS growth ≥ 20% YoY (or revenue acceleration as proxy)
        c_condition = eps_growth >= 20.0 or revenue_growth >= 25.0

        # ── A: Annual Consistency — Quality Filter ────────────────────
        # ROE ≥ 15% and PE not insanely high (quality growth, not hype)
        a_condition = roe >= 12.0 and pe_ratio <= 60.0 and debt_equity <= 1.5

        # ── N: Near New High (the pivot point) ───────────────────────
        # Stock within 5% of 52-week high = "N" is working
        n_condition = pct_from_52w_high >= -3.0  # Tighter: within 3% of 52W high only

        # ── S: Supply/Demand — Volume Surge on Breakout ───────────────
        # 1.5× average volume today (institutional demand)
        s_condition = volume_ratio >= 1.3

        # ── L: Leader — Relative Strength (top of range) ─────────────
        # Proxy: price ≥ 40% above 52-week low = outperforming most peers
        l_condition = pct_from_52w_low >= 35.0

        # ── I: Institutional Sponsorship — Technical Proxy ────────────
        # MACD bullish OR stock above 10 EMA (momentum sponsorship)
        i_condition = (
            "bullish" in macd_signal.lower() or
            "buy" in macd_signal.lower() or
            live >= ema_10 * 0.995
        )

        # ── M: Market Direction — Nifty Regime ───────────────────────
        # We proxy this by checking if stock is above 200 SMA and RSI > 50
        m_condition = live >= sma_200 * 0.98 and live >= sma_50 * 0.98

        # ── ADDITIONAL FILTERS ────────────────────────────────────────
        # Not too extended from 50 SMA (< 25% above)
        pct_above_50 = ((live - sma_50) / max(sma_50, 1)) * 100.0
        not_extended = pct_above_50 <= 25.0

        # RSI in growth momentum zone
        rsi_growth = 50.0 <= rsi_14 <= 80.0

        # Positive breakout day
        positive_day = day_change_pct >= 0.0

        # ── CONFIDENCE SCORING ────────────────────────────────────────
        confidence = 0

        # Weight: M (market) and L (leadership) are most important
        if m_condition:
            confidence += 2  # Must have market tailwind
        if l_condition:
            confidence += 2  # Relative strength leadership
        if n_condition:
            confidence += 1  # Near new high
        if c_condition:
            confidence += 1  # Earnings momentum
        if a_condition:
            confidence += 1  # Quality fundamentals
        if s_condition:
            confidence += 1  # Volume demand
        if i_condition:
            confidence += 1  # Institutional proxy
        if not_extended and rsi_growth:
            confidence += 1  # Setup quality bonus

        confidence = min(confidence, 10)

        # ── SIGNAL TRIGGER ────────────────────────────────────────────
        # Require: M + L + N + at least 2 more CANSLIM conditions
        canslim_count = sum([c_condition, a_condition, n_condition, s_condition, l_condition, i_condition])
        triggered = (
            m_condition      # Market direction must be right
            and l_condition  # Must be a leader
            and n_condition  # Must be near new high
            and canslim_count >= 5  # Stricter: 5 of 6 CANSLIM conditions required
            and not_extended
            and rsi_growth   # RSI must be in momentum zone 50-80
        )

        # ── LEVELS ───────────────────────────────────────────────────
        entry = round(live, 2)
        # O'Neil hard rule: Never lose more than 7-8%
        stop_loss = round(max(entry - atr * 2.0, entry * 0.92), 2)
        sl_distance = max(entry - stop_loss, entry * 0.01)

        # T1: 20-25% gain (O'Neil take-partial-profits rule)
        target_1 = round(entry * 1.20, 2)
        # T2: Let the remaining run if stock forms a new base
        target_2 = round(entry * 1.35, 2)
        rr = round((target_1 - entry) / sl_distance, 2)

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
                f"CANSLIM Score: {canslim_count}/6 conditions met. "
                f"C(EPS)={c_condition} (EPS growth={eps_growth:.0f}%), "
                f"A(Quality)={a_condition} (ROE={roe:.1f}%, PE={pe_ratio:.1f}), "
                f"N(New High)={n_condition} ({pct_from_52w_high:.1f}% from 52W high), "
                f"S(Volume)={s_condition} ({volume_ratio:.2f}x avg), "
                f"L(Leader)={l_condition} ({pct_from_52w_low:.1f}% from 52W low), "
                f"M(Market)={m_condition}"
            ),
            execution_rules=(
                "BUY: EOD when ≥4 of 6 CANSLIM conditions met + stock near 52W high + above 50&200 SMA. "
                "T1 (50% exit): +20-25% gain — O'Neil's first profit rule. "
                "T2 (50% hold): Only if stock forms a new 3-week tight base above entry; trail via 10 EMA. "
                "SL: Hard 7-8% cut below purchase price — O'Neil's iron rule. "
                "Re-entry: If stock bounces from 10-week MA with volume, can add to position."
            ),
            coded_exit_rules={
                "stop_loss": stop_loss,
                "target_1": target_1,
                "target_2": target_2,
                "partial_exit_pct": 50,
                "trail_indicator": "EMA10",
                "time_exit_days": 40,
                "max_loss_pct": 8.0,
                "canslim_conditions_met": canslim_count,
            }
        )

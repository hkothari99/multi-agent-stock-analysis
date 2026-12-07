"""
Risk Officer Gatekeeper Agent with Absolute Veto Authority.
RULE: The Risk Officer holds unilateral and final veto power.
No recommendation from the Bull panel, Bear panel, or Judge can override a risk rejection.
"""

from typing import Dict, Any, List, Optional
from risk.filters import (
    check_earnings_blackout, check_circuit_band,
    check_sector_concentration, check_data_staleness
)
from risk.hurdles import check_cost_friction_hurdle, check_sebi_overtrading_cap
from risk.sizing import calculate_position_size
from core.logger import get_logger

logger = get_logger("risk_officer")


class RiskOfficer:
    """Independent Institutional Risk Officer & Gatekeeper."""

    def evaluate_verdict(
        self,
        bundle: Dict[str, Any],
        proposed_verdict: str,
        proposed_confidence: int,
        bull_score: int,
        bear_score: int,
        open_positions: Optional[List[Dict[str, Any]]] = None,
        macro_data: Optional[Dict[str, Any]] = None,
        trade_levels: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Executes pre-mortem analysis and applies rigid risk gates.
        If any gate is violated, the trade is unconditionally VETOED.
        """
        open_positions = open_positions or []
        macro_data = macro_data or {}
        symbol = bundle.get("symbol", "")
        sector = bundle.get("sector", "Unknown")
        price = bundle.get("price", {})
        technicals = bundle.get("technicals", {})

        live_p = float(price.get("live") or 100.0)
        day_chg = float(price.get("day_change_pct") or 0.0)
        day_high = float(price.get("day_high") or live_p)
        day_low = float(price.get("day_low") or live_p)
        rvol = float(technicals.get("rvol") or 1.0)
        pos_52w = float(bundle.get("range_52w", {}).get("position_pct") or 50.0)

        # 1. Pre-Mortem Analysis: Top 3 realistic failure modes
        failure_reasons = []
        if rvol < 1.2:
            failure_reasons.append(f"Volume participation is light ({rvol}x avg). Lack of institutional sponsorship.")
        elif day_chg > 5.0:
            failure_reasons.append(f"Stock surged {day_chg:+.2f}% today; high probability of profit booking.")
        else:
            failure_reasons.append("Overhead supply near 52-week swing resistance could stall upward momentum.")

        crude = macro_data.get("crude_oil_usd", 75.0)
        vix = macro_data.get("india_vix", 14.0)
        if crude > 80.0:
            failure_reasons.append(f"Elevated Brent crude (${crude}/bbl) input cost pressure.")
        elif vix > 16.0:
            failure_reasons.append(f"India VIX at {vix} creates wider intraday swings and stop hunt risk.")
        else:
            failure_reasons.append("Broader market sector rotation could trigger temporary pullbacks to 20-day SMA.")

        upside = bundle.get("analyst", {}).get("upside_pct")
        if upside is not None and upside < 5.0:
            failure_reasons.append(f"Consensus analyst upside is narrow ({upside}%); risk/reward is unfavorable.")
        else:
            failure_reasons.append("Unexpected corporate announcements or regulatory scrutiny risk.")

        # 2. Risk Filters Execution
        veto_applied = False
        veto_reason = None
        final_verdict = proposed_verdict
        final_confidence = proposed_confidence

        # Filter A: Earnings Blackout Check
        news_titles = [item.get("title", "") for item in bundle.get("news", {}).get("items", [])]
        is_earnings_blackout, earnings_msg = check_earnings_blackout(symbol, headlines=news_titles)
        if is_earnings_blackout and proposed_verdict == "BUY":
            veto_applied = True
            veto_reason = f"VETO: {earnings_msg}"
            final_verdict = "WATCH"
            final_confidence = min(final_confidence, 5)

        # Filter B: Circuit Band / Liquidity Trap Check
        is_circuit_locked, circuit_msg = check_circuit_band(day_chg, day_high, day_low, live_p)
        if is_circuit_locked and proposed_verdict == "BUY":
            veto_applied = True
            veto_reason = f"VETO: {circuit_msg}"
            final_verdict = "AVOID"
            final_confidence = min(final_confidence, 4)

        # Filter C: Sector Concentration Cap (Max 2 positions/sector)
        is_sector_overload, sector_msg = check_sector_concentration(sector, open_positions, max_per_sector=2)
        if is_sector_overload and proposed_verdict == "BUY":
            veto_applied = True
            veto_reason = f"VETO: {sector_msg}"
            final_verdict = "WATCH"
            final_confidence = min(final_confidence, 6)

        # Filter D: Data Staleness Check
        last_candle_time = bundle.get("data_timestamp")
        is_stale, staleness_min, stale_msg = check_data_staleness(last_candle_time, max_delay_minutes=20)
        if is_stale and proposed_verdict == "BUY":
            veto_applied = True
            veto_reason = f"VETO: {stale_msg}"
            final_verdict = "WATCH"
            final_confidence = min(final_confidence, 5)

        # Filter E: Cost Friction Hurdle Check
        friction_hurdle_violated = False
        friction_hurdle_ratio = 0.0
        if trade_levels and proposed_verdict == "BUY":
            entry_lvl = float(trade_levels.get("entry", live_p))
            sl_lvl = float(trade_levels.get("stop_loss", live_p * 0.96))
            t1_lvl = float(trade_levels.get("target_1", live_p * 1.05))
            sizing = calculate_position_size(entry_lvl, sl_lvl, t1_lvl, capital=5000.0, horizon="swing", symbol=symbol)
            hurdle_violated, f_ratio, f_msg = check_cost_friction_hurdle(sizing)
            friction_hurdle_violated = hurdle_violated
            friction_hurdle_ratio = f_ratio
            if hurdle_violated and not veto_applied:
                veto_applied = True
                veto_reason = f"VETO: {f_msg}"
                final_verdict = "WATCH"
                final_confidence = min(final_confidence, 5)

        # Filter F: Agent Disagreement / Uncertainty
        disagreement = abs(bull_score - bear_score)
        is_high_uncertainty = (bull_score > 60 and bear_score > 40) or (disagreement < 15)
        if is_high_uncertainty and proposed_verdict == "BUY" and not veto_applied:
            veto_applied = True
            veto_reason = "VETO: High disagreement between Bull and Bear panels. Conviction not unanimous."
            final_verdict = "WATCH"
            final_confidence = min(final_confidence, 6)

        # Certification
        if veto_applied:
            certification = f"VETOED BY RISK OFFICER: {veto_reason}"
        elif final_verdict == "BUY":
            certification = f"APPROVED: HIGH CONVICTION ({final_confidence}/10)"
        else:
            certification = "PASSED RISK CHECKS: WATCH / PATIENCE ADVISORY"

        return {
            "veto_applied": veto_applied,
            "veto_reason": veto_reason,
            "original_verdict": proposed_verdict,
            "final_verdict": final_verdict,
            "final_confidence": final_confidence,
            "certification": certification,
            "pre_mortem_failure_modes": failure_reasons[:3],
            "risk_filters": {
                "earnings_blackout": is_earnings_blackout,
                "circuit_locked": is_circuit_locked,
                "sector_overload": is_sector_overload,
                "data_stale": is_stale,
                "cost_friction_violated": friction_hurdle_violated,
                "cost_friction_ratio": friction_hurdle_ratio
            }
        }


# Global risk officer instance
global_risk_officer = RiskOfficer()

"""
Judge Synthesizer Agent.
Combines specialist inputs, determines preliminary verdict, calculates tri-horizon levels,
and checks factual grounding before passing to the Risk Gate.
"""

from typing import Dict, Any, Tuple, List
from scoring import calculate_trade_levels, verify_grounding


class JudgeAgent:
    """Binding arbitrator synthesizing Bull and Bear panel arguments."""

    def arbitrate(
        self,
        evidence: Dict[str, Any],
        bull_score: int,
        bull_reasons: List[str],
        bear_score: int,
        bear_reasons: List[str]
    ) -> Dict[str, Any]:
        range_52w = evidence.get("range_52w", {})
        technicals = evidence.get("technicals", {})
        pos_52w = float(range_52w.get("position_pct") or 50.0)
        rvol = float(technicals.get("rvol") or 1.0)

        net = bull_score - bear_score
        is_leadership = (pos_52w >= 60.0) or (rvol >= 3.0)

        if net >= 25 and is_leadership:
            verdict = "BUY"
        elif net <= -15:
            verdict = "AVOID"
        else:
            verdict = "WATCH"

        winner = "Bull" if bull_score >= bear_score else "Bear"
        raw_conf = round(4 + (net / 15.0))
        conf = max(1, min(10, raw_conf))
        if verdict == "BUY":
            conf = max(7, conf)
        else:
            conf = min(6, conf)

        if verdict == "BUY":
            catalyst = bull_reasons[0] if bull_reasons else "Momentum confirmation"
            rationale = f"Bull panel dominates (+{net} net). Momentum confirmed at {pos_52w}% 52w range with {rvol}x volume."
        elif verdict == "AVOID":
            catalyst = bear_reasons[0] if bear_reasons else "Persistent downtrend"
            rationale = f"Bear case prevails (net {net}). Headwinds and technical breakdowns exceed upside."
        else:
            catalyst = "Awaiting confirmation breakout"
            rationale = f"Balanced signals (net {net}). Risk/reward requires volume expansion before entry."

        levels = calculate_trade_levels(
            evidence.get("price", {}),
            evidence.get("technicals", {}),
            range_52w,
            evidence.get("analyst", {})
        )

        # Grounding check
        texts = [rationale, catalyst] + bull_reasons[:2] + bear_reasons[:2]
        is_grounded, untraced = verify_grounding(evidence, texts)

        return {
            "winner": winner,
            "verdict": verdict,
            "confidence": conf,
            "net": net,
            "bull_score": bull_score,
            "bear_score": bear_score,
            "rationale": rationale,
            "key_catalyst": catalyst,
            "grounded": is_grounded,
            "untraced_figures": untraced,
            "levels": levels
        }

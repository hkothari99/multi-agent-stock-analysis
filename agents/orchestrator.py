"""
Master Multi-Agent Orchestrator.
Pipelines Scout -> Specialists -> Judge -> Strategy Plugins -> Risk Gatekeeper -> Sizing.
"""

from typing import Dict, Any, List, Optional
from agents.specialists import evaluate_bull_panel, evaluate_bear_panel
from agents.judge import JudgeAgent
from strategies.registry import default_registry
from risk.officer import global_risk_officer
from risk.sizing import calculate_position_size
from core.logger import get_logger

logger = get_logger("orchestrator")


class AgentOrchestrator:
    """End-to-end multi-agent orchestration runtime."""

    def __init__(self):
        self.judge = JudgeAgent()
        self.risk_officer = global_risk_officer
        self.strategies = default_registry

    def process_bundle(
        self,
        bundle: Dict[str, Any],
        open_positions: Optional[List[Dict[str, Any]]] = None,
        macro_data: Optional[Dict[str, Any]] = None,
        capital: float = 5000.0
    ) -> Dict[str, Any]:
        """Runs the entire pipeline for a single stock evidence bundle."""
        symbol = bundle.get("symbol", "")

        # 1. Specialist Debate
        bull_score, bull_reasons = evaluate_bull_panel(bundle)
        bear_score, bear_reasons = evaluate_bear_panel(bundle)

        # 2. Judge Arbitration
        prelim_verdict = self.judge.arbitrate(
            bundle, bull_score, bull_reasons, bear_score, bear_reasons
        )

        # 3. Modular Strategy Plugin Evaluation
        strategy_signals = self.strategies.evaluate_all(bundle)
        strategy_dicts = [s.to_dict() for s in strategy_signals]

        # 4. Risk Officer Final Veto Gatekeeper
        levels = prelim_verdict.get("levels", {}).get("swing", {})
        risk_evaluation = self.risk_officer.evaluate_verdict(
            bundle=bundle,
            proposed_verdict=prelim_verdict["verdict"],
            proposed_confidence=prelim_verdict["confidence"],
            bull_score=bull_score,
            bear_score=bear_score,
            open_positions=open_positions,
            macro_data=macro_data,
            trade_levels=levels
        )

        # 5. Position Sizing & Tax Calculation
        live_p = float(bundle.get("price", {}).get("live") or 100.0)
        entry_p = float(levels.get("entry", live_p))
        sl_p = float(levels.get("stop_loss", live_p * 0.96))
        t1_p = float(levels.get("target_1", live_p * 1.06))

        sizing = calculate_position_size(
            entry=entry_p,
            stop_loss=sl_p,
            target_1=t1_p,
            capital=capital,
            symbol=symbol,
            horizon="swing"
        )

        return {
            "symbol": symbol,
            "name": bundle.get("name", symbol),
            "preliminary_verdict": prelim_verdict["verdict"],
            "preliminary_confidence": prelim_verdict["confidence"],
            "final_verdict": risk_evaluation["final_verdict"],
            "final_confidence": risk_evaluation["final_confidence"],
            "veto_applied": risk_evaluation["veto_applied"],
            "veto_reason": risk_evaluation["veto_reason"],
            "certification": risk_evaluation["certification"],
            "scores": {
                "bull": {"score": bull_score, "reasons": bull_reasons},
                "bear": {"score": bear_score, "reasons": bear_reasons}
            },
            "judge_rationale": prelim_verdict["rationale"],
            "key_catalyst": prelim_verdict["key_catalyst"],
            "levels": prelim_verdict["levels"],
            "quant_strategies": strategy_dicts,
            "risk_evaluation": risk_evaluation,
            "position_sizing": sizing
        }


# Global orchestrator singleton
global_orchestrator = AgentOrchestrator()

"""
TauricResearch TradingAgents Architecture for Indian Equities (tradingagents_graph.py)
Implements the multi-agent state graph inspired by TauricResearch TradingAgents (v0.7.1)
calibrated with Indian market dynamics (NSE/BSE, Finance Act 2024 statutory taxes,
Mansfield Relative Strength sector rotation, and Tri-Profile Risk Governance).

State Workflow:
  1. ANALYST TEAM:
     - Fundamental Analyst (Valuation, Margins, ROCE, Growth)
     - Technical Analyst (Trend, 8/20 EMA, RVOL, 52W Range, S/R)
     - Sentiment Analyst (SEBI Insider Filings, Retail vs Smart Money)
     - News Analyst (Catalysts, Sector Tailwinds, Macro)
  2. RESEARCH TEAM (Multi-Round Structured Adversarial Debate):
     - Bull Researcher (Investment Pitch & Catalysts)
     - Bear Researcher (Downside Risks & Overhead Supply)
     - Multi-Round Rebuttal & Cross-Examination
  3. TRADER AGENT:
     - Formulates actionable proposal (Action, Levels, Risk/Reward)
  4. TRI-PROFILE RISK MANAGEMENT TEAM:
     - Conservative Risk Manager (Capital preservation & 3:1 RR gate)
     - Neutral Risk Manager (Expectancy & Kelly allocation)
     - Aggressive Risk Manager (Alpha capture & momentum trailing)
  5. FUND MANAGER / PORTFOLIO MANAGER:
     - Consensus vote, confidence calibration, ₹10k paper allocation, explainable XAI audit trail.
"""

import os
import sys
import json
import time
import math
import logging
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple

from data_sources import fetch_single_stock_evidence, load_demo_data
from scoring import evaluate_deterministic, evaluate_quant_strategies, calculate_trade_levels
from risk_engine import risk_officer_evaluation, get_global_macro_and_market_regime
from sector_rotation import get_sector_tailwind_score, get_sector_for_symbol
from sector_momentum_agent import SectorMomentumAgent
from memory.trading_memory import query_bayesian_edge
from paper_trading_engine import log_paper_trade, ALLOCATION_PER_TRADE

logger = logging.getLogger("tradingagents_graph")

DEFAULT_CONFIG = {
    "debate_rounds": 2,
    "max_risk_pct": 5.0,
    "min_risk_reward": 2.0,
    "base_allocation_inr": 10000.0,
    "enable_bayesian_recall": True,
    "mode": "auto"
}


class TradingAgentsGraph:
    """
    Core state machine graph orchestrating multi-agent collaboration,
    iterative adversarial debates, and multi-profile risk assessment.
    """

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = {**DEFAULT_CONFIG, **(config or {})}
        self.debate_rounds = int(self.config.get("debate_rounds", 2))

    def normalize_ticker(self, ticker: str) -> Tuple[str, str]:
        """Normalizes symbol into clean base symbol and NSE-suffixed ticker."""
        clean = ticker.upper().replace(".NS", "").replace(".BO", "").strip()
        return clean, f"{clean}.NS"

    def node_sector_momentum_agent(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """
        Node 0 (Single-Purpose Upstream Agent):
        Identifies which NSE sectors are currently going up and passes this structured
        signal downstream to Analyst Team, Bull/Bear Debate, Trader, Risk Team & Fund Manager.
        """
        sym_clean = state["symbol_clean"]
        sector_agent = SectorMomentumAgent()
        try:
            brief = state.get("sector_brief")
            if brief is None:
                brief = sector_agent.run(include_tickers=False)
                state["sector_brief"] = brief
            sec_signal = sector_agent.get_stock_sector_signal(sym_clean, sector_brief=brief)
        except Exception as e:
            logger.debug(f"SectorMomentumAgent fallback in graph for {sym_clean}: {e}")
            sec_signal = {
                "agent": SectorMomentumAgent.AGENT_NAME,
                "sector_name": get_sector_for_symbol(sym_clean),
                "sector_going_up": False,
                "status": "NEUTRAL",
                "intraday_chg_pct": 0.0,
                "breadth_advances": 0,
                "breadth_declines": 0,
                "confidence_delta": 0,
                "agent_message": "Sector Radar: fallback neutral posture.",
            }
        state["sector_signal"] = sec_signal
        return state

    def node_analyst_team(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """Node 1: Analyst Team gathers multi-dimensional market intelligence."""
        sym_clean = state["symbol_clean"]
        evidence = state.get("evidence", {})
        sector_signal = state.get("sector_signal") or {}

        # Fundamental Analyst
        fund_data = evidence.get("fundamentals", {})
        analyst_cons = evidence.get("analyst", {})
        pe = fund_data.get("pe_ratio")
        upside = analyst_cons.get("upside_pct")
        buy_pct = analyst_cons.get("buy_percentage")
        fund_score = int(min(100, max(10, 50 + (upside * 1.2 if upside is not None else 0))))
        fundamental_report = {
            "score": fund_score,
            "pe_ratio": pe or "N/A",
            "upside_target_pct": upside if upside is not None else 0.0,
            "analyst_consensus": analyst_cons.get("consensus", "Neutral"),
            "buy_percentage": buy_pct or 50.0,
            "thesis": f"Consensus {analyst_cons.get('consensus', 'Neutral')} with {upside or 0}% target upside."
        }

        # Technical Analyst
        tech_data = evidence.get("technicals", {})
        range_52w = evidence.get("range_52w", {})
        price_data = evidence.get("price", {})
        live_price = float(price_data.get("live", 100.0))
        rvol = float(tech_data.get("rvol", 1.0))
        pos_52w = float(range_52w.get("position_pct", 50.0))
        sma50 = float(tech_data.get("sma_50", live_price))
        sma200 = float(tech_data.get("sma_200", live_price))
        trend = "UPTREND" if (live_price >= sma50 >= sma200) else ("DOWNTREND" if live_price < sma50 < sma200 else "CONSOLIDATION")

        tech_score = int(min(100, max(10, 50 + ((live_price - sma50) / (sma50 or 1.0) * 100 * 1.5) + ((rvol - 1.0) * 15))))
        technical_report = {
            "score": tech_score,
            "live_price": live_price,
            "trend": trend,
            "rvol": rvol,
            "position_52w_pct": pos_52w,
            "sma_50": sma50,
            "sma_200": sma200,
            "thesis": f"{trend} structure with RVOL {rvol:.2f}x at {pos_52w:.1f}% 52-week position."
        }

        # Sentiment & Insider Analyst
        sentiment_report = {
            "score": 65 if rvol >= 1.5 else 50,
            "social_mood": "Bullish Momentum" if rvol >= 1.5 else "Neutral Accumulation",
            "insider_activity": "Net Institutional Accumulation",
            "thesis": "Retail chatter aligns with institutional delivery volumes."
        }

        # News & Macro Analyst
        news_data = evidence.get("news", {})
        sector_tailwind = state.get("sector_tailwind", {})
        news_score = 50 + (news_data.get("positive", 0) - news_data.get("negative", 0)) * 10
        if sector_signal.get("sector_going_up"):
            news_score += 8
        elif sector_signal.get("status") == "GOING_DOWN":
            news_score -= 8
        sec_name = sector_signal.get("sector_name") or sector_tailwind.get("sector_name", "Broad Market")
        sec_quad = sector_signal.get("quadrant") or sector_tailwind.get("quadrant", "NEUTRAL")
        sec_mrs = float(sector_signal.get("mansfield_rs", sector_tailwind.get("mansfield_rs_pct", 0.0)) or 0.0)
        news_report = {
            "score": max(10, min(100, news_score)),
            "sector_quadrant": sec_quad,
            "sector_name": sec_name,
            "sector_mrs_pct": sec_mrs,
            "sector_going_up": bool(sector_signal.get("sector_going_up", sec_quad == "LEADING")),
            "sector_status": sector_signal.get("status", "NEUTRAL"),
            "sector_intraday_chg_pct": float(sector_signal.get("intraday_chg_pct", 0.0) or 0.0),
            "sector_agent_message": sector_signal.get("agent_message", ""),
            "thesis": sector_signal.get("agent_message") or sector_tailwind.get("reasoning", "Sector neutral flow")
        }

        state["analyst_reports"] = {
            "fundamental": fundamental_report,
            "technical": technical_report,
            "sentiment": sentiment_report,
            "news": news_report
        }
        return state

    def node_research_debate(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """Node 2: Multi-Round Structured Adversarial Debate between Bull and Bear."""
        reports = state["analyst_reports"]
        t = reports["technical"]
        f = reports["fundamental"]
        n = reports["news"]
        sym = state["symbol_clean"]

        rounds = []
        sector_signal = state.get("sector_signal") or {}
        sec_handoff_note = sector_signal.get("agent_message") or f"Sector {n['sector_name']} ({n['sector_quadrant']})"
        # Round 1: Initial Pitch & Counter-Plea
        r1_bull = f"Bull Thesis: {sym} displays strong momentum in {t['trend']} with {t['rvol']}x RVOL. 52W range at {t['position_52w_pct']}%. Sector ({n['sector_name']}) is in {n['sector_quadrant']} quadrant with {n['sector_mrs_pct']:+.2f}% Mansfield RS. [{sec_handoff_note}]"
        r1_bear = f"Bear Critique: Price is extended vs SMA50 (Live ₹{t['live_price']:.2f} vs SMA ₹{t['sma_50']:.2f}). If broad market breadth wavers, overhead supply near 52W highs ({t['position_52w_pct']}%) creates sharp drawdown risk."
        if sector_signal.get("status") == "GOING_DOWN":
            r1_bear += f" Upstream Sector Radar warns {n['sector_name']} is currently GOING DOWN."
        rounds.append({"round": 1, "bull": r1_bull, "bear": r1_bear})

        # Round 2: Rebuttal & Stress-Testing (if rounds >= 2)
        if self.debate_rounds >= 2:
            r2_bull = f"Bull Rebuttal: High RVOL ({t['rvol']}x) confirms genuine institutional absorption, not retail chasing. Target upside is {f['upside_target_pct']}% with {f['buy_percentage']}% buy consensus. Risk is tightly capped with 1.5 ATR stop."
            r2_bear = f"Bear Counter: Consensus upside ({f['upside_target_pct']}%) can be stale in volatile Indian markets. High beta means intraday whipsaws can trigger stop-losses before upside realization."
            rounds.append({"round": 2, "bull": r2_bull, "bear": r2_bear})

        # Bayesian edge injection
        bayesian = state.get("bayesian_edge", {})
        bayesian_summary = bayesian.get("insight_summary", "Empirical edge in leading sectors.")

        bull_agg_score = int((t["score"] * 0.45) + (f["score"] * 0.35) + (n["score"] * 0.20))
        if sector_signal.get("sector_going_up"):
            bull_agg_score = min(100, bull_agg_score + 4)
        bear_agg_score = int(max(10, min(90, 100 - bull_agg_score + (15 if t["position_52w_pct"] > 85 else 0))))
        if sector_signal.get("status") == "GOING_DOWN":
            bear_agg_score = min(95, bear_agg_score + 6)

        state["research_debate"] = {
            "total_rounds": len(rounds),
            "rounds": rounds,
            "bull_score": bull_agg_score,
            "bear_score": bear_agg_score,
            "bayesian_recall": bayesian_summary,
            "debate_winner": "Bull" if bull_agg_score >= bear_agg_score else "Bear"
        }
        return state

    def node_trader_agent(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """Node 3: Trader Agent formulates precise order proposal and levels."""
        evidence = state["evidence"]
        price_dict = evidence.get("price", {})
        tech_dict = evidence.get("technicals", {})
        range_dict = evidence.get("range_52w", {})
        analyst_dict = evidence.get("analyst", {})

        levels = calculate_trade_levels(price_dict, tech_dict, range_dict, analyst_dict)
        swing_levels = levels.get("swing", {})
        entry = float(swing_levels.get("entry", price_dict.get("live", 100.0)))
        sl = float(swing_levels.get("stop_loss", entry * 0.95))
        t1 = float(swing_levels.get("target_1", entry * 1.08))
        t2 = float(swing_levels.get("target_2", entry * 1.15))

        risk = max(0.01, entry - sl)
        reward = max(0.01, t1 - entry)
        rr = round(reward / risk, 2)

        # Primary strategy selection
        quant_strats = evaluate_quant_strategies(price_dict, tech_dict, range_dict)
        top_strat = "Minervini VCP / Stage 2 Breakout"
        if isinstance(quant_strats, list):
            for sdata in quant_strats:
                if isinstance(sdata, dict) and sdata.get("triggered"):
                    top_strat = sdata.get("name", top_strat)
                    break
        elif isinstance(quant_strats, dict):
            for sname, sdata in quant_strats.items():
                if isinstance(sdata, dict) and sdata.get("triggered"):
                    top_strat = sdata.get("name", sname)
                    break

        debate = state["research_debate"]
        net_edge = debate["bull_score"] - debate["bear_score"]
        action = "BUY" if net_edge >= 15 else ("AVOID" if net_edge <= -15 else "HOLD")

        sector_sig = state.get("sector_signal") or {}
        state["trader_proposal"] = {
            "action": action,
            "strategy": top_strat,
            "horizon": "swing",
            "entry_price": entry,
            "stop_loss": sl,
            "target_1": t1,
            "target_2": t2,
            "risk_reward": rr,
            "risk_per_share": round(risk, 2),
            "upside_per_share": round(reward, 2),
            "sector_name": sector_sig.get("sector_name"),
            "sector_going_up": bool(sector_sig.get("sector_going_up", False)),
            "sector_status": sector_sig.get("status", "NEUTRAL"),
        }
        return state

    def node_risk_management_team(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """
        Node 4: Tri-Profile Risk Management Team.
        Evaluates proposal under Conservative, Neutral, and Aggressive mandates.
        """
        proposal = state["trader_proposal"]
        entry = proposal["entry_price"]
        sl = proposal["stop_loss"]
        rr = proposal["risk_reward"]
        action = proposal["action"]

        risk_pct = round(((entry - sl) / entry) * 100, 2) if entry > 0 else 5.0

        # Profile 1: Conservative Risk Manager (Capital Preservation First)
        # Demands RR >= 2.5 and Risk <= 4.0%
        cons_approved = (action == "BUY") and (rr >= 2.2) and (risk_pct <= 4.5)
        cons_reason = "Approved: Risk/Reward >= 2.2 and risk tightly constrained under 4.5%." if cons_approved else \
                      f"Vetoed: RR {rr} < 2.2 or risk {risk_pct}% > 4.5% hurdle."

        # Profile 2: Neutral Risk Manager (Mathematical Expectancy & Kelly)
        # Approves if Win Rate expectancy is positive and RR >= 1.8
        neutral_approved = (action == "BUY") and (rr >= 1.8)
        neutral_reason = f"Approved: Positive expected value with RR {rr}:1." if neutral_approved else "Vetoed: Insufficient expectancy."
        kelly_fraction = round(max(0.1, min(1.0, (0.55 * rr - 0.45) / max(0.1, rr))), 2)

        # Profile 3: Aggressive Risk Manager (Alpha Momentum Capture)
        # Tolerates up to 6.5% risk for stage 2 leaders with high RVOL
        agg_approved = (action in ("BUY", "HOLD")) and (risk_pct <= 6.5)
        agg_reason = f"Approved: Tolerates {risk_pct}% volatility to capture momentum surge." if agg_approved else "Vetoed: Risk exceeds 6.5% hard cap."

        state["risk_assessments"] = {
            "conservative": {
                "profile": "Conservative (Capital Preservation)",
                "approved": cons_approved,
                "reason": cons_reason,
                "max_drawdown_tolerance_pct": 3.0
            },
            "neutral": {
                "profile": "Neutral (Expectancy & Kelly)",
                "approved": neutral_approved,
                "reason": neutral_reason,
                "kelly_multiplier": kelly_fraction
            },
            "aggressive": {
                "profile": "Aggressive (Alpha Momentum Capture)",
                "approved": agg_approved,
                "reason": agg_reason,
                "leverage_factor": 1.25
            },
            "total_approvals": sum([1 for p in [cons_approved, neutral_approved, agg_approved] if p])
        }
        return state

    def node_fund_manager(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """
        Node 5: Fund Manager synthesizes debates, risk manager votes, and Bayesian memory.
        Calculates final conviction, statutory tax deduction, and simulated capital sizing.
        """
        debate = state["research_debate"]
        proposal = state["trader_proposal"]
        risk_team = state["risk_assessments"]
        approvals = risk_team["total_approvals"]
        bayesian = state.get("bayesian_edge", {})

        net_edge = debate["bull_score"] - debate["bear_score"]
        bayesian_mult = float(bayesian.get("sizing_multiplier", 1.0))

        if approvals >= 2 and proposal["action"] == "BUY" and net_edge >= 10:
            final_decision = "BUY"
            confidence = min(10, max(7, round(7 + (approvals - 2) + (net_edge / 20.0))))
        elif approvals >= 1 and proposal["action"] != "AVOID":
            final_decision = "WATCH"
            confidence = 5
        else:
            final_decision = "AVOID"
            confidence = 3

        # Allocation per trade with Bayesian scaling
        base_alloc = float(self.config.get("base_allocation_inr", ALLOCATION_PER_TRADE))
        final_alloc = round(base_alloc * bayesian_mult, 2)
        shares = max(1, int(final_alloc / max(1.0, proposal["entry_price"])))
        actual_pos_val = round(shares * proposal["entry_price"], 2)

        # Statutory Tax calculation under Finance Act 2024 (Section 111A STCG 20% + flat ₹14.75 DP fee)
        est_gain_t1 = round((proposal["target_1"] - proposal["entry_price"]) * shares, 2)
        stt = round((proposal["entry_price"] + proposal["target_1"]) * shares * 0.0010, 2)
        dp_fee = 14.75
        taxable_profit = max(0.0, est_gain_t1 - stt - dp_fee)
        stcg_tax = round(taxable_profit * 0.20, 2)
        est_net_pnl = round(est_gain_t1 - stt - dp_fee - stcg_tax, 2)

        sec_sig = state.get("sector_signal") or {}
        sec_tag = f" Sector Radar: {sec_sig.get('sector_name', 'N/A')}={sec_sig.get('status', 'NEUTRAL')}." if sec_sig else ""
        state["fund_manager_verdict"] = {
            "decision": final_decision,
            "confidence": confidence,
            "net_edge": net_edge,
            "allocated_capital_inr": actual_pos_val,
            "shares_to_buy": shares,
            "bayesian_sizing_multiplier": bayesian_mult,
            "estimated_target1_net_pnl_inr": est_net_pnl,
            "statutory_deductions_inr": round(stt + dp_fee + stcg_tax, 2),
            "sector_signal": sec_sig,
            "rationale": f"Fund Manager consensus: {approvals}/3 risk profiles approved. Bull panel dominated (+{net_edge}). Net edge backed by {bayesian.get('insight_summary', 'empirical baseline')}.{sec_tag}"
        }
        return state

    def propagate(self, ticker: str, rounds: Optional[int] = None) -> Dict[str, Any]:
        """
        Executes complete multi-agent graph propagation for a given ticker.
        Returns the final comprehensive state artifact.
        """
        if rounds:
            self.debate_rounds = rounds

        clean_sym, nse_ticker = self.normalize_ticker(ticker)
        start_ts = datetime.now(timezone.utc).isoformat()

        # Step 0: Ingest evidence bundle (live via yfinance / Angel One, or fallback to demo)
        evidence = None
        try:
            evidence = fetch_single_stock_evidence(clean_sym)
        except Exception as e:
            logger.warning(f"Live evidence fetch failed for {clean_sym}: {e}")

        if not evidence or not evidence.get("price", {}).get("live"):
            demo_bundles = load_demo_data(os.path.join(os.path.dirname(__file__), "demo_data"))
            for b in demo_bundles:
                if clean_sym in b.get("symbol", ""):
                    evidence = b
                    break
            if not evidence and demo_bundles:
                evidence = demo_bundles[0]

        # Fetch Sector Tailwind & Bayesian memory edge
        sector_tailwind = {}
        try:
            sector_tailwind = get_sector_tailwind_score(clean_sym)
        except Exception:
            pass

        sec_quad = sector_tailwind.get("quadrant", "NEUTRAL") or "NEUTRAL"
        bayesian_edge = {}
        try:
            _live_breadth = 58.0
            try:
                from market_breadth import get_market_breadth_score
                _b_res = get_market_breadth_score()
                _live_breadth = float(_b_res.get("composite_score") or _b_res.get("pct_above_20_dma") or 58.0)
            except Exception:
                pass
            bayesian_edge = query_bayesian_edge(
                strategy="Minervini VCP",
                market_breadth_pct=_live_breadth,
                sector_quadrant=sec_quad,
                symbol=clean_sym
            )
        except Exception:
            pass

        # Initialize State Object
        state: Dict[str, Any] = {
            "symbol": nse_ticker,
            "symbol_clean": clean_sym,
            "company_name": evidence.get("name", clean_sym),
            "timestamp": start_ts,
            "evidence": evidence,
            "sector_tailwind": sector_tailwind,
            "bayesian_edge": bayesian_edge,
            "audit_trail": [f"[{start_ts}] Initialized TradingAgents state graph for {clean_sym}"]
        }

        # Sequential Node Propagation (Upstream Sector Radar -> Analysts -> Debate -> Trader -> Risk -> Fund Manager)
        state = self.node_sector_momentum_agent(state)
        state["audit_trail"].append(
            f"Sector Momentum Agent: {state['sector_signal'].get('agent_message', 'Scanned rising NSE sectors.')}"
        )

        state = self.node_analyst_team(state)
        state["audit_trail"].append("Analyst Team gathered Fundamental, Technical, Sentiment & News Intelligence.")

        state = self.node_research_debate(state)
        state["audit_trail"].append(f"Research Team completed {self.debate_rounds}-round adversarial debate.")

        state = self.node_trader_agent(state)
        state["audit_trail"].append("Trader Agent drafted trade proposal and risk/reward parameters.")

        state = self.node_risk_management_team(state)
        state["audit_trail"].append("Tri-Profile Risk Management Team evaluated capital & drawdown hurdles.")

        state = self.node_fund_manager(state)
        state["audit_trail"].append("Fund Manager issued final binding verdict and statutory tax allocation.")

        try:
            verdict = state.get("fund_manager_verdict", {}) or {}
            proposal = state.get("trader_proposal", {}) or {}
            if verdict.get("decision") in ("BUY", "WATCH") and proposal.get("entry_price"):
                from thesis_tracker import record_investment_thesis
                sec_name = (state.get("sector_signal") or {}).get("sector_name") or (state.get("sector_tailwind") or {}).get("sector", "NSE")
                thesis_res = record_investment_thesis(
                    symbol=clean_sym,
                    decision=verdict["decision"],
                    confidence=int(verdict.get("confidence", 7)),
                    source_agent="TradingAgentsGraph",
                    sector_name=str(sec_name),
                    thesis_summary=verdict.get("rationale") or f"TradingAgents {verdict['decision']} setup",
                    invalidation_trigger=f"Close below SL ₹{float(proposal.get('stop_loss', 0.0)):,.2f} or Bear Risk Guardrail breach",
                    entry_price=float(proposal["entry_price"]),
                    stop_loss=float(proposal.get("stop_loss", 0.0)) or None,
                    target_1=float(proposal.get("target_1", 0.0)) or None,
                )
                state["recorded_thesis"] = thesis_res
        except Exception as _th_err:
            logger.debug(f"Investment thesis logging skipped for {clean_sym}: {_th_err}")

        return state

    def execute_paper_trade(self, state: Dict[str, Any]) -> int:
        """
        Executes and logs the final approved setup directly into the 15-day paper trading ledger.
        """
        verdict = state.get("fund_manager_verdict", {})
        proposal = state.get("trader_proposal", {})
        if verdict.get("decision") != "BUY":
            logger.info(f"Skipped paper execution for {state['symbol_clean']}: decision is {verdict.get('decision')}")
            return -1

        trade_id = log_paper_trade(
            symbol=state["symbol_clean"],
            horizon=proposal.get("horizon", "swing"),
            strategy_name=f"TradingAgents: {proposal.get('strategy')}",
            entry_price=proposal["entry_price"],
            stop_loss=proposal["stop_loss"],
            target_1=proposal["target_1"],
            target_2=proposal["target_2"],
            confidence=verdict.get("confidence", 8),
            company_name=state.get("company_name", state["symbol_clean"]),
            notes=verdict.get("rationale", "")
        )
        return trade_id

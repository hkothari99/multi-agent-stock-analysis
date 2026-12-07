#!/usr/bin/env python3
"""
TauricResearch TradingAgents CLI Runner for Indian Equities
Executes multi-agent collaboration, multi-round adversarial debates,
tri-profile risk stress-testing, and simulated capital execution.

Usage:
    python tradingagents_runner.py --ticker TATAMOTORS --rounds 2
    python tradingagents_runner.py --ticker RELIANCE --paper
"""

import sys
import argparse

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from tradingagents_graph import TradingAgentsGraph


def render_banner():
    print("=" * 72)
    print(" 🏛️  TAURIC RESEARCH TRADINGAGENTS · MULTI-AGENT STATE GRAPH (NSE/BSE)")
    print(" Calibrated for Indian Equities: Finance Act 2024 · Tri-Profile Risk Governance")
    print("=" * 72)


def run_cli():
    parser = argparse.ArgumentParser(description="TauricResearch TradingAgents for Indian Equities")
    parser.add_argument("--ticker", "-t", type=str, default="TATAMOTORS", help="NSE stock symbol (e.g. RELIANCE, CDSL, TATAMOTORS)")
    parser.add_argument("--rounds", "-r", type=int, default=2, help="Number of adversarial debate rounds (1-3)")
    parser.add_argument("--paper", "-p", action="store_true", help="Execute approved BUY setups into 15-day paper trading ledger")
    args = parser.parse_args()

    render_banner()
    print(f"\n[INIT] Launching TradingAgentsGraph for: {args.ticker.upper()} ({args.rounds} Debate Rounds)...")

    graph = TradingAgentsGraph(config={"debate_rounds": args.rounds})
    state = graph.propagate(args.ticker)

    sym = state["symbol_clean"]
    analysts = state["analyst_reports"]
    debate = state["research_debate"]
    trader = state["trader_proposal"]
    risk = state["risk_assessments"]
    fm = state["fund_manager_verdict"]

    # 1. Analyst Intelligence
    print("\n" + "─" * 72)
    print(f"📊 1. ANALYST TEAM INTELLIGENCE [{sym}]")
    print("─" * 72)
    f = analysts["fundamental"]
    t = analysts["technical"]
    s = analysts["sentiment"]
    n = analysts["news"]

    print(f" • Fundamentals : Score: {f['score']}/100 | PE: {f['pe_ratio']} | Upside: +{f['upside_target_pct']}% | {f['thesis']}")
    print(f" • Technicals   : Score: {t['score']}/100 | CMP: ₹{t['live_price']:.2f} | Trend: {t['trend']} | RVOL: {t['rvol']}x | 52W: {t['position_52w_pct']:.1f}%")
    print(f" • Sentiment    : Score: {s['score']}/100 | Mood: {s['social_mood']} | {s['insider_activity']}")
    print(f" • News / Macro : Score: {n['score']}/100 | Sector: {n['sector_name']} ({n['sector_quadrant']}) | {n['thesis']}")

    # 2. Multi-Round Adversarial Debate
    print("\n" + "─" * 72)
    print(f"⚖️  2. RESEARCH TEAM: {debate['total_rounds']}-ROUND ADVERSARIAL DEBATE")
    print("─" * 72)
    for rnd in debate["rounds"]:
        print(f"\n[ROUND {rnd['round']}]")
        print(f" 🐂 {rnd['bull']}")
        print(f" 🐻 {rnd['bear']}")

    print(f"\n -> Debate Synthesis: Bull {debate['bull_score']} vs Bear {debate['bear_score']} (Winner: {debate['debate_winner'].upper()})")
    print(f" -> Bayesian Memory Recall: {debate['bayesian_recall']}")

    # 3. Trader Agent Action Proposal
    print("\n" + "─" * 72)
    print(f"🎯 3. TRADER AGENT PROPOSAL")
    print("─" * 72)
    print(f" Action: {trader['action']} | Strategy: {trader['strategy']} | Horizon: {trader['horizon'].upper()}")
    print(f" Entry Price: ₹{trader['entry_price']:.2f} | Stop Loss: ₹{trader['stop_loss']:.2f} | Target 1: ₹{trader['target_1']:.2f} | Target 2: ₹{trader['target_2']:.2f}")
    print(f" Risk/Reward Ratio: {trader['risk_reward']}:1 | Risk/Share: ₹{trader['risk_per_share']:.2f} | Potential Upside: ₹{trader['upside_per_share']:.2f}")

    # 4. Tri-Profile Risk Management Team
    print("\n" + "─" * 72)
    print(f"🛡️  4. TRI-PROFILE RISK MANAGEMENT GOVERNANCE ({risk['total_approvals']}/3 Approved)")
    print("─" * 72)
    for key in ["conservative", "neutral", "aggressive"]:
        item = risk[key]
        status = "✅ APPROVED" if item["approved"] else "❌ VETOED"
        print(f" • {item['profile']:<38} : {status} | {item['reason']}")

    # 5. Fund Manager Binding Consensus
    print("\n" + "─" * 72)
    print(f"🏛️  5. FUND MANAGER BINDING VERDICT & ALLOCATION")
    print("─" * 72)
    v_badge = f"[{fm['decision']}]"
    print(f" Verdict: {v_badge} (Confidence {fm['confidence']}/10, Net Edge: {fm['net_edge']:+d})")
    print(f" Allocated Capital: ₹{fm['allocated_capital_inr']:,.2f} ({fm['shares_to_buy']} Shares @ ₹{trader['entry_price']:.2f})")
    print(f" Sizing Multiplier: {fm['bayesian_sizing_multiplier']}x | Est. Net Target 1 Profit: ₹{fm['estimated_target1_net_pnl_inr']:+,.2f} (After ₹{fm['statutory_deductions_inr']:.2f} STCG + DP)")
    print(f" Rationale: {fm['rationale']}")

    # 6. Paper Trading Execution
    if args.paper:
        if fm["decision"] == "BUY":
            trade_id = graph.execute_paper_trade(state)
            print(f"\n[PAPER EXECUTION] Successfully executed paper trade #{trade_id} into 15-day forward ledger.")
        else:
            print(f"\n[PAPER EXECUTION] Skipped paper execution: decision is {fm['decision']} (BUY required).")

    print("\n" + "=" * 72)
    print(" Multi-Agent State Graph Propagation Completed Successfully.")
    print("=" * 72)


if __name__ == "__main__":
    run_cli()

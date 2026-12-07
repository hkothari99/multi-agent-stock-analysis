"""
Comprehensive Strategy Performance & Win-Rate Audit Engine
File: comprehensive_strategy_performance_audit.py
Audits all strategies across a balanced portfolio of 10 Large and High-Growth Mid Caps.
"""

import logging
import warnings
warnings.filterwarnings("ignore")
import pandas as pd
import numpy as np

from backtest_engine import run_full_suite_backtest

logging.basicConfig(level=logging.ERROR)

BALANCED_UNIVERSE = [
    # Large Caps
    "RELIANCE.NS", "TCS.NS", "ICICIBANK.NS", "BHARTIARTL.NS", "LT.NS",
    # Momentum Leaders & Mid Caps
    "MCX.NS", "TVSMOTOR.NS", "MOTILALOFS.NS", "TRENT.NS", "CDSL.NS"
]

def run_performance_audit():
    print("=" * 125)
    print("FULL SYSTEM QUANTITATIVE AUDIT: WIN RATES & EXPECTANCY ACROSS ALL STRATEGIES")
    print(f"Universe (10 Stocks): {', '.join(BALANCED_UNIVERSE)}")
    print("Statutory Frictions Deducted: 20% STCG + 0.20% STT + ₹14.75 CDSL DP Fee + 0.25% Slippage")
    print("=" * 125)

    res = run_full_suite_backtest(BALANCED_UNIVERSE, period="1y")
    strats = res.get("strategies", {})

    audit_rows = []

    for strat_key, data in strats.items():
        name = data["strategy_name"]
        trades = data["total_trades"]
        win_rate = data["win_rate_pct"]
        expectancy = data["expectancy_pct"]
        pf = data["profit_factor"]
        alpha = data["alpha_vs_nifty_pct"]
        avg_win = data.get("avg_win_pct", 0.0)
        avg_loss = data.get("avg_loss_pct", 0.0)
        payoff = avg_win / abs(avg_loss) if avg_loss != 0 else 0.0

        # Classify status
        if pf >= 1.5 and expectancy > 0.5:
            status = "LEADER (Apex Alpha)"
        elif pf >= 1.0 and expectancy >= 0.0:
            status = "VIABLE (Profitable)"
        elif win_rate >= 40.0 and pf >= 0.8:
            status = "NEUTRAL (Low Friction Margin)"
        else:
            status = "LAGGING (Needs Repair)"

        audit_rows.append({
            "key": strat_key,
            "name": name,
            "trades": trades,
            "win_rate": win_rate,
            "avg_win": avg_win,
            "avg_loss": avg_loss,
            "payoff": payoff,
            "expectancy": expectancy,
            "profit_factor": pf,
            "alpha": alpha,
            "status": status
        })

    # Sort by Profit Factor descending, then Expectancy
    audit_rows.sort(key=lambda x: (x["profit_factor"], x["expectancy"]), reverse=True)

    print(f"\n{'Rank':<4} | {'Strategy Name':<48} | {'Trades':<6} | {'Win Rate':<9} | {'Avg Win':<8} | {'Avg Loss':<9} | {'Payoff':<7} | {'Expectancy':<11} | {'Profit Factor':<13} | {'Status':<22}")
    print("-" * 155)

    for idx, r in enumerate(audit_rows, 1):
        print(
            f"#{idx:<3} | {r['name'][:48]:<48} | {r['trades']:<6} | {r['win_rate']:>7.1f}% | "
            f"{r['avg_win']:>+6.2f}% | {r['avg_loss']:>7.2f}% | {r['payoff']:>5.2f}:1 | "
            f"{r['expectancy']:>+9.2f}% | {r['profit_factor']:>11.2f}  | {r['status']:<22}"
        )

    print("=" * 155)

    # Summary by Status
    leaders = [r for r in audit_rows if "LEADER" in r["status"]]
    viable = [r for r in audit_rows if "VIABLE" in r["status"]]
    lagging = [r for r in audit_rows if "LAGGING" in r["status"]]

    print(f"\nSUMMARY OF SYSTEM HEALTH:")
    print(f"  • Top Alpha Leaders        : {len(leaders)} Strategies")
    print(f"  • Viable / Profitable       : {len(viable)} Strategies")
    print(f"  • Lagging / Needs Overhaul  : {len(lagging)} Strategies")

    return audit_rows

if __name__ == "__main__":
    run_performance_audit()

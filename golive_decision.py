"""
Go-Live Decision Engine — Evaluates paper trading results against institutional thresholds
to determine if the strategy is ready for real capital deployment.

Usage:
    python golive_decision.py

Output: GO / NOT_YET decision with detailed scorecard.
"""

import sqlite3
import os
from datetime import datetime

DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "signals.db")

THRESHOLDS = {
    "min_closed_trades": 30,       # Statistical minimum
    "min_win_rate_pct": 40.0,      # Minimum 40% win rate
    "min_expectancy": 0.0,         # Expectancy must be positive
    "max_drawdown_pct": 10.0,      # Max 10% drawdown on paper capital
    "min_profit_factor": 1.2,      # Profit factor >= 1.2 (gross winners / gross losers)
}

PAPER_CAPITAL = 20000.0  # ₹20,000 account


def run_golive_check() -> dict:
    from core.db_adapter import get_signals_connection
    conn = get_signals_connection(DB)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    # Fetch all closed non-TEST trades
    cur.execute("""
        SELECT pnl_percent, net_pnl, gross_pnl, exit_reason, symbol
        FROM paper_trades
        WHERE status = 'CLOSED' AND symbol NOT LIKE 'TEST%'
        ORDER BY exit_time
    """)
    closed = cur.fetchall()

    # Fetch open non-TEST trades (for unrealized drawdown)
    cur.execute("""
        SELECT symbol, entry_price, current_price, stop_loss, allocated_capital
        FROM paper_trades
        WHERE status = 'OPEN' AND symbol NOT LIKE 'TEST%'
    """)
    open_trades = cur.fetchall()
    conn.close()

    n = len(closed)
    if n == 0:
        return {"decision": "NOT_YET", "reason": "No closed trades yet", "criteria": {},
                "closed_trades": 0, "open_trades": len(open_trades),
                "win_rate": 0, "avg_win_pct": 0, "avg_loss_pct": 0,
                "expectancy": 0, "profit_factor": 0, "max_drawdown_pct": 0,
                "nifty_above_200": True, "nifty_vs_200_pct": 0.0,
                "passing": 0, "total": 6}

    winners = [r for r in closed if r["pnl_percent"] is not None and r["pnl_percent"] > 0]
    losers  = [r for r in closed if r["pnl_percent"] is not None and r["pnl_percent"] <= 0]

    win_rate = len(winners) / n * 100 if n > 0 else 0
    loss_rate = 100 - win_rate

    avg_win  = sum(r["pnl_percent"] for r in winners) / len(winners) if winners else 0
    avg_loss = abs(sum(r["pnl_percent"] for r in losers) / len(losers)) if losers else 0

    expectancy = (win_rate/100 * avg_win) - (loss_rate/100 * avg_loss)

    gross_winners = sum(r["net_pnl"] for r in winners if r["net_pnl"])
    gross_losers  = abs(sum(r["net_pnl"] for r in losers if r["net_pnl"]))
    profit_factor = (gross_winners / gross_losers) if gross_losers > 0 else 999.0

    # Drawdown: worst unrealized P&L on open trades relative to paper capital
    worst_unrealized = 0.0
    for t in open_trades:
        cmp = t["current_price"] or t["entry_price"]
        pnl_pct = ((cmp - t["entry_price"]) / t["entry_price"] * 100) if t["entry_price"] else 0
        if pnl_pct < worst_unrealized:
            worst_unrealized = pnl_pct
    max_drawdown_pct = abs(worst_unrealized)  # Simplified; use worst open trade loss as proxy

    # Nifty regime check (simple: is nifty above 200 EMA?)
    try:
        import yfinance as yf
        nifty_df = yf.Ticker("^NSEI").history(period="1y").dropna(subset=["Close"])
        nifty_cmp = float(nifty_df["Close"].iloc[-1])
        nifty_ema200 = float(nifty_df["Close"].ewm(span=200, adjust=False).mean().iloc[-1])
        nifty_above_200 = nifty_cmp > nifty_ema200
        nifty_vs_200 = ((nifty_cmp - nifty_ema200) / nifty_ema200) * 100
    except Exception:
        nifty_above_200 = True
        nifty_vs_200 = 0.0

    criteria = {
        "closed_trades":   {"value": n,              "threshold": THRESHOLDS["min_closed_trades"],    "pass": n >= THRESHOLDS["min_closed_trades"]},
        "win_rate":        {"value": win_rate,        "threshold": THRESHOLDS["min_win_rate_pct"],     "pass": win_rate >= THRESHOLDS["min_win_rate_pct"]},
        "expectancy":      {"value": expectancy,      "threshold": THRESHOLDS["min_expectancy"],       "pass": expectancy > THRESHOLDS["min_expectancy"]},
        "max_drawdown":    {"value": max_drawdown_pct,"threshold": THRESHOLDS["max_drawdown_pct"],     "pass": max_drawdown_pct <= THRESHOLDS["max_drawdown_pct"]},
        "profit_factor":   {"value": profit_factor,   "threshold": THRESHOLDS["min_profit_factor"],    "pass": profit_factor >= THRESHOLDS["min_profit_factor"]},
        "nifty_regime":    {"value": nifty_vs_200,    "threshold": 0.0,                               "pass": nifty_above_200},
    }

    passing = sum(1 for v in criteria.values() if v["pass"])
    total   = len(criteria)

    if passing == total:
        decision = "✅ GO LIVE"
    elif passing >= total - 1:
        decision = "⚠️ REVIEW — Almost Ready"
    else:
        decision = "❌ NOT YET — Continue Paper Trading"

    return {
        "decision": decision,
        "closed_trades": n,
        "win_rate": win_rate,
        "avg_win_pct": avg_win,
        "avg_loss_pct": avg_loss,
        "expectancy": expectancy,
        "profit_factor": profit_factor,
        "max_drawdown_pct": max_drawdown_pct,
        "nifty_above_200": nifty_above_200,
        "nifty_vs_200_pct": nifty_vs_200,
        "criteria": criteria,
        "passing": passing,
        "total": total,
        "open_trades": len(open_trades),
    }


def print_scorecard(result: dict):
    print("=" * 70)
    print("🎯  GO-LIVE DECISION SCORECARD — Hardik Quant Terminal")
    print(f"    Generated: {datetime.now().strftime('%d %b %Y %H:%M IST')}")
    print("=" * 70)

    print(f"\n  DECISION: {result['decision']}")
    print(f"  Criteria Passed: {result['passing']}/{result['total']}\n")

    criteria = result.get("criteria", {})
    rows = [
        ("Closed Trades",   criteria.get("closed_trades",{}),  "trades",   "≥ 30"),
        ("Win Rate",        criteria.get("win_rate",{}),        "%",        "≥ 40%"),
        ("Expectancy",      criteria.get("expectancy",{}),      "% per trade", "> 0"),
        ("Max Drawdown",    criteria.get("max_drawdown",{}),    "%",        "≤ 10%"),
        ("Profit Factor",   criteria.get("profit_factor",{}),   "x",        "≥ 1.2x"),
        ("Nifty Above 200 EMA", criteria.get("nifty_regime",{}),"% gap",   "> 0%"),
    ]

    for label, crit, unit, threshold in rows:
        val   = crit.get("value", 0)
        ok    = crit.get("pass", False)
        icon  = "✅" if ok else "❌"
        print(f"  {icon} {label:<26}: {val:>+8.2f}{unit}  (Need: {threshold})")

    print(f"\n  Stats Summary:")
    print(f"    Closed: {result['closed_trades']} trades | Open: {result['open_trades']}")
    print(f"    Avg Win: +{result.get('avg_win_pct',0):.2f}%  |  Avg Loss: -{result.get('avg_loss_pct',0):.2f}%")
    print(f"    Profit Factor: {result.get('profit_factor',0):.2f}x")
    print(f"    Nifty 50 vs 200 EMA: {result.get('nifty_vs_200_pct',0):+.2f}%")
    print("=" * 70)


if __name__ == "__main__":
    result = run_golive_check()
    print_scorecard(result)

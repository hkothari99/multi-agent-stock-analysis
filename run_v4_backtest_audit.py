"""
Walk-Forward Backtest Audit for System Architecture v4 Strategies
Runs multi-stock backtest across real NSE large caps.
"""

import logging
from backtest_engine import run_full_suite_backtest

logging.basicConfig(level=logging.WARNING)

def main():
    symbols = ["RELIANCE.NS", "TCS.NS", "INFY.NS", "ICICIBANK.NS", "LT.NS"]
    print("=" * 105)
    print("SYSTEM ARCHITECTURE V4: EMPIRICAL WALK-FORWARD BACKTEST ON REAL NSE BLUECHIPS")
    print(f"Sample Universe: {', '.join(symbols)} | Period: 1 Year")
    print("Statutory Frictions: 20% STCG + 0.20% STT + ₹14.75 CDSL DP Fee + 0.25% Slippage")
    print("=" * 105)

    res = run_full_suite_backtest(symbols, period="1y")
    strats = res.get("strategies", {})

    print(f"{'Strategy Engine':<52} | {'Trades':<6} | {'Win %':<8} | {'Expectancy':<11} | {'Profit Factor':<13} | {'Alpha Nifty':<11}")
    print("-" * 105)

    for k, v in strats.items():
        name = v["strategy_name"][:50]
        tr = v["total_trades"]
        wr = f"{v['win_rate_pct']:.1f}%"
        exp = f"{v['expectancy_pct']:+.2f}%"
        pf = f"{v['profit_factor']:.2f}"
        alpha = f"{v['alpha_vs_nifty_pct']:+.2f}%"
        print(f"{name:<52} | {tr:<6} | {wr:>8} | {exp:>11} | {pf:>13} | {alpha:>11}")

    print("=" * 105)

if __name__ == "__main__":
    main()

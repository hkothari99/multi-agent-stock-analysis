import yfinance as yf
import pandas as pd

chatgpt_picks = [
    {"name": "Phoenix Mills", "sym": "PHOENIXLTD.NS", "chat_cmp": 2292.00, "chat_t1": 2550.00, "chat_sl": 2158.00, "pattern": "Rounding-bottom breakout"},
    {"name": "Paytm", "sym": "PAYTM.NS", "chat_cmp": 1925.00, "chat_t1": 2130.00, "chat_sl": 1825.00, "pattern": "Sideways-range breakout"},
    {"name": "Radico Khaitan", "sym": "RADICO.NS", "chat_cmp": 4638.00, "chat_t1": 5100.00, "chat_sl": 4400.00, "pattern": "Descending broadening wedge breakout"},
    {"name": "JK Tyre", "sym": "JKTYRE.NS", "chat_cmp": 365.95, "chat_t1": 405.00, "chat_sl": 345.00, "pattern": "Falling trendline support and bullish MACD"},
    {"name": "Marksans Pharma", "sym": "MARKSANS.NS", "chat_cmp": 320.00, "chat_t1": 348.00, "chat_sl": 305.00, "pattern": "Moving-average support and bullish MACD"},
    {"name": "Brigade Enterprises", "sym": "BRIGADE.NS", "chat_cmp": 560.70, "chat_t1": 600.00, "chat_sl": 538.00, "pattern": "Inverted cup-and-handle"},
    {"name": "GMR Airports", "sym": "GMRAIRPORT.NS", "chat_cmp": 100.10, "chat_t1": 106.50, "chat_sl": 94.70, "pattern": "200-day EMA breakout and flag-and-pole"},
    {"name": "JSW Energy", "sym": "JSWENERGY.NS", "chat_cmp": 519.65, "chat_t1": 565.00, "chat_sl": 472.00, "pattern": "Double-bottom breakout"}
]

print("==========================================================================================================")
print("AUDITING CHATGPT RECOMMENDATIONS AGAINST REAL NSE MARKET DATA (FRIDAY 13 NOV 2026)")
print("==========================================================================================================")

for p in chatgpt_picks:
    try:
        t = yf.Ticker(p["sym"])
        h = t.history(period="1y")
        if not h.empty:
            real_close = float(h["Close"].iloc[-1])
            real_high = float(h["High"].iloc[-1])
            real_low = float(h["Low"].iloc[-1])
            diff_pct = ((p["chat_cmp"] - real_close) / real_close) * 100.0
            
            # Risk Reward of ChatGPT's numbers
            risk = p["chat_cmp"] - p["chat_sl"]
            reward = p["chat_t1"] - p["chat_cmp"]
            rr = reward / risk if risk > 0 else 0
            
            print(f"Stock: {p['name']} ({p['sym']})")
            print(f"  • Real EOD Close (13 Nov) : ₹{real_close:,.2f}")
            print(f"  • ChatGPT Quoted CMP      : ₹{p['chat_cmp']:,.2f} (Discrepancy: {diff_pct:+.2f}%)")
            print(f"  • ChatGPT SL / Target     : SL ₹{p['chat_sl']:,.2f} | T1 ₹{p['chat_t1']:,.2f}")
            print(f"  • ChatGPT Risk / Reward   : Risk: ₹{risk:.2f} ({risk/p['chat_cmp']*100:.1f}%) | Reward: ₹{reward:.2f} ({reward/p['chat_cmp']*100:.1f}%) | R:R = 1 : {rr:.2f}")
            print(f"  • Claimed Pattern         : {p['pattern']}")
            print("-" * 106)
        else:
            print(f"Stock: {p['name']} ({p['sym']}) - No data found")
    except Exception as e:
        print(f"Stock: {p['name']} ({p['sym']}) - Error: {e}")

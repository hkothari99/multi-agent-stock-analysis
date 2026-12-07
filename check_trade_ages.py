import sqlite3
from datetime import datetime
import pytz
from market_calendar import calculate_trial_market_days, to_date_object

conn = sqlite3.connect('signals.db')
cursor = conn.cursor()

cursor.execute("""
SELECT id, timestamp, trial_day, symbol, horizon, strategy_name, entry_price, current_price, stop_loss, target_1, target_2, notes
FROM paper_trades WHERE status = 'OPEN';
""")
rows = cursor.fetchall()
now_dt = datetime.now(pytz.timezone("Asia/Kolkata")).date()

print(f"Total OPEN trades: {len(rows)}")
for r in rows:
    tid, ts_str, trial_day, sym, horizon, strat, entry, cmp_p, sl, t1, t2, notes = r
    try:
        t_date = to_date_object(ts_str[:10])
        cal = calculate_trial_market_days(t_date, 50, as_of_date=now_dt)
        elapsed_trading_days = len(cal["trading_days_counted"])
    except Exception as e:
        elapsed_trading_days = 1
        
    # Max holding days:
    # Intraday: 1 trading day
    # Swing: 8 trading days (standard swing cycle)
    # Long-Term: 250 trading days
    max_days = 1 if horizon == 'intraday' else (8 if horizon == 'swing' else 250)
    is_expired = elapsed_trading_days >= max_days
    
    t1_hit = cmp_p >= t1 if (cmp_p and t1) else False
    sl_hit = cmp_p <= sl if (cmp_p and sl) else False
    t2_hit = cmp_p >= t2 if (cmp_p and t2) else False
    
    pnl_pct = round(((cmp_p - entry) / entry) * 100, 2) if cmp_p else 0.0
    
    print(f"ID #{tid:2d} | {sym:12s} ({horizon:9s}) | Entry: Rs {entry:8.2f} | CMP: Rs {cmp_p:8.2f} ({pnl_pct:+6.2f}%) | Trading Days: {elapsed_trading_days:2d}/{max_days:2d} | Expired? {is_expired} | T1 Hit: {t1_hit} | SL Hit: {sl_hit}")

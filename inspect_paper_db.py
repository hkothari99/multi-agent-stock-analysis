import sqlite3

conn = sqlite3.connect('signals.db')
cursor = conn.cursor()

cursor.execute("""
SELECT id, timestamp, trial_day, symbol, horizon, status, entry_price, current_price, stop_loss, target_1, target_2, exit_price, exit_reason, net_pnl, pnl_percent
FROM paper_trades;
""")
rows = cursor.fetchall()
print(f"Total paper_trades: {len(rows)}")

open_trades = [r for r in rows if r[5] == 'OPEN']
closed_trades = [r for r in rows if r[5] == 'CLOSED']

print(f"OPEN trades: {len(open_trades)}")
print(f"CLOSED trades: {len(closed_trades)}")

print("\n--- CLOSED TRADES ---")
for r in closed_trades:
    print(r)

print("\n--- SAMPLE OPEN TRADES (First 15) ---")
for r in open_trades[:15]:
    print(r)

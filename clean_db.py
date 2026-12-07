import sqlite3

conn = sqlite3.connect("signals.db")
c = conn.cursor()
c.execute("DELETE FROM paper_trades WHERE symbol LIKE 'TEST%'")
c.execute("DELETE FROM signals WHERE symbol LIKE 'TEST%'")
c.execute("UPDATE paper_trades SET net_pnl = 0.0, gross_pnl = 0.0 WHERE status = 'OPEN'")
conn.commit()

c.execute("SELECT id, symbol, horizon, entry_price, stop_loss, target_1, status, net_pnl, notes FROM paper_trades")
rows = c.fetchall()
print(f"Total paper trades in DB: {len(rows)}")
for r in rows:
    print(r)

conn.close()

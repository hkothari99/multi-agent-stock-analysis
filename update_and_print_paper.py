import paper_trading_engine

paper_trading_engine.update_paper_trades_live()
s = paper_trading_engine.get_paper_trading_summary()

print("=== ACTIVE 30-DAY FORWARD PAPER TRADING PORTFOLIO ===")
for t in s['open_trades']:
    entry = t['entry_price']
    cur = t['current_price']
    pnl_unrealized = (cur - entry) * t['quantity']
    pnl_pct = ((cur - entry) / entry) * 100
    print(f"ID #{t['id']} | {t['symbol']:12} | Qty: {t['quantity']:2} | Entry: Rs.{entry:8.2f} | Current: Rs.{cur:8.2f} | T1: Rs.{t['target_1']:8.2f} | SL: Rs.{t['stop_loss']:8.2f} | PnL: Rs.{pnl_unrealized:+7.2f} ({pnl_pct:+5.2f}%)")

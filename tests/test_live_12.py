import data_sources
import scoring
import risk_engine
import json

stocks = [
    'MOTILALOFS.NS', 'RADICO.NS', 'RELIANCE.NS', 'TCS.NS', 
    'INFY.NS', 'HDFCBANK.NS', 'ICICIBANK.NS', 'BHARTIARTL.NS', 
    'LT.NS', 'DIXON.NS', 'TRENT.NS', 'KAYNES.NS'
]

print(f"=== LIVE MARKET SCREENING ({len(stocks)} STOCKS) ===")
summary_rows = []

for sym in stocks:
    clean_sym = sym.replace('.NS', '')
    try:
        ev = data_sources.fetch_single_stock_evidence(sym)
        if not ev:
            print(f"{clean_sym:12} | Failed to fetch live data")
            continue
        p = ev.get('price', {}).get('live', 0.0)
        chg = ev.get('price', {}).get('day_change_pct', 0.0)
        
        eval_res = scoring.evaluate_deterministic(ev)
        v = eval_res.get('verdict', {})
        verdict = v.get('verdict', 'HOLD')
        conf = v.get('confidence', 0)
        
        qs = eval_res.get('quant_strategies', [])
        triggered = [q['name'] for q in qs if q.get('triggered')]
        
        ro = risk_engine.risk_officer_evaluation(ev, eval_res)
        veto = ro.get('veto_applied', False)
        veto_reasons = ro.get('veto_reasons', [])
        final_conf = ro.get('final_confidence', conf)
        
        summary_rows.append({
            'symbol': clean_sym,
            'price': p,
            'change': chg,
            'verdict': verdict,
            'raw_confidence': conf,
            'final_confidence': final_conf,
            'veto': veto,
            'veto_reasons': veto_reasons,
            'triggered_strategies': triggered
        })
        print(f"{clean_sym:12} | Rs.{p:8.2f} ({chg:+5.2f}%) | {verdict:4} | Raw:{conf:2}/10 | Final:{final_conf:2}/10 | Veto:{str(veto):5} | Setups: {len(triggered)}")
    except Exception as e:
        print(f"{clean_sym:12} | Error: {e}")

print("\n--- DETAILED SUMMARY ---")
for r in summary_rows:
    print(f"\nStock: {r['symbol']} | Price: Rs.{r['price']:.2f} ({r['change']:+.2f}%) | Verdict: {r['verdict']} (Conf: {r['final_confidence']}/10)")
    print(f"  Veto: {r['veto']} | Reasons: {r['veto_reasons']}")
    print(f"  Triggered Setups: {r['triggered_strategies']}")

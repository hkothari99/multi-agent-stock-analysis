"""
EOD Automated Pipeline — runs at 3:35 PM IST every market day.
Orchestrates: Bharat Trader RS scan → Alpha Radar → Paper Trade update → Telegram digest.

Usage:
  python run_eod_pipeline.py            # Run once immediately
  python run_eod_pipeline.py --dry-run  # Run without sending Telegram
  python run_eod_pipeline.py --daemon   # Scheduled daemon at 3:35 PM IST weekdays

Schedule via Windows Task Scheduler (recommended) or:
  python run_eod_pipeline.py --daemon
"""

import os
import sys
import logging
import argparse
from datetime import datetime, timezone, timedelta

logger = logging.getLogger("eod_pipeline")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

IST = timezone(timedelta(hours=5, minutes=30))


def is_market_day() -> bool:
    """Check if today is an NSE trading day using official holiday calendar."""
    try:
        from market_calendar import is_market_trading_day
        is_td, _ = is_market_trading_day(datetime.now(IST))
        return bool(is_td)
    except Exception:
        return datetime.now(IST).weekday() < 5  # Mon=0, Fri=4


def run_pipeline(dry_run: bool = False) -> dict:
    """Execute the full EOD pipeline. Returns summary dict."""
    start = datetime.now(IST)
    logger.info(f"=== EOD Pipeline started at {start.strftime('%Y-%m-%d %H:%M:%S IST')} ===")

    results = {
        "started_at": start.isoformat(),
        "market_regime": {},
        "bharat_trader_signals": [],
        "alpha_radar_signals": [],
        "mtf_picks": [],
        "paper_trades_updated": 0,
        "telegram_sent": False,
        "errors": []
    }

    # ── Step 0: IBD Market Regime & Exposure Engine (Angel One Primary) ─────
    logger.info("[Step 0/4] Evaluating Nifty 50 IBD Market Regime & Exposure...")
    nifty_df = None
    regime = {}
    try:
        from market_regime_engine import default_regime_engine
        from angel_data_client import fetch_ohlcv_angel_first
        nifty_df = fetch_ohlcv_angel_first("^NSEI", days=365, interval="ONE_DAY")
        if nifty_df is not None and not nifty_df.empty:
            regime = default_regime_engine.evaluate_comprehensive_regime(nifty_df)
            if len(nifty_df) >= 2:
                n_curr = float(nifty_df["Close"].iloc[-1])
                n_prev = float(nifty_df["Close"].iloc[-2])
                regime["nifty_day_change_pct"] = round(((n_curr - n_prev) / n_prev) * 100.0, 2) if n_prev > 0 else 0.0
            results["market_regime"] = regime
            reg_name = regime.get("regime", "UNKNOWN")
            tier_name = regime.get("distribution_days", {}).get("risk_tier", "NORMAL")
            exp_cap = regime.get("target_portfolio_exposure_pct", 100)
            dds_count = regime.get("distribution_days", {}).get("active_count_d25", 0)
            logger.info(
                f"  -> Regime: {reg_name} | Risk Tier: {tier_name} | "
                f"Exposure Cap: {exp_cap}% | Active DDs: {dds_count}"
            )
        else:
            logger.warning("  -> Unable to download Nifty 50 data, proceeding with fallback")
    except Exception as e:
        err = f"Market regime evaluation error: {e}"
        logger.error(f"  FAIL: {err}")
        results["errors"].append(err)

    # Load real open positions & circuit breaker status for Pre-Trade Discipline Gate
    _live_open_positions = []
    _cb_status = None
    try:
        from paper_trading_engine import get_paper_trading_summary
        from signals_tracker import check_circuit_breaker
        _live_open_positions = get_paper_trading_summary().get("open_trades", [])
        _cb_tripped, _cb_reason = check_circuit_breaker()
        _cb_status = {"is_tripped": bool(_cb_tripped), "in_cooldown": False, "reason": _cb_reason}
    except Exception:
        pass

    # ── Step 1: Bharat Trader RS Zero-Line Scan ──────────────────────────────
    logger.info("[Step 1/4] Running Bharat Trader RS Zero-Line scan...")
    try:
        from scan_bharat_trader_live import scan_live_bharat_trader
        from pre_trade_discipline_gate import default_discipline_gate
        bt_results = scan_live_bharat_trader()
        if bt_results:
            evaluated_bt = []
            for pick in bt_results:
                sig = pick.get("signal")
                entry_p = float(sig.entry_price if sig else pick.get("cmp", 100.0))
                sl_p = float(sig.stop_loss if sig else (entry_p * 0.95))
                t1_p = float(sig.target_1 if sig else (entry_p * 1.10))
                candidate = {
                    "symbol": pick.get("symbol", ""),
                    "strategy": "Bharat Trader RS Zero-Line",
                    "horizon": "Swing (3-15 Days)",
                    "entry_price": entry_p,
                    "stop_loss": sl_p,
                    "target_1": t1_p,
                    "confidence": int(sig.confidence if sig else 8)
                }
                gate_eval = default_discipline_gate.evaluate_candidate(
                    candidate,
                    open_positions=_live_open_positions,
                    regime_status=regime or None,
                    circuit_breaker_status=_cb_status,
                )
                pick["gate_status"] = gate_eval.get("decision", "REVIEW")
                pick["gate_notes"] = gate_eval.get("violations", [])
                evaluated_bt.append(pick)
            results["bharat_trader_signals"] = evaluated_bt[:5]
            passing = len([p for p in evaluated_bt if p.get("gate_status") == "GO"])
            logger.info(f"  -> {len(bt_results)} qualifying stocks found ({passing} passed discipline gate)")
        else:
            logger.info("  -> No qualifying stocks today")
    except Exception as e:
        err = f"Bharat Trader scan error: {e}"
        logger.error(f"  FAIL: {err}")
        results["errors"].append(err)

    # ── Step 1.5: MTF ScanX Live Scan (Angel One Primary) ────────────────────
    logger.info("[Step 1.5/4] Running MTF ScanX live scan...")
    try:
        import json
        from angel_data_client import fetch_ohlcv_angel_first
        from strategies.mtf_swing_scanx_dhan import MTFSwingScanXDhanStrategy
        from scan_mtf_scanx_live import LARGE_CAP_UNIVERSE, compute_adx, STOCK_SECTOR_MAP
        from sector_gate import is_sector_in_uptrend

        _nifty = nifty_df if (nifty_df is not None and not nifty_df.empty) else fetch_ohlcv_angel_first("^NSEI", days=365, interval="ONE_DAY")
        if _nifty is not None:
            _nifty = _nifty.dropna(subset=["Close"])
        _nifty_ret_20d = (float(_nifty["Close"].iloc[-1]) / float(_nifty["Close"].iloc[-21]) - 1.0) * 100 if (_nifty is not None and len(_nifty) > 21) else 0.0
        _strategy = MTFSwingScanXDhanStrategy()
        _mtf_picks = []

        for _sym in LARGE_CAP_UNIVERSE[:20]:  # Cap at 20 for speed during EOD run
            _csym = _sym.replace(".NS", "")
            try:
                _df = fetch_ohlcv_angel_first(_sym, days=365, interval="ONE_DAY")
                if _df is None:
                    continue
                _df = _df.dropna(subset=["Close"])
                if _df.empty or len(_df) < 50:
                    continue
                _cmp = float(_df["Close"].iloc[-1])
                _ema20 = float(_df["Close"].ewm(span=20, adjust=False).mean().iloc[-1])
                _ema50 = float(_df["Close"].ewm(span=50, adjust=False).mean().iloc[-1])
                _ema200 = float(_df["Close"].ewm(span=min(200, len(_df)), adjust=False).mean().iloc[-1])
                _adx = compute_adx(_df, 14)
                _ret20 = (_cmp / float(_df["Close"].iloc[-21]) - 1.0) * 100 if len(_df) > 21 else 0.0
                _crs = _ret20 - _nifty_ret_20d
                _sector = STOCK_SECTOR_MAP.get(_csym, "")
                _sector_ok, _ = is_sector_in_uptrend(_sector) if _sector else (True, "")
                if not _sector_ok:
                    continue
                _eb = {
                    "symbol": _csym,
                    "price": {"live": _cmp, "close": _cmp, "day_open": float(_df["Open"].iloc[-1]), "day_high": float(_df["High"].iloc[-1]), "day_low": float(_df["Low"].iloc[-1])},
                    "technicals": {"ema_20": _ema20, "ema_50": _ema50, "ema_200": _ema200, "adx": _adx, "crs_vs_nifty": _crs, "swing_low": float(_df["Low"].iloc[-10:].min()), "swing_high": float(_df["High"].iloc[-10:].max())},
                    "fundamentals": {"market_cap_cr": 50000.0},
                    "support_resistance": {"swing_low": float(_df["Low"].iloc[-10:].min()), "swing_high": float(_df["High"].iloc[-10:].max())}
                }
                _sig = _strategy.evaluate(_eb)
                if _sig.triggered:
                    _mtf_picks.append({"symbol": _csym, "cmp": _cmp, "crs": _crs, "adx": _adx, "sector": _sector or "Sector Leader", "signal": _sig})
            except Exception:
                continue

        results["mtf_picks"] = _mtf_picks
        # Persist latest_watchlist.json so gap_check.py has next-morning 09:20 levels
        try:
            wl_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "latest_watchlist.json")
            wl_items = [
                {
                    "symbol": p["symbol"],
                    "cmp": p["cmp"],
                    "stop_loss": getattr(p["signal"], "stop_loss", round(p["cmp"] * 0.94, 2)),
                    "target_1": getattr(p["signal"], "target_1", round(p["cmp"] * 1.08, 2)),
                    "target_2": getattr(p["signal"], "target_2", round(p["cmp"] * 1.15, 2)),
                    "sector": p.get("sector", "Sector Leader"),
                }
                for p in _mtf_picks
            ]
            with open(wl_path, "w", encoding="utf-8") as f_wl:
                json.dump({"generated_at": datetime.now(IST).isoformat(), "watchlist": wl_items}, f_wl, indent=2)
        except Exception:
            pass
        logger.info(f"  -> {len(_mtf_picks)} MTF qualifying stocks found")
    except Exception as e:
        err = f"MTF scan error: {e}"
        logger.error(f"  FAIL: {err}")
        results["errors"].append(err)
        results["mtf_picks"] = []

    # ── Step 2: Alpha Radar Top-5 Scan ───────────────────────────────────────
    logger.info("[Step 2/4] Running Alpha Radar high-alpha scan...")
    try:
        from alpha_radar import get_alpha_radar_data
        from pre_trade_discipline_gate import default_discipline_gate
        ar_data = get_alpha_radar_data()
        ar_results = ar_data.get("top_picks", [])
        if ar_results:
            evaluated_ar = []
            for pick in ar_results:
                entry_p = float(pick.get("cmp") or pick.get("entry_price") or 100.0)
                sl_p = float(pick.get("stop_loss") or (entry_p * 0.955))
                t1_p = float(pick.get("target_1") or (entry_p * 1.10))
                candidate = {
                    "symbol": pick.get("symbol", ""),
                    "strategy": pick.get("strategy_setup") or "Alpha Radar Momentum",
                    "horizon": pick.get("horizon") or "Swing (3-15 Days)",
                    "entry_price": entry_p,
                    "stop_loss": sl_p,
                    "target_1": t1_p,
                    "confidence": int(pick.get("alpha_score", 70) / 10)
                }
                gate_eval = default_discipline_gate.evaluate_candidate(
                    candidate,
                    open_positions=_live_open_positions,
                    regime_status=regime or None,
                    circuit_breaker_status=_cb_status,
                )
                pick["gate_status"] = gate_eval.get("decision", "REVIEW")
                pick["gate_notes"] = gate_eval.get("violations", [])
                evaluated_ar.append(pick)
            results["alpha_radar_signals"] = evaluated_ar[:5]
            passing = len([p for p in evaluated_ar if p.get("gate_status") == "GO"])
            logger.info(f"  -> {len(ar_results)} alpha setups found ({passing} passed discipline gate)")
        else:
            logger.info("  -> No alpha setups today")
    except Exception as e:
        err = f"Alpha Radar scan error: {e}"
        logger.error(f"  FAIL: {err}")
        results["errors"].append(err)

    # ── Step 3: Paper Trade Price Update & Evening OHLC Catch-Up ─────────────
    logger.info("[Step 3/4] Running full Day OHLC paper trade check & expired momentum review...")
    try:
        from paper_trading_engine import reconcile_paper_trades_day_ohlc
        rec = reconcile_paper_trades_day_ohlc(force=True, auto_reactivate_expired=True)
        exits_list = rec.get("exits_triggered", [])
        readd_list = rec.get("reactivated", [])
        results["paper_trades_updated"] = len(exits_list) + len(readd_list)
        logger.info(f"  -> {len(exits_list)} exit(s), {len(readd_list)} momentum rollover re-added")
    except Exception as e:
        err = f"Paper trade update error: {e}"
        logger.error(f"  FAIL: {err}")
        results["errors"].append(err)

    # ── Step 4: Telegram Digest ───────────────────────────────────────────────
    logger.info("[Step 4/4] Sending Telegram EOD digest...")
    try:
        results["telegram_sent"] = bool(_send_telegram_digest(results, dry_run))
    except Exception as e:
        err = f"Telegram digest error: {e}"
        logger.error(f"  FAIL: {err}")
        results["errors"].append(err)

    end = datetime.now(IST)
    elapsed = (end - start).total_seconds()
    logger.info(f"=== EOD Pipeline completed in {elapsed:.1f}s ===")
    if results["errors"]:
        logger.warning(f"  {len(results['errors'])} error(s) occurred — check logs above")

    return results


def _send_telegram_digest(results: dict, dry_run: bool = False) -> bool:
    """Format and send EOD Watchlist Alert to Telegram."""
    from telegram_alerts import format_watchlist_alert, send_telegram_message
    from paper_trading_engine import get_paper_trading_summary

    # Gather open positions metrics
    summary = get_paper_trading_summary()
    kpis = summary.get("kpis", {})
    open_trades = summary.get("open_trades", [])
    best_sym = "N/A"
    best_pnl_pct = 0.0
    if open_trades:
        best_trade = max(open_trades, key=lambda t: t.get("pnl_percent", 0.0))
        best_sym = best_trade.get("symbol", "N/A")
        best_pnl_pct = best_trade.get("pnl_percent", 0.0)

    open_pos_summary = {
        "open_count": kpis.get("open_trades_count", 0),
        "best_symbol": best_sym,
        "best_pnl_pct": best_pnl_pct,
        "unrealized_net_pnl": kpis.get("unrealized_net_pnl", 0.0)
    }

    # Format MTF signals
    mtf_picks = results.get("mtf_picks", [])
    signals_for_alert = []
    for p in mtf_picks:
        s = p.get("signal")
        signals_for_alert.append({
            "symbol": p.get("symbol"),
            "cmp": p.get("cmp"),
            "stop_loss": getattr(s, "stop_loss", p.get("cmp") * 0.94),
            "target_1": getattr(s, "target_1", p.get("cmp") * 1.08),
            "target_2": getattr(s, "target_2", p.get("cmp") * 1.15),
            "adx": p.get("adx", 25.0),
            "crs": p.get("crs", 0.0),
            "sector": p.get("sector", "Sector Leader"),
            "late_entry_warning": p.get("late_entry_warning", False)
        })

    # Fallback to Bharat Trader / Alpha Radar if no MTF picks
    if not signals_for_alert:
        for bt in results.get("bharat_trader_signals", [])[:3]:
            sig = bt.get("signal")
            signals_for_alert.append({
                "symbol": bt.get("symbol"),
                "cmp": bt.get("cmp", 100.0),
                "stop_loss": getattr(sig, "stop_loss", bt.get("cmp", 100.0) * 0.95),
                "target_1": getattr(sig, "target_1", bt.get("cmp", 100.0) * 1.10),
                "target_2": getattr(sig, "target_2", bt.get("cmp", 100.0) * 1.18),
                "adx": 24.0,
                "crs": bt.get("rs_vs_nifty_pct", 0.0),
                "sector": "Momentum",
                "late_entry_warning": False
            })

    message = format_watchlist_alert(
        signals=signals_for_alert,
        market_regime=results.get("market_regime"),
        open_positions_summary=open_pos_summary,
        account_capital=20000.0
    )

    if dry_run:
        logger.info(f"  [DRY RUN] Telegram message preview:\n{message}")
        return False

    sent = send_telegram_message(message)
    if sent:
        logger.info("  -> Telegram watchlist alert sent successfully")
    else:
        logger.warning("  -> Telegram watchlist alert delivery failed")
    return bool(sent)


def run_daemon():
    """Run as a scheduled daemon — fires at 3:35 PM IST on market days."""
    try:
        import schedule
        import time
        HAS_SCHEDULE = True
    except ImportError:
        HAS_SCHEDULE = False

    if HAS_SCHEDULE:
        logger.info("Daemon mode: scheduling EOD pipeline at 15:35 IST every weekday")

        def scheduled_job():
            if is_market_day():
                run_pipeline()
            else:
                logger.info("Not a market day — skipping pipeline")

        for day in ["monday", "tuesday", "wednesday", "thursday", "friday"]:
            getattr(schedule.every(), day).at("15:35").do(scheduled_job)

        logger.info("Daemon running. Press Ctrl+C to stop.")
        try:
            while True:
                schedule.run_pending()
                time.sleep(30)
        except KeyboardInterrupt:
            logger.info("Daemon stopped.")
    else:
        logger.warning("'schedule' package not installed. Run: pip install schedule")
        logger.info("Running pipeline once immediately instead.")
        run_pipeline()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="EOD Automated Trading Pipeline")
    parser.add_argument("--daemon", action="store_true",
                        help="Run as scheduled daemon at 3:35 PM IST")
    parser.add_argument("--dry-run", action="store_true",
                        help="Run pipeline but do not send Telegram")
    args = parser.parse_args()

    if args.daemon:
        run_daemon()
    else:
        result = run_pipeline(dry_run=args.dry_run)
        sys.exit(1 if result["errors"] else 0)

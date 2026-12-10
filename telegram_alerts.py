"""
telegram_alerts.py — Formatter & Dispatcher for Autonomous Trading Alerts
========================================================================
Supports:
1. 3:35 PM EOD Watchlist Alert (Signals, Entry Zones, SL, T1, T2, Sizing for ₹20k account)
2. 09:20 AM Market Open Gap-Check Alert (SGX/Nifty open, CONFIRM BUY vs SKIP TODAY)
3. Intraday Live Trigger Alert (T1 Hit, T2 Hit, Stop-Loss Hit)
4. 12:30 PM Midday Entry Recheck Alert (when waking up at 1 PM)
"""

import os
import sys
import json
import html
import logging
import urllib.request
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Any, Optional

logger = logging.getLogger("telegram_alerts")
IST = timezone(timedelta(hours=5, minutes=30))

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def load_env_credentials():
    """Load TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID from .env if not in os.environ."""
    env_file = os.path.join(BASE_DIR, ".env")
    if os.path.exists(env_file):
        with open(env_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip().strip("'\"")
                    if k and k not in os.environ:
                        os.environ[k] = v


load_env_credentials()


def send_telegram_message(html_text: str, dry_run: bool = False) -> bool:
    """Send HTML-formatted text to Telegram."""
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()

    if not bot_token or not chat_id:
        logger.warning("[Telegram] Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID in environment.")
        return False

    if dry_run:
        print("\n--- [TELEGRAM DRY RUN PREVIEW] ---")
        print(html_text)
        print("----------------------------------\n")
        return True

    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = json.dumps({
        "chat_id": int(chat_id) if chat_id.lstrip("-").isdigit() else chat_id,
        "text": html_text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True
    }).encode("utf-8")

    try:
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("ok"):
                logger.info("[Telegram] Alert successfully delivered.")
                return True
            else:
                logger.error(f"[Telegram] Delivery failed: {data}")
                return False
    except Exception as e:
        safe_err = str(e).replace(bot_token, "***") if bot_token else str(e)
        logger.error(f"[Telegram] Network error sending alert: {safe_err}")
        return False


def format_watchlist_alert(
    signals: List[Dict[str, Any]],
    market_regime: Optional[Dict[str, Any]] = None,
    open_positions_summary: Optional[Dict[str, Any]] = None,
    account_capital: float = 20000.0
) -> str:
    """
    Format the 3:35 PM EOD Watchlist Alert.
    Calculates exact share quantity for ₹20,000 capital (max risk cap 1.5-2.0%).
    """
    date_str = datetime.now(IST).strftime("%d %b %Y")
    lines = [
        f"📋 <b>WATCHLIST — {date_str}</b>",
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    ]

    regime_name = "BULL_EXPANSION"
    nifty_chg = "+0.4%"
    if market_regime:
        regime_name = market_regime.get("regime", "CONFIRMED_UPTREND")
        nifty_chg = f"{market_regime.get('nifty_day_change_pct', 0.0):+.2f}%"

    lines.append(f"<b>Market:</b> {html.escape(str(regime_name))} | Nifty: <b>{nifty_chg}</b>\n")

    if not signals:
        lines.append("🔔 <b>0 Signals Found Today</b>")
        lines.append("<i>Market conditions did not produce high-conviction breakout setups meeting all 5 MTF filters. Cash is protected.</i>")
    else:
        lines.append(f"🔔 <b>{len(signals)} Signals Found (Top Priority):</b>\n")

        for idx, s in enumerate(signals[:5], 1):
            sym = html.escape(str(s.get("symbol", "UNKNOWN")))
            cmp = float(s.get("cmp", 0.0))
            entry_low = round(cmp * 0.998, 1)
            entry_high = round(cmp * 1.006, 1)
            sl = float(s.get("stop_loss", cmp * 0.94))
            t1 = float(s.get("target_1", cmp * 1.08))
            t2 = float(s.get("target_2", cmp * 1.15))

            risk_pct = abs((cmp - sl) / cmp * 100) if cmp > 0 else 5.0
            t1_pct = ((t1 - cmp) / cmp * 100) if cmp > 0 else 8.0
            t2_pct = ((t2 - cmp) / cmp * 100) if cmp > 0 else 15.0

            adx = float(s.get("adx", 25.0))
            crs = float(s.get("crs", 5.0))
            sector = html.escape(str(s.get("sector", "Sector Leader")))
            base_status = "✅ Fresh Breakout" if not s.get("late_entry_warning", False) else "⚠️ Extended Base"

            # Position sizing for ₹20,000 account (Max ₹400 risk = 2% risk cap)
            max_risk_inr = account_capital * 0.02
            risk_per_share = max(cmp - sl, 1.0)
            qty = max(1, int(max_risk_inr / risk_per_share))
            # MTF 4x margin check: position value cannot exceed ₹40,000 (2 trades max)
            pos_val = qty * cmp
            if pos_val > 40000.0:
                qty = max(1, int(40000.0 / cmp))
                pos_val = qty * cmp

            margin_req = pos_val / 4.0  # Dhan MTF 4x
            rr = f"1:{(t1 - cmp) / max(cmp - sl, 0.01):.1f}"

            lines.append(f"<b>#{idx} {sym}</b>")
            lines.append(f"   Entry Zone: ₹{entry_low:,.1f} – ₹{entry_high:,.1f}")
            lines.append(f"   SL: ₹{sl:,.1f} (-{risk_pct:.1f}%) | T1: ₹{t1:,.1f} (+{t1_pct:.1f}%) | T2: ₹{t2:,.1f} (+{t2_pct:.1f}%)")
            lines.append(f"   ADX: {adx:.1f} | CRS vs Nifty: <b>{crs:+.2f}%</b> | Sector: {sector}")
            lines.append(f"   Base: {base_status} | R:R {rr}")
            lines.append(f"   👉 <b>Sizing (₹20k Account):</b> {qty} shares (Margin: ₹{margin_req:,.0f} | Risk: ₹{risk_per_share*qty:,.0f})\n")

    lines.append("⚠️ <b>Confirm at market open tomorrow before buying.</b>")
    lines.append("   <i>Bot will automatically send GO / SKIP at 09:20 AM IST.</i>")
    lines.append("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")

    if open_positions_summary:
        open_cnt = open_positions_summary.get("open_count", 0)
        best_sym = open_positions_summary.get("best_symbol", "N/A")
        best_pnl = open_positions_summary.get("best_pnl_pct", 0.0)
        unrealized = open_positions_summary.get("unrealized_net_pnl", 0.0)
        lines.append(f"📊 <b>Open Positions:</b> {open_cnt} | <b>Best:</b> {best_sym} ({best_pnl:+.1f}%)")
        lines.append(f"   Unrealized PnL: <b>₹{unrealized:+,.2f}</b>")

    return "\n".join(lines)


def format_gap_check_alert(
    gap_results: List[Dict[str, Any]],
    nifty_open_pct: float = 0.0,
    nifty_cmp: float = 0.0,
    vix: float = 13.5
) -> str:
    """Format the 09:20 AM IST Market Open Gap-Check Alert."""
    date_str = datetime.now(IST).strftime("%d %b %Y")
    lines = [
        f"✅ <b>MARKET OPEN CHECK — {date_str}</b>",
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
        f"Nifty 50 Open: <b>{nifty_open_pct:+.2f}%</b> (Level: {nifty_cmp:,.1f})",
        f"India VIX: <b>{vix:.1f}</b> ({'Normal / Safe' if vix < 18 else 'High Volatility ⚠️'})",
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
    ]

    if not gap_results:
        lines.append("<i>No active watchlist setups were scheduled for gap verification today.</i>")
    else:
        for idx, item in enumerate(gap_results, 1):
            sym = item.get("symbol", "UNKNOWN")
            open_p = float(item.get("open_price", 0.0))
            prev_close = float(item.get("prev_close", 0.0))
            gap_pct = float(item.get("gap_pct", 0.0))
            status = item.get("status", "SKIP")  # CONFIRM, CAUTION, SKIP
            recommended_limit = float(item.get("recommended_limit", open_p))
            qty = item.get("qty", 1)
            reason = item.get("reason", "")

            if status == "CONFIRM":
                badge = "✅ <b>CONFIRM BUY</b>"
                action_text = f"→ Place limit order <b>₹{recommended_limit:,.1f}</b> (Qty: {qty}) on Dhan/Angel One app now"
            elif status == "CAUTION":
                badge = "⚠️ <b>LIMIT BUY ONLY</b>"
                action_text = f"→ Gap is +{gap_pct:.1f}%. Do NOT use market order. Place strict limit at ₹{recommended_limit:,.1f}"
            else:
                badge = "❌ <b>SKIP TODAY</b>"
                action_text = f"→ {reason}. Setup broken / high gap risk. Do not enter."

            lines.append(f"<b>#{idx} {sym}</b>: Opened ₹{open_p:,.1f} (Gap <b>{gap_pct:+.2f}%</b>) {badge}")
            lines.append(f"   {action_text}\n")

    lines.append("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
    lines.append("⏰ <i>Next intraday update if any position touches Target 1, Target 2, or SL.</i>")
    return "\n".join(lines)


def format_live_trigger_alert(
    symbol: str,
    trigger_type: str,  # T1_HIT, T2_HIT, SL_HIT
    ltp: float,
    entry_price: float,
    target_1: float,
    target_2: float,
    stop_loss: float,
    pnl_pct: float,
    qty: int
) -> str:
    """Format instant intraday alert when a stock touches T1, T2, or SL."""
    now_time = datetime.now(IST).strftime("%H:%M IST")

    if trigger_type == "T1_HIT":
        header = f"🎯 <b>TARGET 1 HIT — {symbol}</b> ({now_time})"
        desc = (
            f"LTP ₹{ltp:,.1f} reached Target 1 (₹{target_1:,.1f}, <b>+{pnl_pct:.1f}%</b>)!\n\n"
            f"👉 <b>RECOMMENDED ACTION:</b>\n"
            f"  1. <b>Book 50% profit</b> ({max(1, qty // 2)} shares) on Dhan/Angel app now.\n"
            f"  2. <b>Trail Stop-Loss to Breakeven</b> (₹{entry_price:,.1f}) for remaining runner.\n"
            f"  3. Risk is now ZERO on this trade! 🚀"
        )
    elif trigger_type == "T2_HIT":
        header = f"🏆 <b>TARGET 2 HIT — {symbol}</b> ({now_time})"
        desc = (
            f"LTP ₹{ltp:,.1f} achieved Full Target 2 (₹{target_2:,.1f}, <b>+{pnl_pct:.1f}%</b>)!\n\n"
            f"👉 <b>RECOMMENDED ACTION:</b>\n"
            f"  1. <b>Book remaining 50% position</b> and complete exit.\n"
            f"  2. Or trail aggressively below today's low if aiming for a mega-runner."
        )
    elif trigger_type == "SL_HIT":
        header = f"🔴 <b>STOP-LOSS TRIGGERED — {symbol}</b> ({now_time})"
        desc = (
            f"LTP ₹{ltp:,.1f} broke Stop-Loss (₹{stop_loss:,.1f}, <b>{pnl_pct:.1f}%</b>).\n\n"
            f"👉 <b>RECOMMENDED ACTION:</b>\n"
            f"  1. <b>Exit position immediately</b> on your broker app.\n"
            f"  2. Capital protection first. Total loss kept under strictly defined 2% risk cap."
        )
    else:
        header = f"🔔 <b>TRADE ALERT — {symbol}</b> ({now_time})"
        desc = f"LTP: ₹{ltp:,.1f} | PnL: {pnl_pct:+.1f}%"

    return f"{header}\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n{desc}\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"


def format_midday_check_alert(checked_signals: List[Dict[str, Any]]) -> str:
    """Format 12:30 PM IST midday check for waking up late around 1 PM."""
    date_str = datetime.now(IST).strftime("%d %b %Y %H:%M IST")
    lines = [
        f"☀️ <b>MIDDAY TRADE STATUS — {date_str}</b>",
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
        "<i>For users checking the market at lunchtime (1:00 PM):</i>\n"
    ]

    for s in checked_signals:
        sym = s.get("symbol")
        ltp = float(s.get("ltp", 0.0))
        entry_low = float(s.get("entry_low", 0.0))
        entry_high = float(s.get("entry_high", 0.0))
        in_zone = entry_low <= ltp <= entry_high
        action = s.get("status", "ACTIVE")

        if in_zone and action == "CONFIRM":
            msg = f"✅ Still in entry zone (₹{entry_low:,.1f}–₹{entry_high:,.1f}) → Valid to buy now"
        elif ltp > entry_high:
            msg = f"⚠️ Moved above zone (+{((ltp-entry_high)/entry_high)*100:.1f}%) → Do not chase"
        else:
            msg = f"❌ Below zone → Stand by / wait"

        lines.append(f"• <b>{sym}</b>: LTP ₹{ltp:,.1f} | {msg}")

    lines.append("\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
    return "\n".join(lines)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Telegram Alert Dispatcher & Formatter")
    parser.add_argument("--dry-run", action="store_true", help="Print preview without sending to Telegram")
    parser.add_argument("--test-msg", action="store_true", help="Send sample alert to test Telegram connection")
    args = parser.parse_args()

    sample_signals = [
        {
            "symbol": "SBIN",
            "cmp": 1165.10,
            "stop_loss": 1078.90,
            "target_1": 1260.60,
            "target_2": 1334.50,
            "adx": 28.4,
            "crs": 8.19,
            "sector": "Banking",
            "late_entry_warning": False
        },
        {
            "symbol": "LT",
            "cmp": 3512.00,
            "stop_loss": 3340.00,
            "target_1": 3720.00,
            "target_2": 3950.00,
            "adx": 26.2,
            "crs": 6.45,
            "sector": "Capital Goods",
            "late_entry_warning": False
        }
    ]

    text = format_watchlist_alert(
        sample_signals,
        market_regime={"regime": "CONFIRMED_UPTREND", "nifty_day_change_pct": 0.42},
        open_positions_summary={"open_count": 17, "best_symbol": "RADICO", "best_pnl_pct": 6.11, "unrealized_net_pnl": 3805.10}
    )

    if args.test_msg:
        ok = send_telegram_message(text, dry_run=args.dry_run)
        print(f"Test message sent: {ok}")
    else:
        print(text)

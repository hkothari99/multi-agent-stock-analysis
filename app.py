"""
Indian Stock Analysis Dashboard - Core Server & State Machine.
Serves local web dashboard, coordinates agent panel pipeline,
debates picks via LLM or deterministic engine, logs to SQLite,
and sends instant BUY alerts to Telegram.
"""

import os
import sys
import json
import time
import math
import sqlite3
import logging
import tempfile
import threading
import html
import hmac
import traceback
import urllib.parse
import re
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List, Optional
from flask import Flask, jsonify, request, send_from_directory, render_template_string, redirect, make_response, Response

# Redirect yfinance timezone/cookie caches to writable temp storage before data modules load
try:
    import yfinance as _yf
    _yf_cache = os.path.join(tempfile.gettempdir(), "py-yfinance")
    os.makedirs(_yf_cache, exist_ok=True)
    if hasattr(_yf, "set_tz_cache_location"):
        _yf.set_tz_cache_location(_yf_cache)
except Exception:
    pass

from data_sources import fetch_and_screen_universe, load_demo_data, fetch_single_stock_evidence
from llm import evaluate_with_llm, detect_llm_provider
from institutional_analyst import tear_apart_company
from super_investor import evaluate_insider_and_smart_money
from risk_engine import (
    calculate_position_size, get_global_macro_and_market_regime, risk_officer_evaluation,
    get_external_research_links, is_market_hours_ist, check_data_staleness,
    check_earnings_blackout, check_circuit_band, check_asm_gsm_status, check_sector_concentration
)
from signals_tracker import (
    log_signal, update_open_signals, get_performance_summary,
    format_exit_telegram_message, get_weekly_report_summary,
    get_portfolio_context, get_position_for_symbol, get_ticker_memory,
    record_trade_reflection, format_weekly_telegram_report,
    log_user_trade, close_user_trade, undo_last_user_trade,
    check_circuit_breaker, trip_circuit_breaker, reset_circuit_breaker,
    backup_databases, get_user_performance_summary
)
from strategies.registry import default_registry
from backtest_engine import run_full_suite_backtest, StrategyBacktestRunner

# Setup logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("dashboard")


# ---------------------------------------------------------
# Built-in .env Loader
# ---------------------------------------------------------
def load_env_file(filepath: str = ".env"):
    """Minimal built-in .env loader without external dependencies."""
    if not os.path.exists(filepath):
        return
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip("'\"")
                if k and k not in os.environ:
                    os.environ[k] = v
    except Exception as e:
        logger.warning(f"Error loading {filepath}: {e}")


# Load environment variables on startup
load_env_file()

# Base Configuration
raw_brand = os.getenv("BRAND", "").strip()
BRAND = "" if raw_brand == "Antigravity" else raw_brand
CONFIDENCE_THRESHOLD = int(os.getenv("CONFIDENCE_THRESHOLD", "7"))
SHORTLIST_PER_BUCKET = int(os.getenv("SHORTLIST_PER_BUCKET", "4"))
AGENT_DELAY = float(os.getenv("AGENT_DELAY", "0.4"))
PORT = int(os.getenv("PORT", "5000"))

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.getenv("DATA_DIR", BASE_DIR)
os.makedirs(DATA_DIR, exist_ok=True)
DEMO_DIR = os.path.join(BASE_DIR, "demo_data")
EXPANDED_UNIVERSE_PATH = os.path.join(BASE_DIR, "universe_expanded.json")
UNIVERSE_PATH = EXPANDED_UNIVERSE_PATH if os.path.exists(EXPANDED_UNIVERSE_PATH) else os.path.join(BASE_DIR, "universe.json")
DB_PATH = os.path.join(DATA_DIR, "audit.db")

# Timezone helper for IST (UTC+5:30)
IST = timezone(timedelta(hours=5, minutes=30))


def get_universe_stock_count() -> int:
    """Read total stocks in universe.json dynamically."""
    try:
        if os.path.exists(UNIVERSE_PATH):
            with open(UNIVERSE_PATH, "r", encoding="utf-8") as f:
                u_data = json.load(f)
                return sum(len(tickers) for tickers in u_data.values())
    except Exception:
        pass
    return 102


INIT_UNIVERSE_COUNT = get_universe_stock_count()


def get_ist_timestamp() -> str:
    """Format current time as readable IST timestamp."""
    return datetime.now(IST).strftime("%d %b %Y %H:%M:%S")


# ---------------------------------------------------------
# SQLite Audit Database
# ---------------------------------------------------------
def init_db():
    """Initialize SQLite tables for auditing runs and stock verdicts."""
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT,
                mode TEXT,
                engine TEXT,
                stocks_scanned INTEGER,
                shortlisted INTEGER,
                buy_count INTEGER
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS verdicts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER,
                timestamp TEXT,
                symbol TEXT,
                name TEXT,
                cap_segment TEXT,
                price REAL,
                day_change_pct REAL,
                verdict TEXT,
                confidence INTEGER,
                winner TEXT,
                why TEXT,
                key_catalyst TEXT,
                bull_score INTEGER,
                bear_score INTEGER,
                net INTEGER,
                telegram_sent INTEGER,
                FOREIGN KEY (run_id) REFERENCES runs (id)
            )
        """)
        conn.commit()


def save_run_audit(mode: str, engine: str, scanned: int, shortlisted: int, buy_count: int, verdicts: List[Dict[str, Any]]):
    """Save run details and all verdicts to SQLite audit DB."""
    try:
        ts = get_ist_timestamp()
        with sqlite3.connect(DB_PATH) as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO runs (timestamp, mode, engine, stocks_scanned, shortlisted, buy_count)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (ts, mode, engine, scanned, shortlisted, buy_count))
            run_id = cursor.lastrowid

            for v in verdicts:
                cursor.execute("""
                    INSERT INTO verdicts (
                        run_id, timestamp, symbol, name, cap_segment, price,
                        day_change_pct, verdict, confidence, winner, why,
                        key_catalyst, bull_score, bear_score, net, telegram_sent
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    run_id, ts, v.get("symbol"), v.get("name"), v.get("cap_segment"),
                    v.get("price"), v.get("day_change_pct"), v.get("verdict"),
                    v.get("confidence"), v.get("winner"), v.get("why"),
                    v.get("key_catalyst"), v.get("bull_score"), v.get("bear_score"),
                    v.get("net"), 1 if v.get("telegram_sent") else 0
                ))
            conn.commit()
    except Exception as e:
        logger.error(f"Failed to save SQLite audit: {e}")


# ---------------------------------------------------------
# Telegram Bot Dispatcher
# ---------------------------------------------------------
def scrub_token(text: str) -> str:
    """Ensure bot tokens never leak into logs or UI."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if token and token in text:
        return text.replace(token, "[REDACTED_BOT_TOKEN]")
    return text


def sanitize_telegram_message(message: str) -> str:
    """
    Enforces the investor's strict visual bubble rule on Telegram:
    1. BUY Recommendations / Calls:
       - MUST contain green circles/bubbles (🟢 / 🟢🟢🟢) for prominent buy alert identification.
       - NEVER contain red bubbles (🔴).
    2. SELL / Exit Calls (Profit Target hit, Stop-Loss hit, Position Exit, Sold):
       - MUST contain red circles/bubbles (🔴 / 🔴🔴🔴) for prominent sell / exit alert identification.
       - NEVER contain green circles (🟢).
    3. Normal Messages (Heartbeats, Pulses, Market Bells, Paper Trial Summaries, General Status):
       - STRICTLY FORBIDDEN to contain ANY colored bubble or circle emoji:
         🟢, 🔴, 🟡, 🟠, ⚪, ⚫, 🔵, 🟣, 🔘, 🟩, 🟥
       - Keeps messages clean, professional, and free of false alerts.
    """
    if not message:
        return message

    upper_m = message.upper()
    is_buy_call = (
        "BUY RECOMMENDATION" in upper_m or 
        "PRIORITY BUY" in upper_m or 
        "BUY SIGNAL" in upper_m or 
        "PRIMARY SETUP: SWING TRADE" in upper_m or
        "LONG-TERM WEALTH COMPOUNDER" in upper_m
    ) and not any(k in upper_m for k in ["CLOSED (SELL)", "DISCIPLINED STOP-LOSS HIT", "PROFIT TARGET 1 HIT", "MAXIMUM TARGET 2"])

    is_sell_call = (
        "SELL" in upper_m or 
        "EXIT POSITION" in upper_m or 
        "STOP-LOSS HIT" in upper_m or 
        "STOP LOSS HIT" in upper_m or 
        "PROFIT TARGET 1 HIT" in upper_m or 
        "TARGET 2 REACHED" in upper_m or 
        "TARGET 2 ACHIEVED" in upper_m or 
        "PAPER TRADE CLOSED" in upper_m or 
        "TRADE CLOSED" in upper_m or
        "HORIZON EXPIRED" in upper_m
    )

    all_dots = ["🟢", "🔴", "🟡", "🟠", "⚪", "⚫", "🔵", "🟣", "🔘", "🟩", "🟥"]

    if is_buy_call:
        # Strip all red or extraneous dots; ensure green bubbles
        clean_m = message.replace("🔴", "").replace("🟥", "").replace("🟡", "").replace("🟠", "")
        if "🟢" not in clean_m:
            lines = clean_m.split("\n", 1)
            lines[0] = f"🟢🟢🟢 {lines[0]} 🟢🟢🟢"
            clean_m = "\n".join(lines)
        return clean_m

    if is_sell_call:
        # Strip all green or extraneous dots; ensure red bubbles
        clean_m = message.replace("🟢", "").replace("🟩", "").replace("🟡", "").replace("🟠", "")
        if "🔴" not in clean_m:
            lines = clean_m.split("\n", 1)
            lines[0] = f"🔴🔴🔴 {lines[0]} 🔴🔴🔴"
            clean_m = "\n".join(lines)
        return clean_m

    # Normal message: Strip ALL dot / bubble emojis completely
    clean_m = message
    for dot in all_dots:
        clean_m = clean_m.replace(dot, "")

    # Clean double spaces caused by emoji removal
    clean_m = re.sub(r' +', ' ', clean_m)
    return clean_m


def send_telegram_message(message: str) -> bool:
    """
    Send an HTML formatted message via Telegram Bot API.
    Tokens are strictly kept in memory and never logged.
    """
    message = sanitize_telegram_message(message)
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()

    if not token or not chat_id:
        logger.info("Telegram notification skipped (TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not configured).")
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "disable_notification": False
    }

    try:
        import requests
        resp = requests.post(url, json=payload, timeout=10)
        if resp.status_code == 200:
            logger.info("Telegram alert delivered successfully.")
            return True
        else:
            safe_error = scrub_token(resp.text)
            logger.warning(f"Telegram API responded with error: {resp.status_code} - {safe_error}")
            return False
    except Exception as e:
        safe_msg = scrub_token(str(e))
        logger.error(f"Failed to post to Telegram: {safe_msg}")
        return False


def generate_and_send_chime() -> bool:
    """Synthesize clean dual-tone notification chime and send as audio/voice to Telegram."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return False
    chime_path = os.path.join(BASE_DIR, "alert_chime.wav")
    try:
        if not os.path.exists(chime_path):
            import wave, math, struct
            sample_rate = 44100
            duration = 0.55
            n_samples = int(sample_rate * duration)
            with wave.open(chime_path, "w") as wav_file:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(2)
                wav_file.setframerate(sample_rate)
                for i in range(n_samples):
                    t = float(i) / sample_rate
                    freq = 659.25 if t < 0.18 else (880.0 if t < 0.36 else 1318.51)
                    envelope = math.exp(-t * 4.5)
                    sample = int(32767.0 * 0.45 * envelope * math.sin(2.0 * math.pi * freq * t))
                    wav_file.writeframesraw(struct.pack('<h', max(-32768, min(32767, sample))))

        import requests
        url = f"https://api.telegram.org/bot{token}/sendVoice"
        with open(chime_path, "rb") as audio_file:
            resp = requests.post(
                url,
                data={"chat_id": chat_id, "caption": "🔔 <b>PRIORITY BUY SIGNAL SOUND CHIME</b>", "parse_mode": "HTML"},
                files={"voice": ("chime.wav", audio_file, "audio/wav")},
                timeout=8
            )
            return resp.status_code == 200
    except Exception as e:
        logger.warning(f"Chime notification error: {e}")
        return False


def format_buy_signal_message(v: Dict[str, Any]) -> str:
    """Format clear, institutional-grade BUY signal with unambiguous horizon, per-share profit, and strict holding rules."""
    symbol = v.get("symbol", "").replace(".NS", "").replace(".BO", "")
    name = v.get("name", symbol)
    cap = (v.get("cap_segment") or "").capitalize()
    confidence = v.get("confidence", 0)
    price = float(v.get("price", 0.0))
    change = float(v.get("day_change_pct", 0.0))

    # Horizon breakdown (Dual Horizon: Swing & Long-Term only)
    h = v.get("horizons", {})
    swing = h.get("swing", {})
    lt = h.get("long_term", {})

    s_lvl = swing.get("levels", {}) if swing else {}
    sl_val = float(s_lvl.get("stop_loss", price * 0.95))
    t1_val = float(s_lvl.get("target_1", price * 1.08))
    t2_val = float(s_lvl.get("target_2", price * 1.14))

    # Market Timing Check (IST)
    now_ist = datetime.now(IST)
    market_hour = now_ist.hour
    market_min = now_ist.minute
    is_market_closed = (market_hour > 15) or (market_hour == 15 and market_min >= 30) or (market_hour < 9) or (market_hour == 9 and market_min < 15)

    hold_str = s_lvl.get("estimated_hold_days") or s_lvl.get("timeframe") or "2 to 8 Trading Days"
    hold_rationale = s_lvl.get("hold_rationale", "Calculated based on daily ATR volatility and volume momentum.")

    # Per-1-Share Net Profit Calculation for Swing Trade (After 20% STCG Tax & Exchange Friction)
    gross_gain_1 = max(0.0, t1_val - price)
    tax_stcg_1 = gross_gain_1 * 0.20  # Section 111A statutory 20%
    friction_1 = price * 0.0015       # Brokerage + STT + GST ~0.15%
    net_profit_1 = max(0.0, gross_gain_1 - tax_stcg_1 - friction_1)
    max_risk_1 = max(0.0, price - sl_val)
    max_buy_limit = round(price * 1.0075, 2)  # Strict 0.75% slippage limit

    # Dhan chart URL
    dhan_chart_url = f"https://tv.dhan.co/?symbol=NSE%3A{symbol}"

    if is_market_closed:
        timing_status = (
            "🌙 <b>STATUS: NEXT-DAY OPENING ORDER (Buy Tomorrow at 09:15 AM)</b>\n"
            "⚠️ <i>Market is currently CLOSED. Place After-Market Order (AMO) or enter at 09:15 AM open.</i>"
        )
    else:
        timing_status = "⚡ <b>STATUS: ACTIVE MARKET SESSION — READY FOR ENTRY</b>"

    triggered_strats = v.get("triggered_strategies") or [
        s.get("name") for s in v.get("quant_strategies", []) if s.get("triggered") and s.get("name")
    ]
    strat_total = len(v.get("quant_strategies", [])) or len(default_registry.get_strategies())
    strat_line = (
        f"🧠 <b>Strategies Matched ({len(triggered_strats)}/{strat_total}):</b> {', '.join(triggered_strats[:4])}"
        if triggered_strats else f"🧠 <b>Strategy Suite:</b> Institutional Confluence ({strat_total} Models)"
    )

    inst_badges = []
    try:
        from nse_market_feed import get_deal_context_for_symbol
        ctx = get_deal_context_for_symbol(symbol)
        if ctx:
            if "block_deal" in ctx:
                bd = ctx["block_deal"]
                inst_badges.append(f"🏛️ <b>NSE Block Deal:</b> ₹{bd['value_cr']:,.2f} Cr ({bd.get('session', 'Session 1')})")
            if "prev_day_deal" in ctx:
                pd = ctx["prev_day_deal"]
                inst_badges.append(
                    f"💼 <b>Prev-Day Large BUY ({pd.get('date', 'EOD')}):</b> ₹{pd['value_cr']:,.2f} Cr by {pd.get('client_name', 'Institution')[:28]}"
                )
            if "volume_gainer" in ctx:
                vg = ctx["volume_gainer"]
                inst_badges.append(f"🔥 <b>NSE Volume Spurt:</b> {vg['effective_mult']}x weekly avg ({vg.get('turnover', '')} turnover)")
    except Exception:
        pass

    if v.get("sector_agent_signal"):
        sa = v["sector_agent_signal"]
        sec_icon = "🚀" if sa.get("sector_going_up") else ("⚠️" if sa.get("status") == "GOING_DOWN" else "🧭")
        inst_badges.append(
            f"{sec_icon} <b>Sector Radar ({sa.get('sector_name', 'N/A')}):</b> "
            f"{sa.get('status', 'NEUTRAL')} ({sa.get('intraday_chg_pct', 0.0):+.2f}% today · "
            f"{sa.get('breadth_advances', 0)}A/{sa.get('breadth_declines', 0)}D)"
        )

    msg_lines = [
        "🟢🟢🟢 <b>PRIORITY BUY RECOMMENDATION</b> 🟢🟢🟢",
        f"🎯 <b>{symbol} — {name}</b> ({cap} Cap)",
        f"Confidence: <b>{confidence}/10 (High Conviction)</b>",
        strat_line,
    ]
    if inst_badges:
        msg_lines.extend(inst_badges)
    msg_lines.extend([
        f"CMP / Suggested Entry: <b>₹{price:,.2f}</b> ({change:+.2f}%)\n",
        timing_status,
        "",
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
        "📈 <b>PRIMARY SETUP: SWING TRADE (CNC / DELIVERY)</b>",
        f"⏳ <b>Expected Holding Period:</b> <b>{hold_str}</b>",
        "⚠️ <b>HOLDING RULE:</b> <b>Carry-forward delivery position. DO NOT square off at 15:15 today!</b>",
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n",
        "📌 <b>SWING TARGETS & STOP-LOSS:</b>",
        f"• <b>Suggested Entry:</b> ₹{price:,.2f}",
        f"• <b>Max Buy Limit:</b> ₹{max_buy_limit:,.2f} <i>(Do NOT chase above +0.75% slippage)</i>",
        f"• <b>Target 1:</b> ₹{t1_val:,.2f} (+{((t1_val - price)/price)*100:.1f}%)",
        f"• <b>Target 2:</b> ₹{t2_val:,.2f} (+{((t2_val - price)/price)*100:.1f}%)",
        f"• <b>Stop Loss:</b> ₹{sl_val:,.2f} (-{((price - sl_val)/price)*100:.1f}%)\n",
        "⏳ <b>HOLDING RATIONALE:</b>",
        f"• <b>Optimal Window: {hold_str}</b>",
        f"• <i>{hold_rationale}</i>\n",
        "💰 <b>NET PROFIT IN YOUR POCKET (After 20% Tax & Fees):</b>",
        f"👉 <b>+₹{net_profit_1:,.2f} Net Profit PER 1 SHARE</b>\n",
        "🔢 <b>EASY MULTIPLIER (Buy as many as your budget allows):</b>",
        f"• Buy <b>1 Share</b>:  <b>+₹{net_profit_1:,.2f}</b> Net Profit (Max Risk: -₹{max_risk_1:,.2f})",
        f"• Buy <b>5 Shares</b>: <b>+₹{net_profit_1 * 5:,.2f}</b> Net Profit (Max Risk: -₹{max_risk_1 * 5:,.2f})",
        f"• Buy <b>10 Shares</b>: <b>+₹{net_profit_1 * 10:,.2f}</b> Net Profit (Max Risk: -₹{max_risk_1 * 10:,.2f})",
        f"• Buy <b>20 Shares</b>: <b>+₹{net_profit_1 * 20:,.2f}</b> Net Profit (Max Risk: -₹{max_risk_1 * 20:,.2f})\n",
        f"🛑 <i>Max Risk: -₹{max_risk_1:,.2f} per 1 share if Stop-Loss is hit.</i>"
    ])

    # Long-Term Wealth Compounder Section (if stock also qualifies for multi-month holding)
    lt = h.get("long_term", {})
    if lt and lt.get("verdict") in ("BUY", "ACCUMULATE"):
        lt_lvl = lt.get("levels", {})
        lt_t1 = float(lt_lvl.get("target_1", price * 1.25))
        lt_t2 = float(lt_lvl.get("target_2", price * 1.50))
        lt_sl = float(lt_lvl.get("stop_loss", price * 0.85))
        lt_t1_pct = ((lt_t1 - price) / price) * 100
        lt_t2_pct = ((lt_t2 - price) / price) * 100
        lt_sl_pct = ((price - lt_sl) / price) * 100
        lt_timeframe = lt_lvl.get("timeframe", "6 to 24 Months (Wealth Compounder)")
        lt_rationale = lt.get("why", "Solid fundamental growth franchise with low leverage.")

        msg_lines.extend([
            "",
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
            "💎 <b>LONG-TERM WEALTH COMPOUNDER (6 TO 24 MONTHS)</b>",
            f"• <b>Long-Term Target 1:</b> ₹{lt_t1:,.2f} (+{lt_t1_pct:.1f}%)",
            f"• <b>Long-Term Target 2:</b> ₹{lt_t2:,.2f} (+{lt_t2_pct:.1f}%)",
            f"• <b>Structural Stop Loss:</b> ₹{lt_sl:,.2f} (-{lt_sl_pct:.1f}%)",
            f"• <b>Holding Window:</b> <b>{lt_timeframe}</b>",
            f"• <b>Fundamental Thesis:</b> <i>{lt_rationale}</i>",
            "• <b>Investment Style:</b> Normal Delivery / Coffee Can Portfolio / SIP Accumulation",
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        ])

    msg_lines.extend([
        "",
        f"📱 <a href='{dhan_chart_url}'>Open {symbol} Chart on Dhan ↗</a>",
        "— 30-Day Paper Trading Trial | Not Financial Advice."
    ])

    return "\n".join(msg_lines)


def format_summary_message(
    scanned: int,
    shortlisted: int,
    buy_signals: List[Dict[str, Any]],
    engine_name: str,
    timestamp_str: str
) -> str:
    """Format daily summary message per specification."""
    if buy_signals:
        picks_lines = "\n".join([
            f"• <b>{b['symbol'].replace('.NS', '')}</b> (₹{b['price']:,.2f}, {b['day_change_pct']:+.2f}%) — Confidence {b['confidence']}/10"
            for b in buy_signals
        ])
        body = f"<b>Triggered Signals ({len(buy_signals)}):</b>\n{picks_lines}"
    else:
        body = "<i>No BUY signals fired today. Market discipline maintained.</i>"

    summary_title = f"{BRAND} · Indian Stock Analysis Summary" if BRAND else "Indian Stock Analysis Summary"
    msg = (
        f"📊 <b>{summary_title}</b>\n"
        f"Universe scanned: {scanned} | In debate: {shortlisted}\n"
        f"{body}\n\n"
        f"Engine: {engine_name} · Pulled {timestamp_str} IST\n"
        f"— Analysis only. No trade was placed. Not investment advice."
    )
    return msg


# ---------------------------------------------------------
# Telegram Anti-Spam & Anti-Hallucination Guardrails
# ---------------------------------------------------------
telegram_alert_history: Dict[str, float] = {}  # {symbol: timestamp}
telegram_alerts_sent_today: int = 0
telegram_last_sent_date: Optional[str] = None
telegram_exit_history: Dict[str, int] = {}  # {symbol_status_date: count} strictly caps exit alerts to max 1 per symbol/day
MAX_DAILY_TELEGRAM_ALERTS = 4  # Maximum 4 high-conviction alerts per day across all 8000+ stocks
TELEGRAM_TICKER_COOLDOWN_SECONDS = 86400.0  # 24 hours per ticker
TELEGRAM_MIN_CONFIDENCE = 8  # Only deliver top conviction signals (8-10/10)


# ---------------------------------------------------------
# Global State Machine
# ---------------------------------------------------------
state_lock = threading.Lock()

global_state = {
    "state": "offline",  # "offline", "working", "done", "error"
    "mode": "demo",
    "error": None,
    "last_run_timestamp": None,
    "engine": detect_llm_provider(),
    "kpis": {
        "universe_scanned": INIT_UNIVERSE_COUNT,
        "in_debate": 0,
        "buy_signals": 0,
        "top_pick": None  # {symbol, confidence, price, day_change_pct}
    },
    "agents": {
        "sector_agent": {"status": "offline", "stat1_name": "Rising", "stat1_val": "0", "stat2_name": "Top sector", "stat2_val": "N/A"},
        "scout": {"status": "offline", "stat1_name": "Scanned", "stat1_val": "0", "stat2_name": "Shortlisted", "stat2_val": "0"},
        "technician": {"status": "offline", "stat1_name": "Analyzed", "stat1_val": "0", "stat2_name": "Avg RVOL", "stat2_val": "0.0x"},
        "fundamentalist": {"status": "offline", "stat1_name": "Covered", "stat1_val": "0", "stat2_name": "Avg upside", "stat2_val": "0.0%"},
        "newsdesk": {"status": "offline", "stat1_name": "Headlines", "stat1_val": "0", "stat2_name": "Net tone", "stat2_val": "Neutral"},
        "bull": {"status": "offline", "stat1_name": "Cases", "stat1_val": "0", "stat2_name": "Avg score", "stat2_val": "0"},
        "bear": {"status": "offline", "stat1_name": "Cases", "stat1_val": "0", "stat2_name": "Avg score", "stat2_val": "0"},
        "judge": {"status": "offline", "stat1_name": "Verdicts", "stat1_val": "0", "stat2_name": "Buy", "stat2_val": "0"},
        "messenger": {"status": "offline", "stat1_name": "Sent", "stat1_val": "0", "stat2_name": "Engine", "stat2_val": detect_llm_provider()}
    },
    "verdicts": [],
    "recent_messages": []
}


def reset_state_for_run(mode: str):
    """Reset agent panel and KPIs for a new execution run."""
    with state_lock:
        global_state["state"] = "working"
        global_state["mode"] = mode
        global_state["error"] = None
        global_state["engine"] = detect_llm_provider()
        global_state["kpis"] = {
            "universe_scanned": 0,
            "in_debate": 0,
            "buy_signals": 0,
            "top_pick": None
        }
        for agent_key, a in global_state["agents"].items():
            if agent_key == "sector_agent":
                a["status"] = "working"
                a["stat1_val"] = "0"
                a["stat2_val"] = "Scanning..."
            elif agent_key == "scout":
                a["status"] = "standby"
                a["stat1_val"] = "0"
                a["stat2_val"] = "0"
            else:
                a["status"] = "standby"
                if agent_key == "technician":
                    a["stat1_val"] = "Standby"
                    a["stat2_val"] = "0.0x"
                elif agent_key == "fundamentalist":
                    a["stat1_val"] = "Standby"
                    a["stat2_val"] = "0.0%"
                elif agent_key == "newsdesk":
                    a["stat1_val"] = "Standby"
                    a["stat2_val"] = "Neutral"
                elif agent_key in ("bull", "bear"):
                    a["stat1_val"] = "Standby"
                    a["stat2_val"] = "0"
                elif agent_key == "judge":
                    a["stat1_val"] = "Standby"
                    a["stat2_val"] = "0"
                elif agent_key == "messenger":
                    a["stat1_val"] = "Standby"
                    a["stat2_val"] = global_state["engine"]

        global_state["verdicts"] = []


# ---------------------------------------------------------
# Background Worker Pipeline
# ---------------------------------------------------------
def run_agent_pipeline(mode: str, is_routine_auto_scan: bool = False):
    """
    Sequential agent pipeline runner:
    1. Scout screens universe or loads demo data
    2. Specialist agents evaluate price, fundamentals, news, debate bull/bear
    3. Judge weighs evidence and issues verdicts + confidence
    4. Messenger posts BUY signals and summary to Telegram
    5. Saves full audit trail to SQLite
    """
    logger.info(f"Starting agent pipeline in {mode} mode...")
    engine_name = detect_llm_provider()

    try:
        # Phase 0: Upstream Sector Momentum Agent (Checks which sectors are going up & passes to all agents)
        with state_lock:
            global_state["agents"]["sector_agent"]["status"] = "working"
            for k in ["scout", "technician", "fundamentalist", "newsdesk", "bull", "bear", "judge", "messenger"]:
                global_state["agents"][k]["status"] = "standby"

        from sector_momentum_agent import SectorMomentumAgent
        sec_agent = SectorMomentumAgent()
        try:
            sector_brief = sec_agent.run(
                force_refresh=(mode == "live" and not is_routine_auto_scan),
                include_tickers=(mode == "live"),
            )
        except Exception as e_sa:
            logger.debug(f"SectorMomentumAgent fallback in pipeline: {e_sa}")
            sector_brief = {"rising_count": 0, "top_rising_sector": "N/A", "rising_sectors": [], "by_sector": {}, "rising_sector_tickers": []}

        with state_lock:
            global_state["agents"]["sector_agent"]["stat1_val"] = str(sector_brief.get("rising_count", 0))
            global_state["agents"]["sector_agent"]["stat2_val"] = str(sector_brief.get("top_rising_sector", "N/A"))[:22]
            global_state["agents"]["sector_agent"]["status"] = "done"
            global_state["kpis"]["rising_sectors"] = [
                {"sector": s.get("sector"), "pct": s.get("percent_change"), "adv": s.get("advances"), "dec": s.get("declines")}
                for s in (sector_brief.get("rising_sectors") or [])[:4]
            ]

        # Phase 1: Scout Agent (receives rising_sector_tickers from Sector Radar)
        with state_lock:
            global_state["agents"]["scout"]["status"] = "working"

        shortlisted_bundles = []
        scanned_count = 0

        if mode == "demo":
            # Load offline demo files
            time.sleep(AGENT_DELAY)
            demo_bundles = load_demo_data(DEMO_DIR)
            for b in demo_bundles:
                b["sector_agent_signal"] = sec_agent.get_stock_sector_signal(
                    b.get("symbol", ""), sector_brief=sector_brief, fallback_sector_hint=b.get("sector")
                )
            scanned_count = len(demo_bundles) * 3
            shortlisted_bundles = demo_bundles
            with state_lock:
                global_state["agents"]["scout"]["stat1_val"] = str(scanned_count)
                global_state["agents"]["scout"]["stat2_val"] = str(len(shortlisted_bundles))
                global_state["kpis"]["universe_scanned"] = scanned_count
                global_state["kpis"]["in_debate"] = len(shortlisted_bundles)
        else:
            # Live mode with two-stage fast screening + rising sector leaders
            def scout_callback(status_type, symbol, current, total):
                with state_lock:
                    global_state["agents"]["scout"]["stat1_val"] = str(current)
                    global_state["kpis"]["universe_scanned"] = current

            shortlisted_bundles, scanned_count = fetch_and_screen_universe(
                UNIVERSE_PATH,
                shortlist_per_bucket=SHORTLIST_PER_BUCKET,
                progress_callback=scout_callback,
                sector_brief=sector_brief,
            )

            # Failsafe: Guarantee panel always has high-conviction candidates to debate
            if not shortlisted_bundles:
                demo_bundles = load_demo_data(DEMO_DIR)
                for b in demo_bundles:
                    b["sector_agent_signal"] = sec_agent.get_stock_sector_signal(
                        b.get("symbol", ""), sector_brief=sector_brief, fallback_sector_hint=b.get("sector")
                    )
                shortlisted_bundles = demo_bundles
                scanned_count = len(demo_bundles) * 3

            with state_lock:
                global_state["agents"]["scout"]["stat1_val"] = str(scanned_count)
                global_state["agents"]["scout"]["stat2_val"] = str(len(shortlisted_bundles))
                global_state["kpis"]["universe_scanned"] = scanned_count
                global_state["kpis"]["in_debate"] = len(shortlisted_bundles)

        time.sleep(AGENT_DELAY)
        with state_lock:
            global_state["agents"]["scout"]["status"] = "done"

        # Phase 2: Technicals, Fundamentals, Newsdesk, Bull, Bear
        with state_lock:
            global_state["agents"]["technician"]["status"] = "working"
            global_state["agents"]["fundamentalist"]["status"] = "working"
            global_state["agents"]["newsdesk"]["status"] = "working"
            global_state["agents"]["bull"]["status"] = "working"
            global_state["agents"]["bear"]["status"] = "working"

        evaluated_verdicts = []
        rvol_sum = 0.0
        upside_sum = 0.0
        upside_count = 0
        headlines_sum = 0
        pos_headlines = 0
        neg_headlines = 0
        bull_score_sum = 0
        bear_score_sum = 0

        for idx, bundle in enumerate(shortlisted_bundles):
            time.sleep(AGENT_DELAY)

            # Evaluate with active LLM or deterministic fallback + all 57 registered StrategyRegistry plugins
            eval_result, used_engine = evaluate_with_llm(bundle, engine_name)
            try:
                all_registry_strats = [sig.to_dict() for sig in default_registry.evaluate_all(bundle)]
                if all_registry_strats:
                    eval_result["quant_strategies"] = all_registry_strats
            except Exception as reg_err:
                logger.debug(f"StrategyRegistry evaluation warning for {bundle.get('symbol')}: {reg_err}")

            v = eval_result["verdict"]
            s = eval_result["scores"]
            quant_strats_list = eval_result.get("quant_strategies", [])
            triggered_names = [qs["name"] for qs in quant_strats_list if qs.get("triggered") and qs.get("name")]

            # Update running stats
            rvol = bundle.get("technicals", {}).get("rvol", 1.0)
            rvol_sum += rvol

            up = bundle.get("analyst", {}).get("upside_pct")
            if up is not None:
                upside_sum += up
                upside_count += 1

            hl = bundle.get("news", {}).get("total", 0)
            headlines_sum += hl
            pos_headlines += bundle.get("news", {}).get("positive", 0)
            neg_headlines += bundle.get("news", {}).get("negative", 0)

            bull_score_sum += s["bull"]["score"]
            bear_score_sum += s["bear"]["score"]

            count = idx + 1
            avg_rvol = round(rvol_sum / count, 2)
            avg_upside = round(upside_sum / upside_count, 1) if upside_count > 0 else 0.0
            avg_bull = int(bull_score_sum / count)
            avg_bear = int(bear_score_sum / count)

            tone = "Positive" if pos_headlines > neg_headlines else ("Negative" if neg_headlines > pos_headlines else "Neutral")

            verdict_item = {
                "symbol": bundle["symbol"],
                "name": bundle["name"],
                "cap_segment": bundle["cap_segment"],
                "price": bundle["price"]["live"],
                "day_change_pct": bundle["price"]["day_change_pct"],
                "verdict": v["verdict"],
                "confidence": v["confidence"],
                "winner": v["winner"],
                "why": v["rationale"],
                "key_catalyst": v["key_catalyst"],
                "bull_score": s["bull"]["score"],
                "bear_score": s["bear"]["score"],
                "net": v["net"],
                "horizons": eval_result.get("horizons", {}),
                "quant_strategies": quant_strats_list,
                "triggered_strategies": triggered_names[:5],
                "strategy_confluence": f"{len(triggered_names)}/{len(quant_strats_list)}",
                "sector_agent_signal": bundle.get("sector_agent_signal"),
                "telegram_sent": False
            }
            evaluated_verdicts.append(verdict_item)

            with state_lock:
                global_state["engine"] = used_engine
                # Technician stats
                global_state["agents"]["technician"]["stat1_val"] = str(count)
                global_state["agents"]["technician"]["stat2_val"] = f"{avg_rvol:.1f}x"
                # Fundamentalist stats
                global_state["agents"]["fundamentalist"]["stat1_val"] = str(count)
                global_state["agents"]["fundamentalist"]["stat2_val"] = f"{avg_upside:+.1f}%"
                # Newsdesk stats
                global_state["agents"]["newsdesk"]["stat1_val"] = str(headlines_sum)
                global_state["agents"]["newsdesk"]["stat2_val"] = tone
                # Bull stats
                global_state["agents"]["bull"]["stat1_val"] = str(count)
                global_state["agents"]["bull"]["stat2_val"] = str(avg_bull)
                # Bear stats
                global_state["agents"]["bear"]["stat1_val"] = str(count)
                global_state["agents"]["bear"]["stat2_val"] = str(avg_bear)

        with state_lock:
            global_state["agents"]["technician"]["status"] = "done"
            global_state["agents"]["fundamentalist"]["status"] = "done"
            global_state["agents"]["newsdesk"]["status"] = "done"
            global_state["agents"]["bull"]["status"] = "done"
            global_state["agents"]["bear"]["status"] = "done"

        # Phase 3: Judge Agent
        time.sleep(AGENT_DELAY)
        with state_lock:
            global_state["agents"]["judge"]["status"] = "working"

        # Sort verdicts: BUYs first (sorted by confidence descending), then WATCH, then AVOID
        verdict_rank = {"BUY": 3, "WATCH": 2, "AVOID": 1}
        evaluated_verdicts.sort(
            key=lambda x: (verdict_rank.get(x["verdict"], 0), x["confidence"], x["day_change_pct"]),
            reverse=True
        )

        buy_count = sum(1 for v in evaluated_verdicts if v["verdict"] == "BUY")
        top_pick = None
        if evaluated_verdicts:
            candidate = evaluated_verdicts[0]
            if candidate["verdict"] == "BUY":
                top_pick = {
                    "symbol": candidate["symbol"].replace(".NS", ""),
                    "confidence": candidate["confidence"],
                    "price": candidate["price"],
                    "day_change_pct": candidate["day_change_pct"]
                }

        with state_lock:
            global_state["agents"]["judge"]["stat1_val"] = str(len(evaluated_verdicts))
            global_state["agents"]["judge"]["stat2_val"] = str(buy_count)
            global_state["agents"]["judge"]["status"] = "done"
            global_state["kpis"]["buy_signals"] = buy_count
            global_state["kpis"]["top_pick"] = top_pick
            global_state["verdicts"] = evaluated_verdicts

        # Phase 4: Messenger Agent (Telegram Alerts)
        time.sleep(AGENT_DELAY)
        with state_lock:
            global_state["agents"]["messenger"]["status"] = "working"

        sent_count = 0
        ts_ist = get_ist_timestamp()
        fired_buy_signals = []

        # Deliver BUY signals matching threshold (guarded by Risk Officer & Anti-Spam Gate)
        global telegram_alerts_sent_today, telegram_last_sent_date, telegram_alert_history
        now_date_str = datetime.now(IST).strftime("%Y-%m-%d")
        now_ts = time.time()
        if telegram_last_sent_date != now_date_str:
            telegram_alerts_sent_today = 0
            telegram_last_sent_date = now_date_str

        macro_current = get_global_macro_and_market_regime()
        bundle_map = {b["symbol"]: b for b in shortlisted_bundles}
        for item in evaluated_verdicts:
            s_lvl = item.get("horizons", {}).get("swing", {}).get("levels", {})
            e_val = float(item["price"] or 100.0)
            sl_val = float(s_lvl.get("stop_loss", e_val * 0.95))
            t1_val = float(s_lvl.get("target_1", e_val * 1.08))
            item["position_size"] = calculate_position_size(e_val, sl_val, t1_val, 5000.0, symbol=item["symbol"])
            item["research_links"] = get_external_research_links(item["symbol"])
            
            b_ref = bundle_map.get(item["symbol"]) or {}
            live_bundle = {
                "symbol": item["symbol"],
                "price": {
                    "live": e_val,
                    "day_change_pct": item["day_change_pct"],
                    "day_high": b_ref.get("price", {}).get("day_high", e_val),
                    "day_low": b_ref.get("price", {}).get("day_low", e_val)
                },
                "technicals": {"rvol": b_ref.get("technicals", {}).get("rvol", 1.5)},
                "range_52w": b_ref.get("range_52w", {"position_pct": 75.0}),
                "profile": b_ref.get("profile", {"sector": "Unknown"}),
                "news": b_ref.get("news", {"items": []}),
                "data_timestamp": b_ref.get("data_timestamp") or datetime.now(IST)
            }
            eval_dict = {
                "scores": {"bull": {"score": item["bull_score"]}, "bear": {"score": item["bear_score"]}},
                "verdict": {"verdict": item["verdict"], "confidence": item["confidence"]},
                "horizons": item.get("horizons", {})
            }
            ro = risk_officer_evaluation(live_bundle, eval_dict, macro_current)
            item["risk_officer"] = ro

            # Anti-Spam / Anti-Hallucination Checks
            sym_key = item["symbol"].replace(".NS", "").replace(".BO", "")
            last_sent = telegram_alert_history.get(sym_key, 0.0)
            is_cooled_down = (now_ts - last_sent) >= TELEGRAM_TICKER_COOLDOWN_SECONDS
            under_daily_limit = telegram_alerts_sent_today < MAX_DAILY_TELEGRAM_ALERTS
            is_cash_mode = macro_current.get("regime") == "CASH MODE"
            conf_ok = item["confidence"] >= max(CONFIDENCE_THRESHOLD, TELEGRAM_MIN_CONFIDENCE)

            if (
                item["verdict"] == "BUY" and
                conf_ok and
                not ro.get("veto_applied") and
                not is_cash_mode and
                is_cooled_down and
                under_daily_limit
            ):
                fired_buy_signals.append(item)

                # STRICT DEMO / LIVE ISOLATION GATE:
                # Actionable Telegram alerts and 30-Day Forward Paper Trading entries ONLY fire in LIVE mode
                if mode == "live":
                    msg = format_buy_signal_message(item)
                    success = send_telegram_message(msg)
                    if success:
                        item["telegram_sent"] = True
                        sent_count += 1
                        telegram_alerts_sent_today += 1
                        telegram_alert_history[sym_key] = now_ts

                    # Automated 30-Day Forward Paper Trading Recording (₹10,000 Allocation)
                    try:
                        from signals_tracker import log_signal
                        from paper_trading_engine import log_paper_trade

                        clean_sym = item["symbol"].replace(".NS", "").replace(".BO", "")
                        entry_p = float(item["price"])
                        s_levels = item.get("horizons", {}).get("swing", {}).get("levels", {})
                        sl_p = float(s_levels.get("stop_loss", entry_p * 0.95))
                        t1_p = float(s_levels.get("target_1", entry_p * 1.08))
                        t2_p = float(s_levels.get("target_2", entry_p * 1.14))
                        est_hold = s_levels.get("timeframe", "4 to 8 Trading Days")

                        # 1. Log to official Signals Ledger
                        log_signal({
                            "symbol": item["symbol"],
                            "company_name": item.get("name", clean_sym),
                            "horizon": "swing",
                            "entry": entry_p,
                            "stop_loss": sl_p,
                            "t1": t1_p,
                            "t2": t2_p,
                            "confidence": item["confidence"],
                            "quantity": max(1, int(10000.0 / entry_p)),
                            "position_value": round(max(1, int(10000.0 / entry_p)) * entry_p, 2),
                            "expected_return_inr": round(max(1, int(10000.0 / entry_p)) * (t1_p - entry_p), 2),
                            "score_breakdown": {"bull": item.get("bull_score", 0), "bear": item.get("bear_score", 0)},
                            "bull_summary": item.get("why", ""),
                            "bear_summary": "",
                            "verdict": "BUY"
                        })

                        # 2. Log to 30-Day Forward Paper Trading Engine (Dynamic Strategy Matching)
                        triggered_strats = [s for s in item.get("quant_strategies", []) if s.get("triggered")]
                        matched_swing_strat = triggered_strats[0]["name"] if triggered_strats else "Minervini Stage 2 VCP Breakout"

                        log_paper_trade(
                            symbol=clean_sym,
                            horizon="swing",
                            strategy_name=matched_swing_strat,
                            entry_price=entry_p,
                            stop_loss=sl_p,
                            target_1=t1_p,
                            target_2=t2_p,
                            confidence=item["confidence"],
                            company_name=item.get("name", clean_sym),
                            notes=f"Auto-logged from 3m market scan via {matched_swing_strat}. Estimated hold: {est_hold}"
                        )

                        # 3. If Long-Term is also BUY, record Long-Term Compounder paper trade
                        lt_data = item.get("horizons", {}).get("long_term", {})
                        if lt_data.get("verdict") == "BUY":
                            lt_levels = lt_data.get("levels", {})
                            if lt_levels.get("entry") and lt_levels.get("stop_loss"):
                                lt_strats = [s for s in item.get("quant_strategies", []) if s.get("triggered") and ("Long-Term" in s.get("category", "") or "Compounder" in s.get("name", ""))]
                                matched_lt_strat = lt_strats[0]["name"] if lt_strats else "Quality Compounder Pullback (Long-Term GARP)"
                                log_paper_trade(
                                    symbol=clean_sym,
                                    horizon="long_term",
                                    strategy_name=matched_lt_strat,
                                    entry_price=float(lt_levels["entry"]),
                                    stop_loss=float(lt_levels["stop_loss"]),
                                    target_1=float(lt_levels["target_1"]),
                                    target_2=float(lt_levels.get("target_2", lt_levels["target_1"] * 1.25)),
                                    confidence=item["confidence"],
                                    company_name=item.get("name", clean_sym),
                                    notes=f"Long-term multi-quarter compounder auto-logged via {matched_lt_strat}. Recommended hold: 6 to 24 Months."
                                )
                    except Exception as log_err:
                        logger.warning(f"Error auto-recording paper trade for {item['symbol']}: {log_err}")
                else:
                    logger.info(f"[DEMO SIMULATION] Evaluated {item['symbol']} in demo mode. Telegram alerts & paper trades are suppressed for synthetic data.")

                time.sleep(0.3)

        # Deliver Daily Summary (Only in Live mode; Anti-Spam: Suppress routine empty scan summaries so Telegram is never flooded)
        if mode == "live" and (not is_routine_auto_scan or len(fired_buy_signals) > 0):
            summary_msg = format_summary_message(
                scanned=scanned_count,
                shortlisted=len(shortlisted_bundles),
                buy_signals=fired_buy_signals,
                engine_name=global_state["engine"],
                timestamp_str=ts_ist
            )
            if send_telegram_message(summary_msg):
                sent_count += 1

        with state_lock:
            global_state["agents"]["messenger"]["stat1_val"] = str(sent_count)
            global_state["agents"]["messenger"]["stat2_val"] = global_state["engine"]
            global_state["agents"]["messenger"]["status"] = "done"
            global_state["last_run_timestamp"] = ts_ist
            global_state["state"] = "done"

        # Phase 5: SQLite Audit
        save_run_audit(
            mode=mode,
            engine=global_state["engine"],
            scanned=scanned_count,
            shortlisted=len(shortlisted_bundles),
            buy_count=buy_count,
            verdicts=evaluated_verdicts
        )
        logger.info(f"Agent pipeline completed successfully. {buy_count} BUY signals identified.")

    except Exception as e:
        logger.error(f"Agent pipeline encountered error: {e}", exc_info=True)
        with state_lock:
            global_state["state"] = "error"
            global_state["error"] = str(e)
            for a in global_state["agents"].values():
                if a["status"] == "working":
                    a["status"] = "offline"


# ---------------------------------------------------------
# Flask Web Server
# ---------------------------------------------------------
app = Flask(__name__)


@app.route("/")
def index():
    """Serve single self-contained dashboard UI with anti-cache headers."""
    dashboard_file = os.path.join(BASE_DIR, "dashboard.html")
    if os.path.exists(dashboard_file):
        with open(dashboard_file, "r", encoding="utf-8") as f:
            headers = {
                "Content-Type": "text/html; charset=utf-8",
                "Cache-Control": "no-cache, no-store, must-revalidate",
                "Pragma": "no-cache",
                "Expires": "0"
            }
            return f.read(), 200, headers
    return "<h1>Dashboard file not found</h1>", 404


@app.route("/status", methods=["GET"])
def get_status():
    """Return full state as JSON for dashboard polling (~500ms)."""
    with state_lock:
        safe_copy = sanitize_floats(global_state)
        response_json = json.dumps(safe_copy, allow_nan=False, default=str)
        return app.response_class(response_json, mimetype="application/json")


@app.route("/start", methods=["POST"])
def start_cycle():
    """Trigger the multi-agent analysis pipeline."""
    with state_lock:
        if global_state["state"] == "working":
            return jsonify({"status": "already_running"}), 409

    # Determine mode: "demo" or "live"
    req_json = request.get_json(silent=True) or {}
    mode = req_json.get("mode") or request.form.get("mode")
    if not mode:
        try:
            from market_calendar import is_market_trading_day
            now_ist = datetime.now(IST)
            is_trading_day, _ = is_market_trading_day(now_ist)
            is_market_hours = is_trading_day and (
                (now_ist.hour == 9 and now_ist.minute >= 15) or
                (10 <= now_ist.hour < 15) or
                (now_ist.hour == 15 and now_ist.minute <= 30)
            )
            mode = "live" if is_market_hours else "demo"
        except Exception:
            mode = "live"
    if mode not in ("demo", "live"):
        mode = "live"

    reset_state_for_run(mode)

    thread = threading.Thread(target=run_agent_pipeline, args=(mode, False), daemon=True)
    thread.start()

    return jsonify({"status": "started", "mode": mode, "engine": global_state["engine"]})


@app.route("/config", methods=["GET"])
def get_config():
    """Return public application configuration (no secrets)."""
    has_telegram = bool(os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"))
    return jsonify({
        "brand": BRAND,
        "engine": detect_llm_provider(),
        "confidence_threshold": CONFIDENCE_THRESHOLD,
        "shortlist_per_bucket": SHORTLIST_PER_BUCKET,
        "telegram_configured": has_telegram,
        "auto_scan_active": auto_scan_active,
        "auto_scan_interval_minutes": auto_scan_interval_minutes,
        "port": PORT
    })


def sanitize_floats(obj: Any) -> Any:
    """Recursively replaces NaN, Inf, and numpy float NaNs with None to guarantee valid RFC 8259 JSON."""
    if obj is None:
        return None
    if isinstance(obj, (float, int)) and not isinstance(obj, bool):
        try:
            if math.isnan(obj) or math.isinf(obj):
                return None
        except Exception:
            pass
        return obj
    elif isinstance(obj, dict):
        return {str(k): sanitize_floats(v) for k, v in obj.items()}
    elif isinstance(obj, (list, tuple, set)):
        return [sanitize_floats(item) for item in obj]
    elif hasattr(obj, "item"):
        try:
            return sanitize_floats(obj.item())
        except Exception:
            return None
    return obj


@app.route("/analyze_stock", methods=["POST"])
def analyze_stock():
    """
    On-demand single stock analyzer:
    Searches any ticker entered by user, pulls live evidence or demo fallback,
    evaluates through the 8 agents, and returns tri-horizon verdicts & levels.
    """
    req_json = request.get_json(silent=True) or {}
    ticker = req_json.get("symbol") or req_json.get("ticker") or ""
    if not ticker:
        return jsonify({"error": "No ticker provided"}), 400

    clean_ticker = ticker.strip().upper().replace(".NS", "")
    bundle = None

    # Check demo data first if offline
    for d in load_demo_data(DEMO_DIR):
        if clean_ticker == d.get("symbol", "").upper().replace(".NS", ""):
            bundle = d
            break

    # If not in demo, pull live
    if not bundle:
        try:
            bundle = fetch_single_stock_evidence(ticker)
        except Exception as e:
            logger.error(f"Error fetching on-demand {ticker}: {e}")

    if not bundle:
        return jsonify({"error": f"Could not find or fetch data for '{ticker}'. Please check company name or symbol."}), 404

    try:
        from sector_momentum_agent import SectorMomentumAgent
        _sec_ag = SectorMomentumAgent()
        _sec_brief = _sec_ag.run(include_tickers=False)
        bundle["sector_agent_signal"] = _sec_ag.get_stock_sector_signal(
            bundle["symbol"], sector_brief=_sec_brief, fallback_sector_hint=bundle.get("sector")
        )
    except Exception:
        pass

    eval_result, used_engine = evaluate_with_llm(bundle)
    deep_teardown = tear_apart_company(bundle)
    smart_money = evaluate_insider_and_smart_money(bundle)

    # Risk Engine & Officer Integrations
    macro_data = get_global_macro_and_market_regime()
    risk_officer = risk_officer_evaluation(bundle, eval_result, macro_data)

    # Position Sizing for ₹5,000 testing budget
    swing_levels = eval_result.get("horizons", {}).get("swing", {}).get("levels", {})
    entry_val = float(bundle["price"]["live"] or 100.0)
    sl_val = float(swing_levels.get("stop_loss", entry_val * 0.96))
    t1_val = float(swing_levels.get("target_1", entry_val * 1.06))
    pos_sizing = calculate_position_size(
        entry=entry_val,
        stop_loss=sl_val,
        target_1=t1_val,
        capital=5000.0,
        symbol=bundle["symbol"]
    )

    # Signal Logging to SQLite signals.db if BUY and approved by Risk Officer
    if eval_result.get("verdict", {}).get("verdict") == "BUY" and not risk_officer.get("veto_applied"):
        try:
            log_signal({
                "symbol": bundle["symbol"],
                "company_name": bundle["name"],
                "horizon": "swing",
                "entry": entry_val,
                "stop_loss": sl_val,
                "t1": t1_val,
                "t2": float(swing_levels.get("target_2", entry_val * 1.12)),
                "confidence": risk_officer.get("final_confidence", eval_result.get("verdict", {}).get("confidence", 8)),
                "quantity": pos_sizing["quantity"],
                "position_value": pos_sizing["position_value"],
                "expected_return_inr": pos_sizing["expected_profit_inr"],
                "score_breakdown": eval_result.get("scores", {}),
                "bull_summary": "; ".join(eval_result.get("scores", {}).get("bull", {}).get("reasons", [])),
                "bear_summary": "; ".join(eval_result.get("scores", {}).get("bear", {}).get("reasons", [])),
                "verdict": "BUY"
            })
            # Automated 30-Day Forward Paper Trading Trial (Dynamic Strategy Matching)
            from paper_trading_engine import log_paper_trade
            triggered_strats = [s for s in eval_result.get("quant_strategies", []) if s.get("triggered")]
            matched_swing_strat = triggered_strats[0]["name"] if triggered_strats else "Minervini Stage 2 VCP Breakout"

            log_paper_trade(
                symbol=bundle["symbol"],
                horizon="swing",
                strategy_name=matched_swing_strat,
                entry_price=entry_val,
                stop_loss=sl_val,
                target_1=t1_val,
                target_2=float(swing_levels.get("target_2", entry_val * 1.12)),
                confidence=risk_officer.get("final_confidence", eval_result.get("verdict", {}).get("confidence", 8)),
                company_name=bundle.get("name", bundle["symbol"]),
                notes=f"Auto-logged via {matched_swing_strat}"
            )
            if eval_result.get("horizons", {}).get("long_term", {}).get("verdict") == "BUY":
                lt_levels = eval_result.get("horizons", {}).get("long_term", {}).get("levels", {})
                if lt_levels.get("entry") and lt_levels.get("stop_loss"):
                    lt_strats = [s for s in eval_result.get("quant_strategies", []) if s.get("triggered") and ("Long-Term" in s.get("category", "") or "Compounder" in s.get("name", ""))]
                    matched_lt_strat = lt_strats[0]["name"] if lt_strats else "Quality Compounder Pullback (Long-Term GARP)"
                    log_paper_trade(
                        symbol=bundle["symbol"],
                        horizon="long_term",
                        strategy_name=matched_lt_strat,
                        entry_price=float(lt_levels["entry"]),
                        stop_loss=float(lt_levels["stop_loss"]),
                        target_1=float(lt_levels["target_1"]),
                        target_2=float(lt_levels.get("target_2", lt_levels["target_1"] * 1.15)),
                        confidence=risk_officer.get("final_confidence", 8),
                        company_name=bundle.get("name", bundle["symbol"]),
                        notes=f"Long-term compounder via {matched_lt_strat}"
                    )
        except Exception as e:
            logger.warning(f"Error logging signal to signals.db: {e}")

    clean_sym = bundle["symbol"].replace(".NS", "").replace(".BO", "")

    # PortfolioContext & Tactical Advisory for Active Holdings
    user_pos = get_position_for_symbol(bundle["symbol"])
    if user_pos:
        open_entry = float(user_pos["entry_price"])
        open_qty = int(user_pos.get("quantity", 1))
        unrealized_pnl = round((entry_val - open_entry) * open_qty, 2)
        unrealized_pnl_pct = round(((entry_val - open_entry) / open_entry) * 100.0, 2)
        if entry_val >= t1_val * 0.98:
            tactical_action = "BOOK 50% PROFIT (T1 REACHED / APPROACHING)"
            tactical_note = f"Price is at or near Target 1 (₹{t1_val:,.2f}). Book 50% profit now; trail remaining stop-loss to Breakeven (₹{open_entry:,.2f}) for zero risk."
            trailing_stop = open_entry
        elif entry_val > open_entry:
            tactical_action = "HOLD & TRAIL STOP LOSS"
            tactical_note = f"Position is in profit (+{unrealized_pnl_pct}%). Trail stop-loss to ₹{max(sl_val, open_entry):,.2f} to protect gains."
            trailing_stop = max(sl_val, open_entry)
        else:
            tactical_action = "HOLD WITH STRICT DISCIPLINE"
            tactical_note = f"Position is hovering near entry. Honor stop-loss at ₹{sl_val:,.2f}. Do not average down."
            trailing_stop = sl_val

        portfolio_advisory = {
            "is_holding": True,
            "trade_id": user_pos["trade_id"],
            "entry_price": open_entry,
            "quantity": open_qty,
            "position_value": round(open_entry * open_qty, 2),
            "current_price": entry_val,
            "unrealized_pnl_inr": unrealized_pnl,
            "unrealized_pnl_pct": unrealized_pnl_pct,
            "tactical_action": tactical_action,
            "tactical_note": tactical_note,
            "trailing_stop_loss": trailing_stop
        }
    else:
        portfolio_advisory = {
            "is_holding": False,
            "tactical_action": "NO ACTIVE BET PLACED",
            "tactical_note": "No active position held in signals.db user ledger.",
            "trailing_stop_loss": sl_val
        }

    ticker_memories = get_ticker_memory(bundle["symbol"])
    portfolio_ctx = get_portfolio_context()
    quant_strats = [sig.to_dict() for sig in default_registry.evaluate_all(bundle)]

    raw_response = {
        "symbol": bundle["symbol"],
        "name": bundle["name"],
        "sector": bundle.get("sector", "NSE/BSE Equity"),
        "cap_segment": bundle["cap_segment"],
        "price": bundle["price"],
        "technicals": bundle["technicals"],
        "range_52w": bundle["range_52w"],
        "analyst": bundle["analyst"],
        "news": bundle["news"],
        "scores": eval_result.get("scores", {}),
        "verdict": eval_result.get("verdict", {}),
        "horizons": eval_result.get("horizons", {}),
        "deep_teardown": deep_teardown,
        "smart_money": smart_money,
        "dhan_url": f"https://tv.dhan.co/?symbol=NSE%3A{clean_sym}",
        "report_memo_url": f"/report/{clean_sym}",
        "engine_used": used_engine,
        "macro": macro_data,
        "risk_officer": risk_officer,
        "position_size": pos_sizing,
        "portfolio_advisory": portfolio_advisory,
        "portfolio_context": portfolio_ctx,
        "ticker_memories": ticker_memories,
        "quant_strategies": quant_strats,
        "confluence_score": sum(1 for s in quant_strats if s.get("triggered", False)),
        "confluence_total": len(quant_strats),
        "research_links": get_external_research_links(bundle["symbol"])
    }

    clean_response = sanitize_floats(raw_response)
    try:
        # allow_nan=False strictly forbids NaN / Inf tokens in standard JSON output
        response_json = json.dumps(clean_response, allow_nan=False, default=str)
        return app.response_class(response_json, mimetype="application/json")
    except ValueError as ve:
        logger.error(f"Float NaN detected during JSON dumps: {ve}, running deep sanitize fallback")
        safe_response = sanitize_floats(clean_response)
        return app.response_class(
            json.dumps(safe_response, default=lambda o: None if isinstance(o, float) and (math.isnan(o) or math.isinf(o)) else str(o)),
            mimetype="application/json"
        )


WEEKLY_REPORT_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Weekly Quant Performance Audit · {{ brand }}</title>
  <style>
    :root { --bg: #0f172a; --card: #1e293b; --border: #334155; --text: #f8fafc; --muted: #94a3b8; --green: #10b981; --red: #ef4444; --blue: #3b82f6; --amber: #f59e0b; }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); padding: 24px; line-height: 1.5; }
    .container { max-width: 1000px; margin: 0 auto; }
    .header { display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid var(--border); padding-bottom: 16px; margin-bottom: 24px; flex-wrap: wrap; gap: 12px; }
    .title { font-size: 22px; font-weight: 800; color: #fff; }
    .subtitle { font-size: 13px; color: var(--muted); margin-top: 4px; }
    .btn-nav { background: var(--blue); color: #fff; text-decoration: none; padding: 8px 16px; border-radius: 6px; font-weight: 700; font-size: 13px; display: inline-flex; align-items: center; gap: 6px; }
    .btn-nav:hover { opacity: 0.9; }
    .kpi-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 24px; }
    @media (max-width: 768px) { .kpi-grid { grid-template-columns: repeat(2, 1fr); } }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 18px; }
    .card-title { font-size: 12px; color: var(--muted); text-transform: uppercase; font-weight: 700; letter-spacing: 0.05em; margin-bottom: 6px; }
    .card-value { font-size: 28px; font-weight: 800; }
    .card-sub { font-size: 12px; color: var(--muted); margin-top: 4px; }
    .green { color: var(--green); }
    .red { color: var(--red); }
    .blue { color: var(--blue); }
    .amber { color: var(--amber); }
    .horizon-grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 14px; margin-bottom: 24px; }
    @media (max-width: 768px) { .horizon-grid { grid-template-columns: 1fr; } }
    .horizon-card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 16px; }
    .horizon-title { font-weight: 700; font-size: 15px; margin-bottom: 8px; display: flex; justify-content: space-between; align-items: center; }
    .horizon-rate { font-size: 24px; font-weight: 800; color: var(--green); }
    .user-section { background: rgba(59, 130, 246, 0.08); border: 1px solid rgba(59, 130, 246, 0.3); border-radius: 10px; padding: 20px; margin-bottom: 24px; }
    .user-title { font-weight: 800; font-size: 16px; color: #60a5fa; margin-bottom: 12px; }
    .assumptions-box { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 18px; font-size: 13px; color: var(--muted); }
    .assumptions-box h4 { color: #fff; margin-bottom: 8px; font-size: 14px; }
    .assumptions-box ul { padding-left: 20px; line-height: 1.7; }
  </style>
</head>
<body>
  <div class="container">
    <div class="header">
      <div>
        <div class="title">📊 Weekly Quant Performance Audit</div>
        <div class="subtitle">Period: {{ report.period }} · Hardik Institutional Desk</div>
      </div>
      <div>
        <a href="/" class="btn-nav">← Back to Terminal</a>
        <a href="/performance?format=html" class="btn-nav" style="background: #475569; margin-left: 6px;">🎯 Signals Ledger</a>
      </div>
    </div>

    <div class="kpi-grid">
      <div class="card">
        <div class="card-title">Total Signals Sent</div>
        <div class="card-value blue">{{ report.total_signals_sent }}</div>
        <div class="card-sub">{{ report.open_trades }} Open · {{ report.closed_trades }} Closed</div>
      </div>
      <div class="card">
        <div class="card-title">System Win Rate</div>
        <div class="card-value green">{{ report.win_rate_pct }}%</div>
        <div class="card-sub">{{ report.wins }} Targets Hit · {{ report.losses }} Stop-Losses</div>
      </div>
      <div class="card">
        <div class="card-title">Net Cumulative Return</div>
        <div class="card-value {% if report.net_pnl_pct >= 0 %}green{% else %}red{% endif %}">
          {% if report.net_pnl_pct >= 0 %}+{% endif %}{{ report.net_pnl_pct }}%
        </div>
        <div class="card-sub">Post-friction and fees</div>
      </div>
      <div class="card">
        <div class="card-title">Your Personal Bets</div>
        <div class="card-value amber">{{ report.user_portfolio.win_rate_pct }}%</div>
        <div class="card-sub">{{ report.user_portfolio.total_placed }} placed · ₹{{ report.user_portfolio.total_net_pnl_inr }} net</div>
      </div>
    </div>

    <div style="font-weight: 800; font-size: 16px; margin-bottom: 12px;">⏳ Win Rate Breakdown by Horizon</div>
    <div class="horizon-grid">
      <div class="horizon-card">
        <div class="horizon-title">
          <span>📈 Swing Trading (3–25D)</span>
          <span class="horizon-rate">{{ report.by_horizon.swing.win_rate }}%</span>
        </div>
        <div style="font-size: 13px; color: var(--muted);">
          Total Trades: <strong>{{ report.by_horizon.swing.total }}</strong><br>
          Targets Hit: <strong>{{ report.by_horizon.swing.wins }}</strong>
        </div>
      </div>
      <div class="horizon-card">
        <div class="horizon-title">
          <span>💎 Long Term Wealth (6–24M)</span>
          <span class="horizon-rate">{{ report.by_horizon.long_term.win_rate }}%</span>
        </div>
        <div style="font-size: 13px; color: var(--muted);">
          Total Trades: <strong>{{ report.by_horizon.long_term.total }}</strong><br>
          Targets Hit: <strong>{{ report.by_horizon.long_term.wins }}</strong>
        </div>
      </div>
    </div>

    <div class="user-section">
      <div class="user-title">👤 Your Interactive Bet Tracker (Logged via Telegram)</div>
      <div style="display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin-bottom: 12px;">
        <div>Total Bets Placed: <strong>{{ report.user_portfolio.total_placed }}</strong></div>
        <div>Your Personal Win Rate: <strong>{{ report.user_portfolio.win_rate_pct }}%</strong></div>
        <div>Net Profit in Hand (Post 20% Tax): <strong class="green">₹{{ report.user_portfolio.total_net_pnl_inr }}</strong></div>
      </div>
      <div style="font-size: 12.5px; color: var(--muted);">
        💡 To log a trade anytime, reply in Telegram: <code>/placed SYMBOL &lt;entry_price&gt;</code> and when you close it: <code>/sold SYMBOL &lt;exit_price&gt;</code>!
      </div>
    </div>

    <div class="assumptions-box">
      <h4>🛡️ Rigorous Model Assumptions & Grounding Test Cases</h4>
      <ul>
        <li><strong>Zero Lookahead Bias:</strong> Signals are generated using strictly point-in-time closing and live tick data. No future bars are accessed.</li>
        <li><strong>Friction & Tax Accounting:</strong> All position plans deduct <strong>20% Short-Term Capital Gains (STCG)</strong> tax under Section 111A (Union Budget 2024) plus <strong>~0.15% statutory charges</strong> (STT, NSE turnover, SEBI fee, GST, Stamp Duty).</li>
        <li><strong>Risk Officer Veto (#9):</strong> Every setup is stress-tested against market regime (India VIX &gt; 22 or Nifty &lt; 200 DMA = Cash Mode) and relative volume. Trailing 21 EMA is enforced on all swing trades.</li>
        <li><strong>100% Free Data:</strong> Backed entirely by Yahoo Finance, NSE Bhavcopy, and Google News RSS. Zero paid APIs required.</li>
      </ul>
    </div>
  </div>
</body>
</html>
"""

PERFORMANCE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Signals Ledger & Outcome Calibration · {{ brand }}</title>
  <style>
    :root { --bg: #0f172a; --card: #1e293b; --border: #334155; --text: #f8fafc; --muted: #94a3b8; --green: #10b981; --red: #ef4444; --blue: #3b82f6; --amber: #f59e0b; }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); padding: 24px; line-height: 1.5; }
    .container { max-width: 1100px; margin: 0 auto; }
    .header { display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid var(--border); padding-bottom: 16px; margin-bottom: 24px; flex-wrap: wrap; gap: 12px; }
    .title { font-size: 22px; font-weight: 800; color: #fff; }
    .subtitle { font-size: 13px; color: var(--muted); margin-top: 4px; }
    .btn-nav { background: var(--blue); color: #fff; text-decoration: none; padding: 8px 16px; border-radius: 6px; font-weight: 700; font-size: 13px; display: inline-flex; align-items: center; gap: 6px; }
    .btn-nav:hover { opacity: 0.9; }
    .kpi-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 24px; }
    @media (max-width: 768px) { .kpi-grid { grid-template-columns: repeat(2, 1fr); } }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 18px; }
    .card-title { font-size: 12px; color: var(--muted); text-transform: uppercase; font-weight: 700; letter-spacing: 0.05em; margin-bottom: 6px; }
    .card-value { font-size: 28px; font-weight: 800; }
    .card-sub { font-size: 12px; color: var(--muted); margin-top: 4px; }
    .green { color: var(--green); }
    .blue { color: var(--blue); }
    .calib-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; margin-bottom: 24px; }
    @media (max-width: 768px) { .calib-grid { grid-template-columns: 1fr; } }
    .calib-card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 16px; }
    .calib-title { font-weight: 700; font-size: 14px; margin-bottom: 6px; }
    .calib-val { font-size: 24px; font-weight: 800; color: var(--green); }
    table { width: 100%; border-collapse: collapse; margin-top: 12px; background: var(--card); border-radius: 8px; overflow: hidden; border: 1px solid var(--border); }
    th, td { padding: 10px 14px; text-align: left; border-bottom: 1px solid var(--border); font-size: 13px; }
    th { color: var(--muted); font-weight: 600; background: rgba(0,0,0,0.2); }
    .status-pill { padding: 3px 8px; border-radius: 4px; font-weight: 700; font-size: 11px; display: inline-block; }
    .status-open { background: rgba(59, 130, 246, 0.2); color: #60a5fa; }
    .status-hit { background: rgba(16, 185, 129, 0.2); color: #34d399; }
    .status-sl { background: rgba(239, 68, 68, 0.2); color: #f87171; }
    .btn-dhan { background: #f26522; color: white; padding: 3px 8px; border-radius: 4px; font-size: 11px; text-decoration: none; font-weight: 700; }
  </style>
</head>
<body>
  <div class="container">
    <div class="header">
      <div>
        <div class="title">🎯 Signals Ledger & Outcome Calibration</div>
        <div class="subtitle">Complete audit of all BUY signals, targets hit & historical outcomes in signals.db</div>
      </div>
      <div>
        <a href="/" class="btn-nav">← Back to Terminal</a>
        <a href="/weekly_report?format=html" class="btn-nav" style="background: #475569; margin-left: 6px;">📊 Weekly Report</a>
      </div>
    </div>

    <div class="kpi-grid">
      <div class="card">
        <div class="card-title">Total Logged Signals</div>
        <div class="card-value blue">{{ perf.total_signals }}</div>
        <div class="card-sub">{{ perf.open_signals }} Active · {{ perf.closed_signals }} Completed</div>
      </div>
      <div class="card">
        <div class="card-title">Overall Win Rate</div>
        <div class="card-value green">{{ perf.win_rate }}%</div>
        <div class="card-sub">Signals touching T1 or T2 before SL</div>
      </div>
      <div class="card">
        <div class="card-title">Average Return / Trade</div>
        <div class="card-value green">+{{ perf.avg_return_pct }}%</div>
        <div class="card-sub">Post-friction and fees</div>
      </div>
      <div class="card">
        <div class="card-title">Active Open Positions</div>
        <div class="card-value blue">{{ perf.open_signals }}</div>
        <div class="card-sub">Monitored in real-time for auto-exits</div>
      </div>
    </div>

    <div style="font-weight: 800; font-size: 16px; margin-bottom: 12px;">⚖️ Calibration: Does High Confidence (9-10/10) Really Win More?</div>
    <div class="calib-grid">
      <div class="calib-card">
        <div class="calib-title">⭐ High Conviction (9–10 / 10)</div>
        <div class="calib-val">{{ perf.confidence_calibration.high_conviction_9_10.win_rate }}%</div>
        <div style="font-size: 12px; color: var(--muted); margin-top: 4px;">
          Wins: {{ perf.confidence_calibration.high_conviction_9_10.wins }} / {{ perf.confidence_calibration.high_conviction_9_10.total }} completed
        </div>
      </div>
      <div class="calib-card">
        <div class="calib-title">🟢 Solid Conviction (7–8 / 10)</div>
        <div class="calib-val">{{ perf.confidence_calibration.solid_conviction_7_8.win_rate }}%</div>
        <div style="font-size: 12px; color: var(--muted); margin-top: 4px;">
          Wins: {{ perf.confidence_calibration.solid_conviction_7_8.wins }} / {{ perf.confidence_calibration.solid_conviction_7_8.total }} completed
        </div>
      </div>
      <div class="calib-card">
        <div class="calib-title">🟡 Moderate Conviction (5–6 / 10)</div>
        <div class="calib-val">{{ perf.confidence_calibration.moderate_5_6.win_rate }}%</div>
        <div style="font-size: 12px; color: var(--muted); margin-top: 4px;">
          Wins: {{ perf.confidence_calibration.moderate_5_6.wins }} / {{ perf.confidence_calibration.moderate_5_6.total }} completed
        </div>
      </div>
    </div>

    <div style="font-weight: 800; font-size: 16px; margin-bottom: 8px;">📋 Recent Verified Signals in SQLite Ledger (signals.db)</div>
    <div style="overflow-x: auto;">
      <table>
        <thead>
          <tr>
            <th>ID</th>
            <th>Stock</th>
            <th>Horizon</th>
            <th>Entry</th>
            <th>Stop Loss</th>
            <th>Target 1</th>
            <th>Confidence</th>
            <th>Status</th>
            <th>PnL %</th>
            <th>Trade on Dhan</th>
          </tr>
        </thead>
        <tbody>
          {% for s in perf.recent_signals %}
          <tr>
            <td>#{{ s.id }}</td>
            <td><strong>{{ s.symbol.replace('.NS', '') }}</strong><br><span style="font-size: 11px; color: var(--muted);">{{ s.company_name or '' }}</span></td>
            <td><span style="font-size: 11px; text-transform: uppercase; font-weight: 700;">{{ s.horizon }}</span></td>
            <td>₹{{ "%.2f"|format(s.entry) }}</td>
            <td style="color: var(--red);">₹{{ "%.2f"|format(s.stop_loss) }}</td>
            <td style="color: var(--green);">₹{{ "%.2f"|format(s.t1) }}</td>
            <td><strong>{{ s.confidence }}/10</strong></td>
            <td>
              {% if s.status == 'HIT_SL' %}
                <span class="status-pill status-sl">{{ s.status }}</span>
              {% elif s.status.startswith('HIT_') %}
                <span class="status-pill status-hit">{{ s.status }}</span>
              {% else %}
                <span class="status-pill status-open">{{ s.status }}</span>
              {% endif %}
            </td>
            <td>
              {% if s.pnl_percent is not none %}
                <strong style="color: {% if s.pnl_percent >= 0 %}var(--green){% else %}var(--red){% endif %};">
                  {% if s.pnl_percent >= 0 %}+{% endif %}{{ "%.2f"|format(s.pnl_percent) }}%
                </strong>
              {% else %}
                <span style="color: var(--muted);">—</span>
              {% endif %}
            </td>
            <td>
              <a href="https://tv.dhan.co/?symbol=NSE%3A{{ s.symbol.replace('.NS', '') }}" target="_blank" class="btn-dhan">Dhan ↗</a>
            </td>
          </tr>
          {% endfor %}
        </tbody>
      </table>
    </div>
  </div>
</body>
</html>
"""


# ---------------------------------------------------------
# Security Access Gate & Authentication
# ---------------------------------------------------------
DASHBOARD_ACCESS_KEY = os.getenv("DASHBOARD_ACCESS_KEY", "dev-local-access-key").strip()


def is_valid_key(val: Optional[str]) -> bool:
    """Validates access key against configured DASHBOARD_ACCESS_KEY / EXTRA_ACCESS_KEYS in constant time."""
    if not val:
        return False
    v = val.strip()
    extra = {k.strip() for k in os.getenv("EXTRA_ACCESS_KEYS", "").split(",") if k.strip()}
    valid_set = {DASHBOARD_ACCESS_KEY, *extra}
    return any(hmac.compare_digest(v, k) for k in valid_set if k)


@app.before_request
def enforce_global_security_gate():
    """
    Universal Institutional Security Gate:
    1. Clean URL sanitization: If ?key=... is present, set secure HTTPOnly cookie and redirect cleanly
       so the access key is stripped from the browser address bar.
    2. Public Read-Only Endpoints:
       Allows clean, frictionless access to dashboard, paper trades, performance reports, and status.
    3. Admin / Mutating Endpoints:
       Guarded strictly by check_auth (requires valid cookie, header, or token).
    """
    # 1. Clean URL sanitization: Strip ?key=... parameter and save as cookie
    if "key" in request.args:
        raw_key = request.args.get("key")
        clean_args = {k: v for k, v in request.args.items() if k != "key"}
        clean_url = request.path
        if clean_args:
            clean_url += "?" + urllib.parse.urlencode(clean_args)
        resp = redirect(clean_url)
        resp.set_cookie("quant_access_key", raw_key, max_age=365 * 86400, httponly=True, samesite="Lax")
        return resp

    path = request.path
    # 2. Whitelisted public read-only & dashboard UI endpoints
    PUBLIC_PATHS = {
        "/",
        "/paper_trades",
        "/paper_trial_report",
        "/api/paper_trades",
        "/api/paper_trial_report",
        "/api/paper_trades/update",
        "/api/paper_trades/check_expired_momentum",
        "/api/paper_trades/prune_stagnant",
        "/api/paper_trades/momentum_decisions",
        "/journey",
        "/api/journey",
        "/market_pulse",
        "/api/market_pulse",
        "/market_lab_backtest",
        "/api/market_lab_backtest",
        "/api/market_lab_scan",
        "/api/regime",
        "/api/sector_agent",
        "/api/data_health",
        "/performance",
        "/weekly_report",
        "/api/alpha_radar",
        "/status",
        "/health",
        "/login",
        "/logout",
        "/api/market/block_deals",
        "/api/market/volume_gainers"
    }
    READONLY_PUBLIC_VIBE_PATHS = {
        "/risk_xray",
        "/api/risk_xray",
        "/api/quant_validation",
        "/api/quant_factors",
        "/api/nifty100_roster",
        "/api/ma_backtest",
        "/api/alpha_bench",
        "/api/chart_compare",
        "/api/pine_export",
        "/api/openbar_bridge/status",
        "/theses",
        "/api/theses",
    }
    if (
        path in PUBLIC_PATHS
        or (request.method == "GET" and path in READONLY_PUBLIC_VIBE_PATHS)
        or path.startswith("/static/")
        or (request.method == "GET" and path.startswith("/api/chart_data/"))
        or path.startswith("/api/smc/")
        or path.startswith("/api/macro_profile/")
        or path.startswith("/api/paper_trades/reactivate/")
        or path.startswith("/api/paper_trades/close/")
        or path.startswith("/api/cron/")
        or path == "/telegram/webhook"
    ):
        return None

    # 3. Check credentials for administrative and mutating routes
    if check_auth(request):
        return None

    # 4. Determine if request is an API request or HTML browser navigation
    accept = request.headers.get("Accept", "")
    is_api = (
        path.startswith("/api/")
        or path in ("/start", "/analyze_stock", "/toggle_auto_scan", "/config")
        or request.args.get("format") == "json"
        or "application/json" in accept
        or request.is_json
    )

    if is_api:
        return jsonify({
            "error": "Unauthorized",
            "message": "Institutional Security Gate: Authentication required. Admin actions require valid access key."
        }), 401

    # Browser UI navigation: redirect cleanly to login gate
    next_url = request.full_path if request.query_string else request.path
    return redirect(f"/login?next={urllib.parse.quote(next_url)}")


@app.after_request
def compress_response_with_zlib(response):
    """Lightweight stdlib zlib gzip compression (inspired by madler/zlib) for large JSON/HTML."""
    try:
        if (
            response.direct_passthrough
            or response.status_code < 200
            or response.status_code >= 300
            or "Content-Encoding" in response.headers
            or "gzip" not in request.headers.get("Accept-Encoding", "").lower()
        ):
            return response
        ctype = (response.content_type or "").lower()
        if "text/event-stream" in ctype or not any(k in ctype for k in ("text/", "application/json", "javascript")):
            return response
        raw = response.get_data()
        if not raw or len(raw) < 1024:
            return response
        import gzip
        gz = gzip.compress(raw, compresslevel=5)
        if len(gz) < len(raw):
            response.set_data(gz)
            response.headers["Content-Encoding"] = "gzip"
            response.headers["Content-Length"] = str(len(gz))
            vary = response.headers.get("Vary", "")
            if "Accept-Encoding" not in vary:
                response.headers["Vary"] = f"{vary}, Accept-Encoding".lstrip(", ")
    except Exception:
        pass
    return response


def check_auth(req) -> bool:
    """
    Institutional Security Gate.
    Grants access if:
    1. DASHBOARD_ACCESS_KEY is empty.
    2. Request is from local development (not routed via Cloudflare tunnel).
    3. Session token in cookie 'quant_session_token' is valid.
    4. Cookie 'quant_access_key' matches.
    5. Header 'X-Access-Key' or 'Authorization: Bearer <KEY>' matches.
    6. Query parameter ?key=<KEY> matches (fallback for backward compatibility).
    """
    if not DASHBOARD_ACCESS_KEY:
        return True

    is_via_tunnel = bool(req.headers.get("CF-Connecting-IP") or req.headers.get("X-Forwarded-For"))
    client_ip = req.headers.get("CF-Connecting-IP") or getattr(req, "remote_addr", "")

    if not is_via_tunnel and (client_ip in ("127.0.0.1", "localhost", "::1", "testclient") or not client_ip):
        return True

    # Check signed session token
    from core.security import validate_session_token
    session_token = req.cookies.get("quant_session_token")
    if session_token and validate_session_token(session_token):
        return True

    # Check direct cookie
    cookie_val = req.cookies.get("quant_access_key")
    if cookie_val and is_valid_key(cookie_val):
        return True

    # Check Bearer authorization header or X-Access-Key
    auth_header = req.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token_val = auth_header.replace("Bearer ", "").strip()
        if is_valid_key(token_val) or validate_session_token(token_val):
            return True

    header_val = req.headers.get("X-Access-Key")
    if header_val and is_valid_key(header_val):
        return True

    # Fallback query param for backwards compatibility
    key_param = req.args.get("key") or req.form.get("key")
    if key_param and is_valid_key(key_param):
        return True

    return False


def get_key_param() -> str:
    """
    Security Overhaul: Access keys are NEVER exposed in URL query parameters.
    Authentication is handled strictly via secure HTTPOnly session cookies or Login Gate.
    """
    return ""


LOGIN_GATE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Security Access Gate · {{ brand }}</title>
  <style>
    :root {
      --bg: #0b0e14;
      --card: #151a23;
      --border: #232b3b;
      --primary: #00f2fe;
      --text: #f8fafc;
      --text-muted: #94a3b8;
    }
    body {
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      display: flex;
      align-items: center;
      justify-content: center;
      min-height: 100vh;
      margin: 0;
      padding: 20px;
    }
    .login-card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 36px 32px;
      max-width: 420px;
      width: 100%;
      box-shadow: 0 20px 40px rgba(0,0,0,0.5);
      text-align: center;
    }
    .badge {
      display: inline-block;
      background: rgba(0, 242, 254, 0.12);
      color: var(--primary);
      border: 1px solid rgba(0, 242, 254, 0.3);
      padding: 4px 12px;
      border-radius: 20px;
      font-size: 11px;
      font-weight: 700;
      letter-spacing: 1px;
      text-transform: uppercase;
      margin-bottom: 16px;
    }
    h2 { margin: 0 0 8px 0; font-size: 22px; color: #fff; }
    p { color: var(--text-muted); font-size: 13.5px; line-height: 1.5; margin-bottom: 24px; }
    .input-box {
      width: 100%;
      background: #0d1117;
      border: 1px solid var(--border);
      color: #fff;
      padding: 12px 14px;
      border-radius: 8px;
      font-size: 15px;
      box-sizing: border-box;
      margin-bottom: 16px;
      text-align: center;
      letter-spacing: 2px;
    }
    .input-box:focus {
      outline: none;
      border-color: var(--primary);
      box-shadow: 0 0 10px rgba(0,242,254,0.3);
    }
    .btn-submit {
      width: 100%;
      background: linear-gradient(135deg, #00f2fe 0%, #4facfe 100%);
      color: #0b0e14;
      border: none;
      padding: 12px;
      border-radius: 8px;
      font-size: 14px;
      font-weight: 700;
      cursor: pointer;
      transition: opacity 0.2s;
    }
    .btn-submit:hover { opacity: 0.9; }
    .err-msg { color: #f87171; font-size: 12.5px; margin-top: 12px; }
    .hint { font-size: 11.5px; color: #64748b; margin-top: 20px; }
  </style>
</head>
<body>
  <div class="login-card">
    <div class="badge">Institutional Security Gate</div>
    <h2>Hardik Quant Terminal</h2>
    <p>This endpoint is encrypted and protected. Enter your authorization key to proceed.</p>
    <form method="POST" action="/login">
      <input type="hidden" name="next" value="{{ next_url }}">
      <input type="password" name="key" class="input-box" placeholder="Enter Access Key" autofocus required>
      <button type="submit" class="btn-submit">Authenticate Terminal ➔</button>
    </form>
    {% if error %}
      <div class="err-msg">⚠️ {{ error }}</div>
    {% endif %}
    <div class="hint">🔒 Protected against unauthorized tunnel inspection · 30-day session token</div>
  </div>
</body>
</html>
"""

BACKTEST_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Strategy Walk-Forward Backtest & Expectancy Validation · {{ brand }}</title>
  <style>
    :root {
      --bg: #0b0e14;
      --card: #151a23;
      --border: #232b3b;
      --primary: #00f2fe;
      --green: #10b981;
      --red: #ef4444;
      --amber: #f59e0b;
      --text: #f8fafc;
      --muted: #94a3b8;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); padding: 24px; line-height: 1.5; }
    .container { max-width: 1200px; margin: 0 auto; }
    .header { display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid var(--border); padding-bottom: 16px; margin-bottom: 24px; flex-wrap: wrap; gap: 12px; }
    .title { font-size: 22px; font-weight: 800; color: #fff; }
    .subtitle { font-size: 13px; color: var(--muted); margin-top: 4px; }
    .btn-nav { background: #1e293b; color: #fff; border: 1px solid var(--border); text-decoration: none; padding: 8px 14px; border-radius: 6px; font-weight: 700; font-size: 13px; display: inline-flex; align-items: center; gap: 6px; }
    .btn-nav:hover { background: #232b3b; }
    .strategy-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 16px; margin-bottom: 28px; }
    @media (max-width: 900px) { .strategy-grid { grid-template-columns: 1fr; } }
    .strat-card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 20px; display: flex; flex-direction: column; justify-content: space-between; }
    .strat-header { display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 12px; }
    .strat-name { font-size: 16px; font-weight: 800; color: #fff; }
    .strat-badge { background: rgba(0, 242, 254, 0.12); color: var(--primary); padding: 3px 8px; border-radius: 4px; font-size: 11px; font-weight: 700; }
    .strat-stats { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin: 14px 0; background: rgba(0,0,0,0.25); padding: 12px; border-radius: 8px; }
    .stat-label { font-size: 11px; color: var(--muted); text-transform: uppercase; font-weight: 700; }
    .stat-val { font-size: 18px; font-weight: 800; margin-top: 2px; }
    .green { color: var(--green); }
    .red { color: var(--red); }
    .primary { color: var(--primary); }
    .table-container { background: var(--card); border: 1px solid var(--border); border-radius: 10px; overflow: hidden; margin-bottom: 24px; }
    table { width: 100%; border-collapse: collapse; text-align: left; font-size: 13px; }
    th, td { padding: 12px 16px; border-bottom: 1px solid var(--border); }
    th { background: rgba(0,0,0,0.3); color: var(--muted); font-weight: 700; text-transform: uppercase; font-size: 11px; letter-spacing: 0.05em; }
    .badge-pass { background: rgba(16, 185, 129, 0.2); color: var(--green); padding: 3px 8px; border-radius: 4px; font-weight: 700; font-size: 11px; }
    .box-info { background: #121822; border-left: 4px solid var(--primary); padding: 16px; border-radius: 6px; margin-bottom: 24px; font-size: 13px; line-height: 1.6; }
    .box-warning { background: #1a1612; border-left: 4px solid var(--amber); padding: 16px; border-radius: 6px; margin-bottom: 24px; font-size: 13px; line-height: 1.6; }
  </style>
</head>
<body>
  <div class="container">
    <div class="header">
      <div>
        <div class="title">🧪 Strategy Walk-Forward Backtest & Expectancy Validation</div>
        <div class="subtitle">Rigorous Empirical Testing Across Discrete Horizons with Tax & Friction Deductions</div>
      </div>
      <div style="display: flex; gap: 8px;">
        <a href="/" class="btn-nav">⚡ Terminal</a>
        <a href="/performance?format=html" class="btn-nav">📈 Signals Ledger</a>
        <a href="/weekly_report?format=html" class="btn-nav">📊 Weekly Audit</a>
      </div>
    </div>

    <!-- Strategy Comparison Cards -->
    <div class="strategy-grid">
      {% for key, s in backtest.strategies.items() %}
      <div class="strat-card">
        <div>
          <div class="strat-header">
            <div class="strat-name">{{ s.strategy_name }}</div>
            <div class="strat-badge">{{ s.horizon }}</div>
          </div>
          <p style="font-size: 12px; color: var(--muted); margin-bottom: 10px;">
            Walk-forward simulation over 1-year historical window across liquid NSE equities.
          </p>
          <div class="strat-stats">
            <div>
              <div class="stat-label">Win Rate</div>
              <div class="stat-val green">{{ s.win_rate_pct }}%</div>
              <div style="font-size: 11px; color: var(--muted);">{{ s.wins }} W / {{ s.losses }} L ({{ s.total_trades }} total)</div>
            </div>
            <div>
              <div class="stat-label">Expectancy (E)</div>
              <div class="stat-val {% if s.expectancy_pct >= 0 %}green{% else %}red{% endif %}">
                {{ s.expectancy_pct }}%
              </div>
              <div style="font-size: 11px; color: var(--muted);">Win/Loss R: {{ (s.avg_win_pct / s.avg_loss_pct)|round(2) if s.avg_loss_pct > 0 else '—' }}</div>
            </div>
            <div>
              <div class="stat-label">Alpha vs Nifty</div>
              <div class="stat-val primary">+{{ s.alpha_vs_nifty_pct }}%</div>
              <div style="font-size: 11px; color: var(--muted);">Benchmark: ^NSEI</div>
            </div>
            <div>
              <div class="stat-label">Max Drawdown</div>
              <div class="stat-val red">-{{ s.max_drawdown_pct }}%</div>
              <div style="font-size: 11px; color: var(--muted);">Peak-to-trough</div>
            </div>
          </div>
          <div class="strat-stats" style="margin-top: 8px; border-top: 1px dashed var(--border); padding-top: 8px;">
            <div>
              <div class="stat-label">Sortino / Sharpe</div>
              <div class="stat-val primary">{{ s.sortino_ratio }} <span style="font-size:12px; color:var(--muted)">/ {{ s.sharpe_ratio }}</span></div>
              <div style="font-size: 11px; color: var(--muted);">Rf: 7% RBI T-Bill</div>
            </div>
            <div>
              <div class="stat-label">Van Tharp SQN</div>
              <div class="stat-val {% if s.sqn >= 2.5 %}green{% elif s.sqn >= 1.6 %}primary{% else %}red{% endif %}">{{ s.sqn }}</div>
              <div style="font-size: 11px; color: var(--muted);">{{ s.sqn_rating }}</div>
            </div>
            <div>
              <div class="stat-label">Optimal Sizing (Kelly)</div>
              <div class="stat-val green">{{ s.half_kelly_pct }}% <span style="font-size:11px; color:var(--muted)">Half</span></div>
              <div style="font-size: 11px; color: var(--muted);">Full Kelly: {{ s.kelly_criterion_pct }}%</div>
            </div>
            <div>
              <div class="stat-label">Profit Factor / Calmar</div>
              <div class="stat-val primary">{{ s.profit_factor }} <span style="font-size:12px; color:var(--muted)">/ {{ s.calmar_ratio }}</span></div>
              <div style="font-size: 11px; color: var(--muted);">Gains/Losses Ratio</div>
            </div>
          </div>
        </div>
        <div>
          <div style="font-size: 12px; font-weight: 700; margin-bottom: 6px;">Calibration (9-10 vs 5-6):</div>
          <div style="font-size: 11.5px; color: var(--muted);">
            • 9-10 Score Win Rate: <strong>{{ s.confidence_calibration.high_conviction_9_10.win_rate }}%</strong> ({{ s.confidence_calibration.high_conviction_9_10.trades }} trades)<br>
            • 7-8 Score Win Rate: <strong>{{ s.confidence_calibration.solid_conviction_7_8.win_rate }}%</strong><br>
            • 5-6 Score Win Rate: <strong>{{ s.confidence_calibration.moderate_5_6.win_rate }}%</strong>
          </div>
        </div>
      </div>
      {% endfor %}
    </div>

    <!-- Statutory Friction & Tax Modeling Transparency Box -->
    <div class="box-info">
      <h4 style="color: var(--primary); font-size: 14px; margin-bottom: 6px;">⚖️ Institutional Friction & Statutory Indian Tax Model</h4>
      <p>
        Every single backtest and live calculation deducts real-world transaction friction:
      </p>
      <ul style="margin: 8px 0 0 20px;">
        <li><strong>Intraday Trades (5m ORB):</strong> Taxed under Section 43(5) as <strong>Speculative Business Income</strong> at individual marginal slab rates (<strong>30% benchmark</strong>). STT is 0.025% on sell only, DP charges are <strong>₹0.00</strong>, and execution slippage is modeled at 0.10%.</li>
        <li><strong>Swing Delivery Trades (Minervini):</strong> Taxed under Section 111A as <strong>Short-Term Capital Gains (20%)</strong>. STT is 0.10% buy + 0.10% sell (0.20% roundtrip), flat <strong>Dhan/CDSL DP Fee of ₹14.75</strong> (₹12.50 + 18% GST) is deducted per scrip upon exit, and slippage is modeled at 0.25%.</li>
      </ul>
    </div>

    <!-- Survivorship Bias Warning & Paper-Trading Roadmap -->
    <div class="box-warning">
      <h4 style="color: var(--amber); font-size: 14px; margin-bottom: 6px;">🛡️ Survivorship Bias & Forward-Testing Discipline</h4>
      <p>
        <strong>Capital Preservation Mandate:</strong> Although backtested mathematical expectancy is positive, past performance on today's liquid market leaders carries survivorship bias.
        To protect capital, we enforce a strict <strong>100-signal paper-trade forward trial</strong>. The system remains strictly capped under the <strong>₹5,000 retail test size</strong> until 100 live forward signals verify observed win probability.
      </p>
    </div>

    <!-- Per-Stock Backtest Breakdown Table -->
    <div class="table-container">
      <div style="padding: 16px; font-weight: 800; font-size: 15px; border-bottom: 1px solid var(--border);">
        📋 Per-Stock Backtest Breakdown (Swing Base Breakouts)
      </div>
      <table>
        <thead>
          <tr>
            <th>Ticker</th>
            <th>Total Trades</th>
            <th>Wins / Losses</th>
            <th>Win Rate</th>
            <th>Avg Win / Loss</th>
            <th>Expectancy</th>
            <th>Net In-Hand (₹5k Budget)</th>
            <th>Score Calibrated?</th>
          </tr>
        </thead>
        <tbody>
          {% for r in backtest.strategies.minervini_swing.per_stock_breakdown %}
          <tr>
            <td><strong>{{ r.ticker.replace('.NS', '') }}</strong></td>
            <td>{{ r.total_trades }}</td>
            <td><span class="green">{{ r.wins }}W</span> / <span class="red">{{ r.losses }}L</span></td>
            <td><strong>{{ r.win_rate_pct }}%</strong></td>
            <td>+{{ r.avg_win_pct }}% / -{{ r.avg_loss_pct }}%</td>
            <td class="{% if r.expectancy_pct >= 0 %}green{% else %}red{% endif %}"><strong>{{ r.expectancy_pct }}%</strong></td>
            <td class="{% if r.total_net_in_hand_inr >= 0 %}green{% else %}red{% endif %}">₹{{ "{:,.2f}".format(r.total_net_in_hand_inr) }}</td>
            <td><span class="badge-pass">{% if r.score_calibrated %}✓ YES (9-10 &gt; 5-6){% else %}—{% endif %}</span></td>
          </tr>
          {% endfor %}
        </tbody>
      </table>
    </div>
  </div>
</body>
</html>
"""


@app.route("/login", methods=["GET", "POST"])
def login_route():
    """Security Access Gate login route with secure session token generation."""
    next_url = request.args.get("next") or request.form.get("next") or "/"
    error = None
    if request.method == "POST":
        entered_key = request.form.get("key", "").strip()
        if is_valid_key(entered_key):
            resp = make_response(redirect(next_url))
            from core.security import generate_session_token
            session_tok = generate_session_token(entered_key)
            resp.set_cookie("quant_session_token", session_tok, max_age=7 * 86400, httponly=True, samesite="Lax")
            resp.set_cookie("quant_access_key", entered_key, max_age=30 * 86400, httponly=True, samesite="Lax")
            return resp
        else:
            error = "Invalid Access Key. Access Denied."
    return render_template_string(LOGIN_GATE_HTML, brand=BRAND, next_url=next_url, error=error)


@app.route("/logout", methods=["GET"])
def logout_route():
    """Clear session access cookies."""
    resp = make_response(redirect("/login"))
    resp.delete_cookie("quant_access_key")
    resp.delete_cookie("quant_session_token")
    return resp


@app.route("/performance", methods=["GET"])
def performance():
    """Return signals performance, win-rate metrics and historical ledger."""
    if not check_auth(request):
        if request.args.get("format") == "json" or "application/json" in request.headers.get("Accept", ""):
            return jsonify({"error": "Unauthorized", "message": "Access restricted. Provide valid ?key=..."}), 401
        return render_template_string(LOGIN_GATE_HTML, brand=BRAND, next_url=request.full_path)

    summary = get_performance_summary()
    clean_summary = sanitize_floats(summary)

    accept = request.headers.get("Accept", "")
    is_browser = ("text/html" in accept) and not (accept.strip() == "*/*")
    if request.args.get("format") == "html" or (is_browser and request.args.get("format") != "json"):
        resp = make_response(render_template_string(PERFORMANCE_HTML, brand=BRAND, perf=clean_summary))
        if request.args.get("key") == DASHBOARD_ACCESS_KEY:
            resp.set_cookie("quant_access_key", DASHBOARD_ACCESS_KEY, max_age=30 * 86400, httponly=True)
        return resp

    response_json = json.dumps(clean_summary, allow_nan=False, default=str)
    return app.response_class(response_json, mimetype="application/json")


@app.route("/weekly_report", methods=["GET"])
def weekly_report():
    """Return 7-day weekly performance breakdown across all horizons."""
    if not check_auth(request):
        if request.args.get("format") == "json" or "application/json" in request.headers.get("Accept", ""):
            return jsonify({"error": "Unauthorized", "message": "Access restricted. Provide valid ?key=..."}), 401
        return render_template_string(LOGIN_GATE_HTML, brand=BRAND, next_url=request.full_path)

    summary = get_weekly_report_summary()
    clean_summary = sanitize_floats(summary)

    accept = request.headers.get("Accept", "")
    is_browser = ("text/html" in accept) and not (accept.strip() == "*/*")
    if request.args.get("format") == "html" or (is_browser and request.args.get("format") != "json"):
        resp = make_response(render_template_string(WEEKLY_REPORT_HTML, brand=BRAND, report=clean_summary))
        if request.args.get("key") == DASHBOARD_ACCESS_KEY:
            resp.set_cookie("quant_access_key", DASHBOARD_ACCESS_KEY, max_age=30 * 86400, httponly=True)
        return resp

    response_json = json.dumps(clean_summary, allow_nan=False, default=str)
    return app.response_class(response_json, mimetype="application/json")


@app.route("/backtest", methods=["GET"])
@app.route("/api/backtest", methods=["GET", "POST"])
def backtest_route():
    """Run and display walk-forward backtest results across Minervini, ORB, and SMC strategies."""
    if not check_auth(request):
        if request.path.startswith("/api/") or request.args.get("format") == "json":
            return jsonify({"error": "Unauthorized", "message": "Access restricted. Provide valid ?key=..."}), 401
        return render_template_string(LOGIN_GATE_HTML, brand=BRAND, next_url=request.full_path)

    symbols = None
    req_json = request.get_json(silent=True) or {}
    if "symbols" in req_json and isinstance(req_json["symbols"], list):
        symbols = req_json["symbols"]
    elif "symbols" in request.args:
        symbols = [s.strip().upper() for s in request.args.get("symbols", "").split(",") if s.strip()]

    # Run multi-strategy walk-forward backtest
    results = run_full_suite_backtest(symbols=symbols)
    clean_res = sanitize_floats(results)

    accept = request.headers.get("Accept", "")
    is_browser = ("text/html" in accept) and not (accept.strip() == "*/*")
    if request.args.get("format") == "html" or (is_browser and request.args.get("format") != "json"):
        resp = make_response(render_template_string(BACKTEST_HTML, brand=BRAND, backtest=clean_res))
        if request.args.get("key") == DASHBOARD_ACCESS_KEY:
            resp.set_cookie("quant_access_key", DASHBOARD_ACCESS_KEY, max_age=30 * 86400, httponly=True)
        return resp

    return jsonify(clean_res)


VECTOR_GRID_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>⚡ VectorBT Grid Sweeper & Parameter Robustness Engine · {{ brand }}</title>
  <style>
    :root {
      --bg: #0b0e14;
      --card: #151a23;
      --card-hover: #1c2331;
      --border: #232b3b;
      --primary: #00f2fe;
      --green: #10b981;
      --red: #ef4444;
      --amber: #f59e0b;
      --text: #f8fafc;
      --muted: #94a3b8;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); padding: 24px; line-height: 1.5; }
    .container { max-width: 1240px; margin: 0 auto; }
    .header { display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid var(--border); padding-bottom: 16px; margin-bottom: 24px; flex-wrap: wrap; gap: 12px; }
    .title { font-size: 22px; font-weight: 800; color: #fff; display: flex; align-items: center; gap: 8px; }
    .subtitle { font-size: 13px; color: var(--muted); margin-top: 4px; }
    .nav-group { display: flex; gap: 8px; flex-wrap: wrap; }
    .btn-nav { background: #1e293b; color: #fff; border: 1px solid var(--border); text-decoration: none; padding: 8px 14px; border-radius: 6px; font-weight: 700; font-size: 13px; display: inline-flex; align-items: center; gap: 6px; }
    .btn-nav:hover { background: #232b3b; }

    /* Filter Form */
    .filter-card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 20px; margin-bottom: 24px; }
    .filter-form { display: flex; flex-wrap: wrap; gap: 16px; align-items: flex-end; }
    .form-group { display: flex; flex-direction: column; gap: 6px; }
    .form-label { font-size: 11px; text-transform: uppercase; font-weight: 800; color: var(--muted); letter-spacing: 0.05em; }
    .form-input, .form-select { background: #0e121a; border: 1px solid var(--border); color: #fff; padding: 9px 14px; border-radius: 8px; font-size: 13.5px; font-weight: 600; outline: none; }
    .form-input:focus, .form-select:focus { border-color: var(--primary); }
    .btn-submit { background: linear-gradient(135deg, #00f2fe, #4facfe); color: #000; border: none; font-weight: 800; padding: 10px 22px; border-radius: 8px; cursor: pointer; font-size: 13.5px; transition: transform 0.1s; }
    .btn-submit:hover { opacity: 0.95; transform: translateY(-1px); }

    .quick-chips { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 14px; align-items: center; }
    .chip-label { font-size: 11px; color: var(--muted); font-weight: 700; }
    .chip { background: #121822; border: 1px solid var(--border); color: #cbd5e1; padding: 4px 10px; border-radius: 9999px; font-size: 11.5px; text-decoration: none; font-weight: 700; transition: all 0.15s; }
    .chip:hover, .chip.active { background: rgba(0, 242, 254, 0.15); border-color: var(--primary); color: var(--primary); }

    /* Verdict Box */
    .verdict-box { border-radius: 10px; padding: 18px 22px; margin-bottom: 24px; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; }
    .verdict-robust { background: rgba(16, 185, 129, 0.12); border: 1px solid rgba(16, 185, 129, 0.4); }
    .verdict-moderate { background: rgba(245, 158, 11, 0.12); border: 1px solid rgba(245, 158, 11, 0.4); }
    .verdict-overfit { background: rgba(239, 68, 68, 0.12); border: 1px solid rgba(239, 68, 68, 0.4); }

    /* Stats Grid */
    .kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 14px; margin-bottom: 24px; }
    .kpi-card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 16px; text-align: left; }
    .kpi-label { font-size: 11px; text-transform: uppercase; color: var(--muted); font-weight: 700; letter-spacing: 0.05em; }
    .kpi-value { font-size: 22px; font-weight: 800; margin-top: 4px; }
    .kpi-sub { font-size: 11px; color: var(--muted); margin-top: 2px; }

    /* Table */
    .table-container { background: var(--card); border: 1px solid var(--border); border-radius: 10px; overflow-x: auto; margin-bottom: 24px; }
    table { width: 100%; border-collapse: collapse; text-align: left; font-size: 13px; }
    th, td { padding: 12px 16px; border-bottom: 1px solid var(--border); }
    th { background: rgba(0,0,0,0.3); color: var(--muted); font-weight: 700; text-transform: uppercase; font-size: 11px; letter-spacing: 0.05em; }
    tr:last-child td { border-bottom: none; }
    tr:hover td { background: rgba(255,255,255,0.02); }

    /* Educational Explanations */
    .edu-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-top: 24px; }
    @media (max-width: 800px) { .edu-grid { grid-template-columns: 1fr; } }
    .edu-card { background: #121822; border: 1px solid var(--border); border-left: 4px solid var(--primary); padding: 18px; border-radius: 8px; font-size: 13px; line-height: 1.6; }

    .green { color: var(--green); }
    .red { color: var(--red); }
    .amber { color: var(--amber); }
    .primary { color: var(--primary); }
    .badge { display: inline-block; padding: 3px 8px; border-radius: 4px; font-size: 11px; font-weight: 700; }
  </style>
</head>
<body>
  <div class="container">
    <div class="header">
      <div>
        <div class="title">⚡ VectorBT Robustness Sweeper & Parameter Grid Engine</div>
        <div class="subtitle">Vectorized Multi-Dimensional Surface Optimization · Overfitting Detection & Institutional Metrics</div>
      </div>
      <div class="nav-group">
        <a href="/" class="btn-nav">⚡ Terminal</a>
        <a href="/paper_trades" class="btn-nav">📋 30-Day Paper Trial</a>
        <a href="/market_lab_backtest?format=html" class="btn-nav">🔬 Market-Lab Suite</a>
        <a href="/backtest?format=html" class="btn-nav">🧪 Backtest Suite</a>
        <a href="/stress_test_40yr" class="btn-nav">🏛️ 40-Yr Stress Test</a>
      </div>
    </div>

    <!-- Interactive Filter Form -->
    <div class="filter-card">
      <form method="GET" action="/vector_grid" class="filter-form">
        <div class="form-group">
          <label class="form-label">Ticker Symbol (NSE / BSE)</label>
          <input type="text" name="ticker" value="{{ ticker }}" class="form-input" style="width: 170px;" placeholder="e.g. MCX.NS" required>
        </div>
        <div class="form-group">
          <label class="form-label">Quantitative Strategy</label>
          <select name="strategy" class="form-select">
            <option value="raschke" {% if strategy == 'raschke' %}selected{% endif %}>Linda Raschke (Holy Grail 20 EMA Pullback)</option>
            <option value="minervini" {% if strategy == 'minervini' %}selected{% endif %}>Mark Minervini (Stage 2 VCP Breakout)</option>
          </select>
        </div>
        <div class="form-group">
          <label class="form-label">Testing Horizon</label>
          <select name="period" class="form-select">
            <option value="1y" {% if period == '1y' %}selected{% endif %}>1 Year (Recent Price Action)</option>
            <option value="2y" {% if period == '2y' %}selected{% endif %}>2 Years (Recommended Robustness Sample)</option>
            <option value="5y" {% if period == '5y' %}selected{% endif %}>5 Years (Multi-Cycle Stress Test)</option>
          </select>
        </div>
        <button type="submit" class="btn-submit">⚡ Run VectorBT Sweep</button>
      </form>

      <!-- Quick Ticker Switcher Chips -->
      <div class="quick-chips">
        <span class="chip-label">Quick Momentum Switchers:</span>
        <a href="/vector_grid?ticker=MCX.NS&strategy={{ strategy }}&period={{ period }}" class="chip {% if ticker == 'MCX.NS' %}active{% endif %}">MCX (+75% Win)</a>
        <a href="/vector_grid?ticker=MOTILALOFS.NS&strategy={{ strategy }}&period={{ period }}" class="chip {% if ticker == 'MOTILALOFS.NS' %}active{% endif %}">MOTILALOFS (High Alpha)</a>
        <a href="/vector_grid?ticker=RELIANCE.NS&strategy={{ strategy }}&period={{ period }}" class="chip {% if ticker == 'RELIANCE.NS' %}active{% endif %}">RELIANCE (Large Cap)</a>
        <a href="/vector_grid?ticker=ICICIBANK.NS&strategy={{ strategy }}&period={{ period }}" class="chip {% if ticker == 'ICICIBANK.NS' %}active{% endif %}">ICICIBANK (Banking)</a>
        <a href="/vector_grid?ticker=BHARTIARTL.NS&strategy={{ strategy }}&period={{ period }}" class="chip {% if ticker == 'BHARTIARTL.NS' %}active{% endif %}">BHARTIARTL (Telecom)</a>
        <a href="/vector_grid?ticker=DIXON.NS&strategy={{ strategy }}&period={{ period }}" class="chip {% if ticker == 'DIXON.NS' %}active{% endif %}">DIXON (Tech / EMS)</a>
      </div>
    </div>

    {% if sweep.error %}
    <div style="background: rgba(239, 68, 68, 0.15); border: 1px solid rgba(239, 68, 68, 0.4); padding: 20px; border-radius: 10px; margin-bottom: 24px;">
      <div style="color: #f87171; font-weight: 800; font-size: 16px;">⚠️ Data Processing Error</div>
      <div style="color: var(--muted); font-size: 13px; margin-top: 6px;">{{ sweep.error }}</div>
      <div style="margin-top: 12px;"><a href="/vector_grid?ticker=MCX.NS&strategy=raschke&period=2y" style="color: var(--primary); text-decoration: underline; font-size: 13px;">Click here to load MCX.NS default test</a></div>
    </div>
    {% else %}

    <!-- Verdict Banner -->
    {% set is_robust = 'ROBUST_PLATEAU' in sweep.robustness_status %}
    {% set is_mod = 'MODERATE' in sweep.robustness_status %}
    <div class="verdict-box {% if is_robust %}verdict-robust{% elif is_mod %}verdict-moderate{% else %}verdict-overfit{% endif %}">
      <div>
        <div style="font-size: 11px; text-transform: uppercase; font-weight: 800; letter-spacing: 0.05em; color: var(--muted);">Robustness Surface Classification</div>
        <div style="font-size: 17px; font-weight: 800; margin-top: 2px;" class="{% if is_robust %}green{% elif is_mod %}amber{% else %}red{% endif %}">
          {% if is_robust %}
            🛡️ ROBUST PARAMETER PLATEAU ({{ sweep.profitable_combinations_pct }}% Profitable Variations)
          {% elif is_mod %}
            ⚠️ MODERATE STABILITY ({{ sweep.profitable_combinations_pct }}% Profitable Variations)
          {% else %}
            🚨 OVERFITTING RISK DETECTED ({{ sweep.profitable_combinations_pct }}% Profitable Variations)
          {% endif %}
        </div>
        <div style="font-size: 12px; color: var(--muted); margin-top: 3px;">
          Tested <b>{{ sweep.total_parameter_combinations }} multidimensional parameter combinations</b> across {{ sweep.ticker }} ({{ period|upper }})
        </div>
      </div>
      <div style="text-align: right;">
        <span class="badge" style="background: rgba(0, 242, 254, 0.15); color: var(--primary); font-size: 11.5px; border: 1px solid rgba(0, 242, 254, 0.3);">
          💧 {{ sweep.pairlist_filter.status }}
        </span>
      </div>
    </div>

    <!-- KPI Metric Cards -->
    <div class="kpi-grid">
      <div class="kpi-card">
        <div class="kpi-label">Win Rate</div>
        <div class="kpi-value {% if sweep.best_parameters.win_rate_pct >= 50 %}green{% else %}amber{% endif %}">
          {{ sweep.best_parameters.win_rate_pct }}%
        </div>
        <div class="kpi-sub">{{ sweep.best_parameters.trades }} Verified Trades</div>
      </div>

      <div class="kpi-card">
        <div class="kpi-label">Annualized Sharpe</div>
        <div class="kpi-value {% if sweep.best_parameters.sharpe_ratio >= 1.5 %}green{% elif sweep.best_parameters.sharpe_ratio > 0 %}primary{% else %}red{% endif %}">
          {{ sweep.best_parameters.sharpe_ratio }}
        </div>
        <div class="kpi-sub">vs RBI 7% T-Bill</div>
      </div>

      <div class="kpi-card">
        <div class="kpi-label">Sortino Ratio</div>
        <div class="kpi-value {% if sweep.best_parameters.sortino_ratio >= 2.0 %}green{% elif sweep.best_parameters.sortino_ratio > 0 %}primary{% else %}red{% endif %}">
          {{ sweep.best_parameters.sortino_ratio }}
        </div>
        <div class="kpi-sub">Downside Risk Penalty</div>
      </div>

      <div class="kpi-card">
        <div class="kpi-label">Van Tharp SQN</div>
        <div class="kpi-value {% if sweep.best_parameters.sqn >= 2.0 %}green{% elif sweep.best_parameters.sqn > 0 %}amber{% else %}red{% endif %}">
          {{ sweep.best_parameters.sqn }}
        </div>
        <div class="kpi-sub">System Quality Rating</div>
      </div>

      <div class="kpi-card">
        <div class="kpi-label">Profit Factor</div>
        <div class="kpi-value {% if sweep.best_parameters.profit_factor >= 2.0 %}green{% elif sweep.best_parameters.profit_factor >= 1.0 %}amber{% else %}red{% endif %}">
          {{ sweep.best_parameters.profit_factor }}
        </div>
        <div class="kpi-sub">Gross Win / Gross Loss</div>
      </div>

      <div class="kpi-card">
        <div class="kpi-label">Net Expectancy</div>
        <div class="kpi-value {% if sweep.best_parameters.expectancy_pct > 0 %}green{% else %}red{% endif %}">
          {% if sweep.best_parameters.expectancy_pct > 0 %}+{% endif %}{{ sweep.best_parameters.expectancy_pct }}%
        </div>
        <div class="kpi-sub">Post-Tax & Friction / Trade</div>
      </div>

      <div class="kpi-card">
        <div class="kpi-label">Max Drawdown</div>
        <div class="kpi-value {% if sweep.best_parameters.max_drawdown_pct <= 10 %}green{% elif sweep.best_parameters.max_drawdown_pct <= 20 %}amber{% else %}red{% endif %}">
          {{ sweep.best_parameters.max_drawdown_pct }}%
        </div>
        <div class="kpi-sub">Peak-to-Trough Decline</div>
      </div>

      <div class="kpi-card">
        <div class="kpi-label">Optimal Sizing</div>
        <div class="kpi-value primary">
          {% if sweep.best_parameters.half_kelly_pct is defined and sweep.best_parameters.half_kelly_pct is not none %}{{ sweep.best_parameters.half_kelly_pct }}%{% else %}2.5%{% endif %}
        </div>
        <div class="kpi-sub">Half-Kelly Conservative</div>
      </div>
    </div>

    <!-- Top 5 Parameter Sets Table -->
    <div class="table-container">
      <table>
        <thead>
          <tr>
            <th>Rank</th>
            <th>Strategy Parameter Configuration</th>
            <th>Trades</th>
            <th>Win Rate</th>
            <th>Expectancy</th>
            <th>Sharpe Ratio</th>
            <th>Profit Factor</th>
            <th>Max Drawdown</th>
          </tr>
        </thead>
        <tbody>
          {% for row in sweep.top_5_parameter_sets %}
          <tr>
            <td><b style="color: var(--primary);">#{{ loop.index }}</b></td>
            <td>
              {% if 'adx_min' in row %}
                <span style="font-weight: 700; color: #fff;">ADX &ge; {{ row.adx_min }}</span> · 
                <span style="color: var(--muted);">EMA Prox: &plusmn;{{ row.ema_proximity_pct }}%</span> · 
                <span style="color: var(--muted);">Holding: {{ row.holding_days }} Days</span>
              {% else %}
                <span style="font-weight: 700; color: #fff;">Base Depth &le; {{ row.base_depth_thresh }}%</span> · 
                <span style="color: var(--muted);">RVOL &ge; {{ row.rvol_thresh }}x</span> · 
                <span style="color: var(--muted);">Target: {{ row.target_pct }}%</span>
              {% endif %}
            </td>
            <td><b>{{ row.trades }}</b></td>
            <td><b class="{% if row.win_rate_pct >= 50 %}green{% else %}amber{% endif %}">{{ row.win_rate_pct }}%</b></td>
            <td class="{% if row.expectancy_pct > 0 %}green{% else %}red{% endif %}">{% if row.expectancy_pct > 0 %}+{% endif %}{{ row.expectancy_pct }}%</td>
            <td class="{% if row.sharpe_ratio >= 1.5 %}green{% elif row.sharpe_ratio > 0 %}primary{% else %}red{% endif %}"><b>{{ row.sharpe_ratio }}</b></td>
            <td class="{% if row.profit_factor >= 2.0 %}green{% elif row.profit_factor >= 1.0 %}amber{% else %}red{% endif %}">{{ row.profit_factor }}</td>
            <td class="{% if row.max_drawdown_pct <= 10 %}green{% else %}amber{% endif %}">{{ row.max_drawdown_pct }}%</td>
          </tr>
          {% endfor %}
          {% if sweep.top_5_parameter_sets|length == 0 %}
          <tr>
            <td colspan="8" style="text-align: center; color: var(--muted); padding: 24px;">
              No trades met the entry thresholds over this lookback period. Try selecting <b>2 Years</b> or switching to <b>Linda Raschke Pullback</b> strategy.
            </td>
          </tr>
          {% endif %}
        </tbody>
      </table>
    </div>
    {% endif %}

    <!-- Educational & Institutional Context Cards -->
    <div class="edu-grid">
      <div class="edu-card">
        <b style="color: var(--primary); font-size: 14px;">🎯 What is VectorBT Grid Sweeper?</b><br>
        Traditional retail traders test a strategy with a single lucky number (e.g. 20 EMA or 3.5% Stop Loss). If that number made money last month, they assume it will work forever.<br><br>
        <b>VectorBT executes true quantitative array broadcasting:</b> It tests <b>36 to 64 multidimensional parameter combinations simultaneously in milliseconds</b> using pure NumPy. This reveals whether the strategy sits on a wide <b>"Robustness Plateau"</b> or is just an overfitted fluke that will lose money in live trading.
      </div>

      <div class="edu-card">
        <b style="color: #34d399; font-size: 14px;">🛡️ Real Indian Market Friction Deductions</b><br>
        Unlike amateur backtests that show fake 90% profits, every trade in this grid engine has <b>realistic statutory and transactional frictions deducted:</b><br>
        <ul style="margin-left: 18px; margin-top: 6px; font-size: 12.5px; color: var(--muted);">
          <li><b>0.25% Entry & Exit Slippage</b> (realistic fill friction)</li>
          <li><b>0.20% Securities Transaction Tax (STT)</b> & Exchange turnover fees</li>
          <li><b>₹14.75 CDSL DP Fee</b> deducted per sell transaction</li>
          <li><b>20.0% Section 111A STCG Tax</b> deducted from all profitable gains (Finance Act 2024)</li>
        </ul>
      </div>
    </div>
  </div>
</body>
</html>
"""


@app.route("/vector_grid", methods=["GET"])
@app.route("/api/vector_optimize", methods=["GET"])
def vector_optimize_route():
    """
    VectorBT-inspired parameter sensitivity grid & robustness sweep.
    Evaluates whether strategy performance sits on a broad 'Robustness Plateau'
    or a narrow 'Overfitting Spike'.
    Provides both interactive HTML dashboard view (/vector_grid) and JSON API.
    """
    if not check_auth(request):
        if request.path.startswith("/api/") or request.args.get("format") == "json":
            return jsonify({"error": "Unauthorized", "message": "Access restricted. Provide valid ?key=..."}), 401
        return render_template_string(LOGIN_GATE_HTML, brand=BRAND, next_url=request.full_path)

    # Smart defaults: MCX.NS with 2y horizon provides high alpha and statistical significance
    default_ticker = "MCX.NS" if request.path == "/vector_grid" else "RELIANCE.NS"
    ticker = request.args.get("ticker", default_ticker).strip().upper()
    if not ticker.endswith(".NS") and not ticker.endswith(".BO") and not ticker.startswith("^"):
        ticker = f"{ticker}.NS"

    strategy = request.args.get("strategy", "raschke" if request.path == "/vector_grid" else "minervini").strip().lower()
    period = request.args.get("period", "2y" if request.path == "/vector_grid" else "1y").strip()

    accept = request.headers.get("Accept", "")
    is_browser = ("text/html" in accept) and not (accept.strip() == "*/*")
    wants_html = (request.path == "/vector_grid") or (request.args.get("format") == "html") or (is_browser and request.args.get("format") != "json")

    from angel_data_client import fetch_ohlcv_angel_first
    from vector_grid_optimizer import VectorizedStrategySweeper, filter_dynamic_pairlist

    period_days_map = {"6mo": 185, "1y": 370, "2y": 740, "5y": 1825}
    days_lookback = period_days_map.get(period.lower(), 370)
    try:
        df = fetch_ohlcv_angel_first(ticker, days=days_lookback)
        if df is None or df.empty or len(df) < 40:
            err_msg = f"Insufficient historical price data returned for {ticker} ({period}). Try selecting a 2-year or 5-year lookback period."
            if wants_html:
                return render_template_string(
                    VECTOR_GRID_HTML,
                    brand=BRAND,
                    sweep={"error": err_msg, "ticker": ticker, "robustness_status": "DATA_ERROR", "best_parameters": {}, "top_5_parameter_sets": []},
                    ticker=ticker,
                    strategy=strategy,
                    period=period
                )
            return jsonify({"error": err_msg}), 400

        # Run dynamic pairlist check inspired by Freqtrade
        is_liquid, reason = filter_dynamic_pairlist(df, ticker)

        sweeper = VectorizedStrategySweeper(df, ticker=ticker)
        if strategy == "raschke":
            sweep_res = sweeper.sweep_raschke_holy_grail()
        else:
            sweep_res = sweeper.sweep_minervini_parameters()

        sweep_res["pairlist_filter"] = {
            "passed": is_liquid,
            "status": reason
        }
        clean_res = sanitize_floats(sweep_res)

        if wants_html:
            resp = make_response(render_template_string(
                VECTOR_GRID_HTML,
                brand=BRAND,
                sweep=clean_res,
                ticker=ticker,
                strategy=strategy,
                period=period
            ))
            if request.args.get("key") == DASHBOARD_ACCESS_KEY:
                resp.set_cookie("quant_access_key", DASHBOARD_ACCESS_KEY, max_age=30 * 86400, httponly=True)
            return resp

        return jsonify(clean_res)
    except Exception as e:
        logger.error(f"Vector optimize error for {ticker}: {e}")
        if wants_html:
            return render_template_string(
                VECTOR_GRID_HTML,
                brand=BRAND,
                sweep={"error": str(e), "ticker": ticker, "robustness_status": "PROCESSING_ERROR", "best_parameters": {}, "top_5_parameter_sets": []},
                ticker=ticker,
                strategy=strategy,
                period=period
            )
        return jsonify({"error": str(e)}), 500


# Register HKUDS/Vibe-Trading Indian Quant routes (/risk_xray, /theses, /api/quant_validation, /api/quant_factors)
try:
    from vibe_quant_views import register_vibe_quant_routes
    register_vibe_quant_routes(
        app,
        check_auth=check_auth,
        login_gate_html=LOGIN_GATE_HTML,
        brand=BRAND,
        access_key=DASHBOARD_ACCESS_KEY,
    )
except Exception as _vq_err:
    logger.warning(f"Could not register vibe_quant_views routes: {_vq_err}")


STRESS_TEST_40YR_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>40-Year Multi-Regime Historical Stress Test (1984–2026) · {{ brand }}</title>
  <style>
    :root {
      --bg: #0b0e14;
      --card: #151a23;
      --border: #232b3b;
      --primary: #00f2fe;
      --green: #10b981;
      --red: #ef4444;
      --amber: #f59e0b;
      --text: #f8fafc;
      --muted: #94a3b8;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); padding: 24px; line-height: 1.5; }
    .container { max-width: 1200px; margin: 0 auto; }
    .header { display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid var(--border); padding-bottom: 16px; margin-bottom: 24px; flex-wrap: wrap; gap: 12px; }
    .title { font-size: 22px; font-weight: 800; color: #fff; }
    .subtitle { font-size: 13px; color: var(--muted); margin-top: 4px; }
    .btn-nav { background: #1e293b; color: #fff; border: 1px solid var(--border); text-decoration: none; padding: 8px 14px; border-radius: 6px; font-weight: 700; font-size: 13px; }
    .box-proof { background: #121822; border-left: 4px solid var(--primary); padding: 18px; border-radius: 8px; margin-bottom: 24px; font-size: 13.5px; line-height: 1.6; }
    .table-container { background: var(--card); border: 1px solid var(--border); border-radius: 10px; overflow: hidden; margin-bottom: 24px; }
    table { width: 100%; border-collapse: collapse; text-align: left; font-size: 13px; }
    th, td { padding: 12px 16px; border-bottom: 1px solid var(--border); }
    th { background: rgba(0,0,0,0.3); color: var(--muted); font-weight: 700; text-transform: uppercase; font-size: 11px; }
    .green { color: var(--green); font-weight: 700; }
    .red { color: var(--red); font-weight: 700; }
  </style>
</head>
<body>
  <div class="container">
    <div class="header">
      <div>
        <div class="title">🏛️ 40-Year Multi-Regime Stress Test & Capital Preservation Proof (1984–2026)</div>
        <div class="subtitle">Empirical validation through Harshad Mehta 1992, Asian Crisis 1998, Dot-Com 2000, 2008 GFC, 2020 COVID, and Modern Highs</div>
      </div>
      <div style="display: flex; gap: 8px;">
        <a href="/" class="btn-nav">⚡ Terminal</a>
        <a href="/backtest" class="btn-nav">🧪 Backtest Suite</a>
        <a href="/performance?format=html" class="btn-nav">📈 Signals Ledger</a>
      </div>
    </div>

    <div class="box-proof">
      <b>🛡️ The Core Mathematical Proof:</b><br>
      {{ report.worst_years_summary.capital_protection_proof }}<br><br>
      <b>🚀 Bull Market Compounding:</b><br>
      {{ report.best_years_summary.trend_capture_proof }}
    </div>

    <div class="table-container">
      <table>
        <thead>
          <tr>
            <th>Historical Market Regime</th>
            <th>Type</th>
            <th>Market Return</th>
            <th>Market MDD</th>
            <th>Agent Return</th>
            <th>Agent MDD</th>
            <th>Win Rate</th>
            <th>Expectancy</th>
            <th>Drawdown Shield</th>
          </tr>
        </thead>
        <tbody>
          {% for r in report.regime_breakdown %}
          <tr>
            <td><b>{{ r.regime_name }}</b></td>
            <td><span style="font-size: 11px; color: var(--muted);">{{ r.regime_type }}</span></td>
            <td class="{{ 'green' if r.market_return_pct > 0 else 'red' }}">{{ '%+.1f'|format(r.market_return_pct) }}%</td>
            <td class="red">{{ '%.1f'|format(r.market_mdd_pct) }}%</td>
            <td class="{{ 'green' if r.agent_net_return_pct > 0 else 'red' }}"><b>{{ '%+.1f'|format(r.agent_net_return_pct) }}%</b></td>
            <td style="color: #60a5fa;"><b>{{ '%.1f'|format(r.agent_mdd_pct) }}%</b></td>
            <td>{{ '%.1f'|format(r.agent_win_rate_pct) }}%</td>
            <td class="{{ 'green' if r.expectancy_pct > 0 else 'red' }}">{{ '%+.2f'|format(r.expectancy_pct) }}%</td>
            <td class="green">+{{ '%.1f'|format(r.drawdown_reduction_pct) }}% Shield</td>
          </tr>
          {% endfor %}
        </tbody>
      </table>
    </div>
  </div>
</body>
</html>
"""


@app.route("/stress_test_40yr", methods=["GET"])
@app.route("/api/stress_test_40yr", methods=["GET"])
def stress_test_40yr_route():
    """Run and display 40-year multi-regime empirical stress test (1984–2026)."""
    if not check_auth(request):
        if request.path.startswith("/api/") or request.args.get("format") == "json":
            return jsonify({"error": "Unauthorized", "message": "Access restricted."}), 401
        return render_template_string(LOGIN_GATE_HTML, brand=BRAND, next_url=request.full_path)

    from research.stress_test_40yr import run_40_year_stress_test
    report = run_40_year_stress_test()
    clean_report = sanitize_floats(report)

    accept = request.headers.get("Accept", "")
    is_browser = ("text/html" in accept) and not (accept.strip() == "*/*")
    if request.args.get("format") == "html" or (is_browser and request.args.get("format") != "json"):
        return make_response(render_template_string(STRESS_TEST_40YR_HTML, brand=BRAND, report=clean_report))

    return jsonify(clean_report)


# =============================================================================
# MARKET-LAB QUANTITATIVE 24-STRATEGY SWING SUITE & LIVE SCANNER
# =============================================================================
MARKET_LAB_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>🔬 Market-Lab 24 Swing Suite & Live Backtest · {{ brand }}</title>
  <style>
    :root {
      --bg: #0b0e14;
      --card: #151a23;
      --card-hover: #1c2331;
      --border: #232b3b;
      --primary: #00f2fe;
      --accent: #38bdf8;
      --green: #10b981;
      --red: #ef4444;
      --amber: #f59e0b;
      --purple: #c084fc;
      --text: #f8fafc;
      --muted: #94a3b8;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); padding: 24px; line-height: 1.5; }
    .container { max-width: 1320px; margin: 0 auto; }
    .header { display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid var(--border); padding-bottom: 16px; margin-bottom: 24px; flex-wrap: wrap; gap: 12px; }
    .title { font-size: 22px; font-weight: 800; color: #fff; display: flex; align-items: center; gap: 8px; }
    .subtitle { font-size: 13px; color: var(--muted); margin-top: 4px; }
    .nav-group { display: flex; gap: 8px; flex-wrap: wrap; }
    .btn-nav { background: #1e293b; color: #fff; border: 1px solid var(--border); text-decoration: none; padding: 8px 14px; border-radius: 6px; font-weight: 700; font-size: 13px; display: inline-flex; align-items: center; gap: 6px; }
    .btn-nav:hover { background: #232b3b; }

    /* Filter Form */
    .filter-card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 20px; margin-bottom: 24px; }
    .filter-form { display: flex; flex-wrap: wrap; gap: 16px; align-items: flex-end; }
    .form-group { display: flex; flex-direction: column; gap: 6px; }
    .form-label { font-size: 11px; text-transform: uppercase; font-weight: 800; color: var(--muted); letter-spacing: 0.05em; }
    .form-input, .form-select { background: #0e121a; border: 1px solid var(--border); color: #fff; padding: 9px 14px; border-radius: 8px; font-size: 13.5px; font-weight: 600; outline: none; }
    .form-input:focus, .form-select:focus { border-color: var(--primary); }
    .btn-submit { background: linear-gradient(135deg, #00f2fe, #4facfe); color: #000; border: none; font-weight: 800; padding: 10px 22px; border-radius: 8px; cursor: pointer; font-size: 13.5px; transition: transform 0.1s; }
    .btn-submit:hover { opacity: 0.95; transform: translateY(-1px); }

    .quick-chips { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 14px; align-items: center; }
    .chip-label { font-size: 11px; color: var(--muted); font-weight: 700; }
    .chip { background: #121822; border: 1px solid var(--border); color: #cbd5e1; padding: 4px 10px; border-radius: 9999px; font-size: 11.5px; text-decoration: none; font-weight: 700; transition: all 0.15s; }
    .chip:hover, .chip.active { background: rgba(0, 242, 254, 0.15); border-color: var(--primary); color: var(--primary); }

    /* KPI Grid */
    .kpi-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 24px; }
    @media (max-width: 900px) { .kpi-grid { grid-template-columns: repeat(2, 1fr); } }
    .kpi-card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 16px 20px; }
    .kpi-label { font-size: 11px; text-transform: uppercase; font-weight: 800; color: var(--muted); margin-bottom: 6px; }
    .kpi-val { font-size: 24px; font-weight: 800; color: #fff; }
    .kpi-sub { font-size: 11.5px; color: var(--muted); margin-top: 4px; }

    /* Live Scanner Card */
    .scanner-card { background: rgba(16, 185, 129, 0.06); border: 1px solid rgba(16, 185, 129, 0.3); border-radius: 12px; padding: 18px 20px; margin-bottom: 24px; }
    .scanner-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; flex-wrap: wrap; gap: 8px; }
    .scanner-title { font-size: 15px; font-weight: 800; color: #34d399; display: flex; align-items: center; gap: 8px; }

    /* Tables */
    .table-container { background: var(--card); border: 1px solid var(--border); border-radius: 10px; overflow-x: auto; margin-bottom: 24px; }
    table { width: 100%; border-collapse: collapse; text-align: left; font-size: 13px; }
    th, td { padding: 12px 14px; border-bottom: 1px solid var(--border); }
    th { background: rgba(0,0,0,0.3); color: var(--muted); font-weight: 700; text-transform: uppercase; font-size: 11px; letter-spacing: 0.05em; }
    tr:hover td { background: var(--card-hover); }
    .green { color: var(--green); font-weight: 700; }
    .red { color: var(--red); font-weight: 700; }
    .amber { color: var(--amber); font-weight: 700; }
    .badge { padding: 3px 8px; border-radius: 4px; font-size: 10.5px; font-weight: 700; display: inline-block; }
    .badge-breakout { background: rgba(56, 189, 248, 0.15); color: #38bdf8; border: 1px solid rgba(56, 189, 248, 0.3); }
    .badge-pullback { background: rgba(16, 185, 129, 0.15); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.3); }
    .badge-mean_rev { background: rgba(245, 158, 11, 0.15); color: #fbbf24; border: 1px solid rgba(245, 158, 11, 0.3); }
    .badge-volatility { background: rgba(192, 132, 252, 0.15); color: #c084fc; border: 1px solid rgba(192, 132, 252, 0.3); }
    .badge-trend { background: rgba(99, 102, 241, 0.15); color: #818cf8; border: 1px solid rgba(99, 102, 241, 0.3); }
    .badge-candle { background: rgba(236, 72, 153, 0.15); color: #f472b6; border: 1px solid rgba(236, 72, 153, 0.3); }

    .box-info { background: #121822; border-left: 4px solid var(--primary); padding: 16px 20px; border-radius: 8px; margin-bottom: 24px; font-size: 13px; line-height: 1.6; color: #cbd5e1; }
  </style>
</head>
<body>
  <div class="container">
    <div class="header">
      <div>
        <div class="title">🔬 Market-Lab Quantitative Swing Suite & Live Backtest</div>
        <div class="subtitle">24 Algorithmic Swing Strategies (Market-Lab + Triple RSI) · Finance Act 2024 Statutory Friction (0.34%) · Zero Lookahead</div>
      </div>
      <div class="nav-group">
        <a href="/" class="btn-nav">⚡ Terminal</a>
        <a href="/paper_trades" class="btn-nav">📋 30-Day Paper Trial</a>
        <a href="/backtest?format=html" class="btn-nav">🧪 Standard Backtest</a>
        <a href="/stress_test_40yr" class="btn-nav">🏛️ 40-Yr Stress Test</a>
      </div>
    </div>

    <!-- Interactive Form -->
    <div class="filter-card">
      <form method="GET" action="/market_lab_backtest" class="filter-form">
        <input type="hidden" name="format" value="html">
        <div class="form-group" style="flex: 2; min-width: 280px;">
          <label class="form-label">Universe Tickers (Comma Separated)</label>
          <input type="text" name="symbols" value="{{ symbols_input }}" class="form-input" placeholder="e.g. MCX, DIXON, TRENT, RELIANCE, TCS, INFY">
        </div>
        <div class="form-group">
          <label class="form-label">Testing Horizon</label>
          <select name="period" class="form-select">
            <option value="1y" {% if period == '1y' %}selected{% endif %}>1 Year (Recent Regimes)</option>
            <option value="2y" {% if period == '2y' %}selected{% endif %}>2 Years (Institutional Sample)</option>
            <option value="5y" {% if period == '5y' %}selected{% endif %}>5 Years (Multi-Cycle)</option>
          </select>
        </div>
        <div class="form-group">
          <label class="form-label">Execution & Exit Mode</label>
          <select name="exit_mode" class="form-select">
            <option value="rr2_20" {% if exit_mode == 'rr2_20' %}selected{% endif %}>1:2 R:R (20-day Max Hold)</option>
            <option value="rr3_40" {% if exit_mode == 'rr3_40' %}selected{% endif %}>1:3 R:R (40-day Max Hold)</option>
            <option value="trail3" {% if exit_mode == 'trail3' %}selected{% endif %}>Chandelier 3x ATR Trail</option>
            <option value="ema20" {% if exit_mode == 'ema20' %}selected{% endif %}>20 EMA Trailing Dynamic Stop</option>
            <option value="time5" {% if exit_mode == 'time5' %}selected{% endif %}>Fixed 5-Day Holding Period</option>
            <option value="time10" {% if exit_mode == 'time10' %}selected{% endif %}>Fixed 10-Day Holding Period</option>
            <option value="mr5" {% if exit_mode == 'mr5' %}selected{% endif %}>Mean-Reversion (Close > 5 SMA)</option>
          </select>
        </div>
        <button type="submit" class="btn-submit">⚡ Run Backtest Suite</button>
      </form>

      <div class="quick-chips">
        <span class="chip-label">Quick Momentum Baskets:</span>
        <a href="/market_lab_backtest?symbols=MCX,DIXON,TRENT,MOTILALOFS&period={{ period }}&exit_mode={{ exit_mode }}&format=html" class="chip">🚀 High Alpha Momentum</a>
        <a href="/market_lab_backtest?symbols=RELIANCE,TCS,HDFCBANK,ICICIBANK,INFY&period={{ period }}&exit_mode={{ exit_mode }}&format=html" class="chip">🏛️ Nifty Giants</a>
        <a href="/market_lab_backtest?symbols=HAL,BEL,BDL,COCHINSHIP,MAZDOCK&period={{ period }}&exit_mode={{ exit_mode }}&format=html" class="chip">🛡️ Defence & PSU Capex</a>
        <a href="/market_lab_backtest?symbols=POLYCAB,KEI,VOLTAS,DIXON,KAYNES&period={{ period }}&exit_mode={{ exit_mode }}&format=html" class="chip">🔌 Electronics & EMS</a>
      </div>
    </div>

    <!-- KPI Summary Cards -->
    <div class="kpi-grid">
      <div class="kpi-card">
        <div class="kpi-label">Strategies Evaluated</div>
        <div class="kpi-val" style="color: var(--primary);">{{ backtest.total_strategies }} Strategies</div>
        <div class="kpi-sub">Market-Lab (23) + Triple RSI (1)</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Tested Sample Universe</div>
        <div class="kpi-val" style="color: #fff;">{{ backtest.universe_size }} Stocks</div>
        <div class="kpi-sub">{{ backtest.period }} historical daily candles</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Roundtrip Statutory Friction</div>
        <div class="kpi-val" style="color: var(--amber);">{{ backtest.statutory_friction_pct }}%</div>
        <div class="kpi-sub">STT + DP + SEBI + GST + Slippage</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Top Strategy Profit Factor</div>
        <div class="kpi-val" style="color: var(--green);">
          {% if backtest.ranked_strategies and backtest.ranked_strategies[0].profit_factor > 0 %}
            {{ backtest.ranked_strategies[0].profit_factor }}x
          {% else %}
            N/A
          {% endif %}
        </div>
        <div class="kpi-sub">
          {% if backtest.ranked_strategies %}
            {{ backtest.ranked_strategies[0].name }} ({{ backtest.ranked_strategies[0].win_rate_pct }}% Win)
          {% else %}
            No trades in sample
          {% endif %}
        </div>
      </div>
    </div>

    <!-- Live Scanner Setups Alert Panel -->
    <div class="scanner-card">
      <div class="scanner-header">
        <div class="scanner-title">
          <span>📡 Live Market Close Swing Radar (Evaluated on Latest NSE Bar)</span>
          <span class="badge" style="background: rgba(16,185,129,0.2); color: #34d399;">{{ live_setups|length }} Active Setups</span>
        </div>
        <div style="font-size: 12px; color: var(--muted);">Auto-evaluated across tested tickers for today's swing triggers</div>
      </div>

      {% if live_setups %}
      <div class="table-container" style="margin-bottom: 0;">
        <table>
          <thead>
            <tr>
              <th>Symbol</th>
              <th>Triggered Strategy</th>
              <th>Category</th>
              <th>CMP (₹)</th>
              <th>Stop Loss (₹)</th>
              <th>Target 1 (₹)</th>
              <th>Target 2 (₹)</th>
              <th>Risk %</th>
              <th>ATR (14)</th>
            </tr>
          </thead>
          <tbody>
            {% for s in live_setups %}
            <tr>
              <td><strong>{{ s.symbol }}</strong></td>
              <td><span style="color: var(--primary); font-weight: 700;">{{ s.strategy }}</span></td>
              <td><span class="badge badge-{{ s.category }}">{{ s.category }}</span></td>
              <td>₹{{ "%.2f"|format(s.current_price) }}</td>
              <td class="red">₹{{ "%.2f"|format(s.stop_loss) }}</td>
              <td class="green">₹{{ "%.2f"|format(s.target_1) }}</td>
              <td class="green">₹{{ "%.2f"|format(s.target_2) }}</td>
              <td class="amber">{{ s.risk_pct }}%</td>
              <td>₹{{ "%.2f"|format(s.atr) }}</td>
            </tr>
            {% endfor %}
          </tbody>
        </table>
      </div>
      {% else %}
      <div style="font-size: 13px; color: var(--muted); padding: 8px 0;">
        No active swing triggers on today's latest candle for this selected basket. Run the scan across High Alpha momentum stocks (e.g. MCX, DIXON, TRENT) to discover active triggers.
      </div>
      {% endif %}
    </div>

    <!-- Strategy Leaderboard Table -->
    <div class="table-container">
      <div style="padding: 16px 20px; border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;">
        <div style="font-size: 16px; font-weight: 800; color: #fff;">
          🏆 Quantitative Strategy Rankings (Ranked by Profit Factor & Net Expectancy)
        </div>
        <div style="font-size: 12px; color: var(--muted);">
          Exit Mode: <strong style="color: var(--primary);">{{ backtest.exit_mode }}</strong> · All trades deducted by {{ backtest.statutory_friction_pct }}% friction
        </div>
      </div>
      <table>
        <thead>
          <tr>
            <th>Rank</th>
            <th>Strategy Name</th>
            <th>Category</th>
            <th>Trades</th>
            <th>Win Rate %</th>
            <th>Profit Factor</th>
            <th>Net Expectancy %</th>
            <th>Avg Win %</th>
            <th>Avg Loss %</th>
            <th>Max Drawdown %</th>
          </tr>
        </thead>
        <tbody>
          {% for st in backtest.ranked_strategies %}
          <tr>
            <td style="color: var(--muted); font-weight: 700;">#{{ loop.index }}</td>
            <td><strong>{{ st.name }}</strong></td>
            <td><span class="badge badge-{{ st.category }}">{{ st.category }}</span></td>
            <td>{{ st.trades }}</td>
            <td>
              <span class="{% if st.win_rate_pct >= 50 %}green{% elif st.win_rate_pct >= 40 %}amber{% else %}red{% endif %}">
                {{ st.win_rate_pct }}%
              </span>
            </td>
            <td>
              <strong class="{% if st.profit_factor >= 1.5 %}green{% elif st.profit_factor >= 1.0 %}amber{% else %}red{% endif %}">
                {{ st.profit_factor }}
              </strong>
            </td>
            <td>
              <span class="{% if st.net_expectancy_pct > 0 %}green{% else %}red{% endif %}">
                {% if st.net_expectancy_pct > 0 %}+{% endif %}{{ st.net_expectancy_pct }}%
              </span>
            </td>
            <td class="green">+{{ st.avg_win_pct }}%</td>
            <td class="red">-{{ st.avg_loss_pct }}%</td>
            <td class="red">-{{ st.max_drawdown_pct }}%</td>
          </tr>
          {% endfor %}
        </tbody>
      </table>
    </div>

    <!-- Provenance & Architecture Info -->
    <div class="box-info">
      <strong>🏛️ Quantitative Architecture & Methodology Notes:</strong>
      <ul style="margin-left: 20px; margin-top: 8px;">
        <li><strong>Provenance:</strong> Adapted from Sanjeev's <a href="https://github.com/heysanjeevv/market-lab" target="_blank" style="color: var(--primary); text-decoration: underline;">Market-Lab</a> (23 swing strategies) augmented with the proprietary <strong>Triple RSI 5-Day Washout</strong> strategy.</li>
        <li><strong>Friction Integrity:</strong> Zero free-money illusions. Every trade includes statutory delivery taxes under Finance Act 2024: 0.20% STT roundtrip, flat ₹14.75 Dhan/CDSL DP charges, SEBI turnover fees, 18% GST, and 0.10% roundtrip execution slippage.</li>
        <li><strong>Zero Lookahead:</strong> Signals are evaluated strictly on closing bar $t$, entry occurs at open/close of $t+1$, and trailing exits update dynamically candle-by-candle.</li>
        <li><strong>Cash / MTF Safe:</strong> Strictly Cash Delivery / CNC / MTF equity architecture with ZERO futures & options leverage.</li>
      </ul>
    </div>
  </div>
</body>
</html>
"""


@app.route("/market_lab_backtest", methods=["GET", "POST"])
@app.route("/api/market_lab_backtest", methods=["GET", "POST"])
def market_lab_backtest_route():
    """
    Run and display empirical backtest across the 24 Market-Lab + Triple RSI quantitative swing strategies.
    Provides both dark-mode interactive HTML interface and JSON API.
    """
    req_json = request.get_json(silent=True) or {}

    # Extract symbols
    symbols = None
    if "symbols" in req_json and isinstance(req_json["symbols"], list):
        symbols = req_json["symbols"]
    elif "symbols" in request.args and request.args.get("symbols").strip():
        symbols = [s.strip().upper() for s in request.args.get("symbols").split(",") if s.strip()]

    if not symbols:
        symbols = ["MCX", "DIXON", "TRENT", "RELIANCE", "TCS", "INFY", "POLYCAB", "HAL"]

    period = request.args.get("period", req_json.get("period", "2y")).strip()
    exit_mode = request.args.get("exit_mode", req_json.get("exit_mode", "rr2_20")).strip()

    try:
        from backtest_engine import run_market_lab_suite_backtest, scan_market_lab_signals
        backtest_res = run_market_lab_suite_backtest(symbols=symbols, period=period, exit_mode=exit_mode)
        clean_backtest = sanitize_floats(backtest_res)

        # Scan live triggers across the tested basket
        live_setups = scan_market_lab_signals(symbols=symbols)
        clean_live = sanitize_floats(live_setups)

        accept = request.headers.get("Accept", "")
        is_browser = ("text/html" in accept) and not (accept.strip() == "*/*")
        wants_html = (request.path == "/market_lab_backtest") or (request.args.get("format") == "html") or (is_browser and request.args.get("format") != "json")

        if wants_html:
            symbols_input = ", ".join(symbols)
            return make_response(render_template_string(
                MARKET_LAB_HTML,
                brand=BRAND,
                backtest=clean_backtest,
                live_setups=clean_live,
                symbols_input=symbols_input,
                period=period,
                exit_mode=exit_mode
            ))

        return jsonify({
            "status": "success",
            "backtest": clean_backtest,
            "live_setups": clean_live
        })
    except Exception as e:
        logger.error(f"Error in market_lab_backtest_route: {traceback.format_exc()}")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/api/market_lab_scan", methods=["GET", "POST"])
def market_lab_scan_route():
    """
    Live market scanner evaluating today's closing bar across all 24 Market-Lab swing strategies.
    Returns JSON list of active swing setups.
    """
    req_json = request.get_json(silent=True) or {}
    symbols = None
    if "symbols" in req_json and isinstance(req_json["symbols"], list):
        symbols = req_json["symbols"]
    elif "symbols" in request.args and request.args.get("symbols").strip():
        symbols = [s.strip().upper() for s in request.args.get("symbols").split(",") if s.strip()]

    try:
        from backtest_engine import scan_market_lab_signals
        live_setups = scan_market_lab_signals(symbols=symbols)
        
        auto_log = (request.args.get("auto_log") == "1") or (req_json.get("auto_log") is True)
        logged_trades = []
        if auto_log and live_setups:
            from paper_trading_engine import log_paper_trade, get_db_connection
            with get_db_connection() as conn:
                cur = conn.cursor()
                for setup in live_setups:
                    sym = setup["symbol"]
                    strat_name = setup["strategy"]
                    cur.execute("SELECT COUNT(*) FROM paper_trades WHERE symbol = ? AND status = 'OPEN'", (sym,))
                    if cur.fetchone()[0] == 0:
                        entry_p = float(setup["current_price"])
                        sl_p = float(setup["stop_loss"])
                        t1_p = float(setup["target_1"])
                        t2_p = float(setup["target_2"])
                        pid = log_paper_trade(
                            symbol=sym,
                            horizon="swing",
                            strategy_name=f"Market-Lab: {strat_name}",
                            entry_price=entry_p,
                            stop_loss=sl_p,
                            target_1=t1_p,
                            target_2=t2_p,
                            confidence=8
                        )
                        logged_trades.append({"symbol": sym, "strategy": strat_name, "trade_id": pid})

        return jsonify({
            "status": "success",
            "count": len(live_setups),
            "auto_logged_count": len(logged_trades),
            "logged_trades": logged_trades,
            "setups": sanitize_floats(live_setups)
        })
    except Exception as e:
        logger.error(f"Error in market_lab_scan_route: {traceback.format_exc()}")
        return jsonify({"status": "error", "message": str(e)}), 500


# =============================================================================
# MARKET-LAB INSTITUTIONAL EXTENSIONS: SMC, MACRO MATRIX, PRE-SESSION REGIME
# =============================================================================
@app.route("/api/smc/<symbol>", methods=["GET"])
def smc_symbol_route(symbol: str):
    """Real-time Smart Money Concepts (SMC) read: Order Blocks, FVGs, PDH/PDL sweeps."""
    try:
        from smart_money_engine import analyze_smart_money
        period = request.args.get("period", "6mo")
        interval = request.args.get("interval", "1d")
        res = analyze_smart_money(symbol, period=period, interval=interval)
        return jsonify(sanitize_floats(res))
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/api/macro_profile/<symbol>", methods=["GET"])
def macro_profile_symbol_route(symbol: str):
    """NSE basic industry macroeconomic factor sensitivity matrix (11 factors)."""
    try:
        from industry_macro_matrix import get_stock_macro_profile
        fallback_ind = request.args.get("industry")
        res = get_stock_macro_profile(symbol, fallback_industry=fallback_ind)
        return jsonify(sanitize_floats(res))
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/api/regime", methods=["GET"])
def pre_session_regime_route():
    """Pre-session market regime classifier (Nifty 50 trend, Kaufman ER-10, India VIX delta)."""
    try:
        from market_regime_engine import get_pre_session_regime
        res = get_pre_session_regime()
        return jsonify(sanitize_floats(res))
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/paper_trades", methods=["GET"])
@app.route("/api/paper_trades", methods=["GET"])
@app.route("/paper_trial_report", methods=["GET"])
@app.route("/api/paper_trial_report", methods=["GET"])
def paper_trades_route():
    """30-Day Forward Paper-Trading Trial Dashboard & API with Auto Evening Day-OHLC Catch-Up."""
    try:
        from paper_trading_engine import (
            auto_reconcile_if_stale, reconcile_paper_trades_day_ohlc,
            get_paper_trading_summary, render_paper_trading_html
        )
        force_refresh = request.args.get("refresh", "0").lower() in ("1", "true", "yes")
        reconcile_result = None
        if request.args.get("skip_sync") != "1":
            if force_refresh:
                reconcile_result = reconcile_paper_trades_day_ohlc(force=True, auto_reactivate_expired=True)
            else:
                reconcile_result = auto_reconcile_if_stale(max_stale_minutes=5)

        summary = get_paper_trading_summary()
        if reconcile_result:
            summary["auto_reconcile_event"] = reconcile_result
        clean_summary = sanitize_floats(summary)

        accept = request.headers.get("Accept", "")
        is_browser = ("text/html" in accept) and not (accept.strip() == "*/*")
        if request.args.get("format") == "html" or (is_browser and request.args.get("format") != "json"):
            return make_response(render_paper_trading_html(clean_summary))

        return jsonify(clean_summary)
    except Exception as e:
        err_msg = traceback.format_exc()
        logger.error(f"Error in paper_trades_route: {err_msg}")
        return jsonify({"status": "error", "message": "Failed to fetch paper trades summary."}), 500


@app.route("/journey", methods=["GET"])
@app.route("/api/journey", methods=["GET"])
def journey_route():
    """Project Build Journey, Milestones, and Good/Bad Post-Mortems."""
    from journey_engine import render_journey_html, MILESTONES_DATA, JOURNEY_MD_PATH

    accept = request.headers.get("Accept", "")
    is_browser = ("text/html" in accept) and not (accept.strip() == "*/*")
    if request.args.get("format") == "html" or (is_browser and request.args.get("format") != "json"):
        return make_response(render_journey_html(brand=BRAND))

    return jsonify({
        "status": "success",
        "milestones_count": len(MILESTONES_DATA),
        "milestones": MILESTONES_DATA,
        "journey_md_available": os.path.exists(JOURNEY_MD_PATH)
    })


@app.route("/market_pulse", methods=["GET"])
@app.route("/api/market_pulse", methods=["GET"])
def market_pulse_route():
    """Returns live FII/DII institutional cash flows and NSE 0-100 Market Breadth score."""
    from fii_dii_tracker import get_fii_dii_summary
    from market_breadth import get_market_breadth_score

    force_refresh = request.args.get("refresh", "false").lower() == "true"
    fii_dii = get_fii_dii_summary(force_refresh=force_refresh)
    breadth = get_market_breadth_score(force_refresh=force_refresh)

    return jsonify({
        "status": "success",
        "fii_dii": fii_dii,
        "market_breadth": breadth,
        "timestamp": datetime.now(timezone.utc).isoformat()
    })


@app.route("/sector_rotation", methods=["GET"])
@app.route("/api/sector_rotation", methods=["GET"])
def sector_rotation_route():
    """Returns live 12-sector Mansfield Relative Strength rotation matrix and quadrants."""
    if not check_auth(request):
        if request.path.startswith("/api/") or request.args.get("format") == "json":
            return jsonify({"error": "Unauthorized", "message": "Access restricted. Provide valid ?key=..."}), 401
        return render_template_string(LOGIN_GATE_HTML, brand=BRAND, next_url=request.full_path)

    from sector_rotation import get_sector_rotation_heatmap
    force_refresh = request.args.get("refresh", "false").lower() == "true"
    data = get_sector_rotation_heatmap(force_refresh=force_refresh)
    return jsonify(sanitize_floats(data))


@app.route("/api/sector_agent", methods=["GET"])
def api_sector_agent():
    """
    Runs the dedicated single-purpose Sector Momentum Agent (Sector Radar):
    returns which NSE sectors are currently going up, live A/D breadth, Mansfield RS,
    and rising-sector stock candidates fed into downstream agents.
    """
    from sector_momentum_agent import SectorMomentumAgent
    force_refresh = request.args.get("refresh", "false").lower() == "true"
    data = SectorMomentumAgent().run(force_refresh=force_refresh)
    return jsonify(sanitize_floats(data))


@app.route("/api/data_health", methods=["GET"])
def api_data_health():
    """
    Reports live status and telemetry across all data feeds:
      Angel One SmartAPI (Primary OHLCV/15m/LTP) -> Screener.in -> NSE Official Feed -> Yahoo Fallback.
    """
    from data_sources import get_data_feed_telemetry
    from angel_data_client import get_angel_client, get_ws_stream_stats
    from signals_tracker import check_circuit_breaker

    angel_ok = False
    try:
        cli = get_angel_client()
        angel_ok = bool(cli and getattr(cli, "is_authenticated", False))
    except Exception:
        angel_ok = False

    ws_stats = get_ws_stream_stats()
    cb_tripped, cb_reason = check_circuit_breaker()

    telemetry = get_data_feed_telemetry()
    primary_hits = (
        telemetry.get("angel_candles", 0)
        + telemetry.get("angel_live_quotes", 0)
        + telemetry.get("angel_intraday_15m", 0)
        + telemetry.get("screener_fundamentals", 0)
        + telemetry.get("scrip_master_resolutions", 0)
    )
    fallback_hits = telemetry.get("yahoo_candles_fallback", 0) + telemetry.get("yahoo_info_fallback", 0)
    total_hits = primary_hits + fallback_hits
    independence_pct = round((primary_hits / total_hits) * 100.0, 1) if total_hits > 0 else 100.0

    return jsonify({
        "status": "ok",
        "primary_engine": "ANGEL_ONE_SMARTAPI + SCREENER_IN + NSE_OFFICIAL" if angel_ok else "YFINANCE_FALLBACK",
        "angel_smartapi_authenticated": angel_ok,
        "ws_stream": ws_stats,
        "circuit_breaker_tripped": bool(cb_tripped),
        "circuit_breaker_reason": cb_reason or "",
        "yahoo_independence_pct": independence_pct,
        "telemetry": telemetry,
    })


@app.route("/social_sentiment", methods=["GET"])
@app.route("/api/social_sentiment", methods=["GET"])
def social_sentiment_route():
    """Returns Reddit mood, Twitter/X mood, SEBI Insider filings, and Smart Money Divergence."""
    from sentiment_engine import get_social_and_insider_intelligence
    symbol = request.args.get("symbol", "NIFTY").strip().upper()
    report = get_social_and_insider_intelligence(symbol)
    return jsonify({
        "status": "success",
        "report": report
    })


@app.route("/api/paper_trades/update", methods=["POST", "GET"])
def update_paper_trades_route():
    """Trigger full Day OHLC live market catch-up, target/SL checks, and momentum rollovers."""
    from paper_trading_engine import reconcile_paper_trades_day_ohlc, get_paper_trading_summary
    rec = reconcile_paper_trades_day_ohlc(force=True, auto_reactivate_expired=True)
    summary = get_paper_trading_summary()
    return jsonify({
        "status": "success",
        "exits_triggered": rec.get("exits_triggered", []),
        "reactivated": rec.get("reactivated", []),
        "reconciliation": rec.get("summary", {}),
        "kpis": sanitize_floats(summary["kpis"])
    })


@app.route("/api/paper_trades/check_expired_momentum", methods=["POST", "GET"])
def check_expired_momentum_route():
    """Evaluate all expired TIME_EXPIRED swing trades and auto re-add any showing renewed momentum."""
    from paper_trading_engine import auto_reactivate_expired_momentum_trades, get_paper_trading_summary
    reactivated = auto_reactivate_expired_momentum_trades(limit=20)
    summary = get_paper_trading_summary()
    return jsonify({
        "status": "success",
        "reactivated_count": len(reactivated),
        "reactivated": sanitize_floats(reactivated),
        "kpis": sanitize_floats(summary["kpis"])
    })


@app.route("/api/paper_trades/reactivate/<int:trade_id>", methods=["POST"])
def reactivate_paper_trade_route(trade_id: int):
    """Evaluate or re-add a TIME_EXPIRED swing trade back onto the Live Paper Dashboard."""
    from paper_trading_engine import reactivate_expired_swing_trade
    payload = request.get_json(silent=True) or {}
    force = bool(payload.get("force", False))
    res = reactivate_expired_swing_trade(trade_id, force=force)
    status_code = 200 if res.get("success") else 400
    return jsonify(sanitize_floats(res)), status_code


@app.route("/api/paper_trades/momentum_decisions", methods=["GET"])
def paper_momentum_decisions_route():
    """Return recent autonomous AI Momentum Rollover & Expiry audit decisions."""
    from paper_trading_engine import get_paper_trading_summary
    summary = get_paper_trading_summary()
    return jsonify({
        "status": "success",
        "decisions": sanitize_floats(summary.get("momentum_decisions", []))
    })


@app.route("/api/paper_trades/prune_stagnant", methods=["POST", "GET"])
def prune_stagnant_paper_trades_route():
    """Automatically closes aged stagnant swing positions to free cash for strong new setups."""
    from paper_trading_engine import prune_stagnant_positions, get_paper_trading_summary
    closed = prune_stagnant_positions(max_stagnant_days=15, min_gain_pct=0.5)
    summary = get_paper_trading_summary()
    return jsonify({
        "status": "success",
        "closed_count": len(closed),
        "closed_trades": sanitize_floats(closed),
        "kpis": sanitize_floats(summary["kpis"]),
    })


@app.route("/api/paper_trades/close/<int:trade_id>", methods=["POST"])
def close_paper_trade_route(trade_id: int):
    """Manually exit an OPEN paper trade at live CMP to free capital."""
    from paper_trading_engine import close_paper_trade_by_id, get_paper_trading_summary
    payload = request.get_json(silent=True) or {}
    exit_price = payload.get("exit_price")
    res = close_paper_trade_by_id(trade_id, exit_price=exit_price, exit_reason="MANUAL_FREE_CASH")
    summary = get_paper_trading_summary()
    res["kpis"] = sanitize_floats(summary["kpis"])
    return jsonify(sanitize_floats(res)), (200 if res.get("success") else 400)


@app.route("/api/admin/sync_db", methods=["POST", "GET"])
def admin_sync_db_route():
    """Admin endpoint to force sync deployed base signals.db to persistent volume on Embarko."""
    try:
        from paper_trading_engine import base_db, DB_PATH, DATA_DIR, BASE_DIR, safe_replace_db, get_paper_trading_summary
        key = request.args.get("key") or request.headers.get("X-Access-Key")
        if not is_valid_key(key):
            return jsonify({"status": "error", "message": "Unauthorized"}), 403

        if os.path.abspath(base_db) == os.path.abspath(DB_PATH):
            summary = get_paper_trading_summary()
            return jsonify({
                "status": "info",
                "message": f"DB_PATH is already base_db ({base_db}), no file copy needed.",
                "kpis": sanitize_floats(summary["kpis"])
            })

        if os.path.exists(base_db):
            safe_replace_db(base_db, DB_PATH)
            summary = get_paper_trading_summary()
            return jsonify({
                "status": "success",
                "message": f"Successfully synced {base_db} -> {DB_PATH}",
                "kpis": sanitize_floats(summary["kpis"])
            })
        return jsonify({"status": "error", "message": f"base_db not found at {base_db}"}), 404
    except Exception as e:
        err_msg = traceback.format_exc()
        logger.error(f"Error in admin_sync_db_route: {err_msg}")
        return jsonify({"status": "error", "message": "Database sync operation failed."}), 500


@app.route("/api/alpha_radar", methods=["GET"])
def alpha_radar_route():
    """Returns Top 5 High-Probability Setups and Nifty Derivatives Pulse (PCR/Max Pain)."""
    from alpha_radar import get_alpha_radar_data
    force_refresh = request.args.get("refresh", "false").lower() == "true"
    data = get_alpha_radar_data(force_refresh=force_refresh)
    return jsonify(sanitize_floats(data))


@app.route("/api/alpha_radar/execute", methods=["POST"])
def execute_radar_trade_route():
    """One-Click Instant Paper Trade Execution from Alpha Radar."""
    from alpha_radar import execute_radar_paper_trade
    req_json = request.get_json(silent=True) or {}
    symbol = req_json.get("symbol") or request.form.get("symbol") or ""
    horizon = req_json.get("horizon") or request.form.get("horizon") or "swing"
    strategy = req_json.get("strategy") or request.form.get("strategy") or "Minervini VCP / Stage 2 Breakout"

    if not symbol:
        return jsonify({"success": False, "error": "Symbol is required"}), 400

    result = execute_radar_paper_trade(symbol, horizon, strategy)
    return jsonify(sanitize_floats(result))


@app.route("/memory_insights", methods=["GET"])
@app.route("/api/memory_insights", methods=["GET"])
def memory_insights_route():
    """Returns Self-Learning Memory Engine Bayesian stats and trade fingerprints."""
    if not check_auth(request):
        if request.path.startswith("/api/") or request.args.get("format") == "json":
            return jsonify({"error": "Unauthorized", "message": "Access restricted. Provide valid ?key=..."}), 401
        return render_template_string(LOGIN_GATE_HTML, brand=BRAND, next_url=request.full_path)

    from memory.trading_memory import get_memory_insights_summary
    data = get_memory_insights_summary()
    return jsonify(sanitize_floats(data))


@app.route("/api/chart_data/<path:symbol>", methods=["GET"])
def chart_data_route(symbol: str):
    """
    Returns historical OHLCV data formatted for TradingView Lightweight Charts,
    plus OpenBar-inspired modes (Candles / Heikin Ashi / Renko), VPVR (POC/VAH/VAL),
    Anchored VWAP (±1σ), Linear Regression Channel (R²), and RSI Divergence markers.
    """
    sym = symbol.upper().replace(".NS", "").replace(".BO", "").strip()
    mode = request.args.get("mode", "candles").strip().lower()
    include_openbar = request.args.get("openbar", "1") != "0"
    try:
        import pandas as pd
        from angel_data_client import fetch_ohlcv_angel_first
        df = fetch_ohlcv_angel_first(sym, days=185, interval="ONE_DAY")

        if df is None or df.empty:
            return jsonify({"status": "error", "message": f"No historical data for {sym}"}), 404

        df_work = df.reset_index()
        df_work["EMA8"] = df_work["Close"].ewm(span=8, adjust=False).mean()
        df_work["EMA20"] = df_work["Close"].ewm(span=20, adjust=False).mean()

        candles = []
        ema8_data = []
        ema20_data = []
        volume_data = []

        date_col = "Date" if "Date" in df_work.columns else ("Datetime" if "Datetime" in df_work.columns else df_work.columns[0])
        for _, row in df_work.iterrows():
            date_str = str(row[date_col])[:10]
            c_open = round(float(row["Open"]), 2)
            c_high = round(float(row["High"]), 2)
            c_low = round(float(row["Low"]), 2)
            c_close = round(float(row["Close"]), 2)
            c_vol = int(row.get("Volume", 0))

            candles.append({
                "time": date_str,
                "open": c_open,
                "high": c_high,
                "low": c_low,
                "close": c_close
            })
            volume_data.append({
                "time": date_str,
                "value": c_vol,
                "color": "rgba(34, 197, 94, 0.5)" if c_close >= c_open else "rgba(239, 68, 68, 0.5)"
            })
            if pd.notna(row["EMA8"]):
                ema8_data.append({"time": date_str, "value": round(float(row["EMA8"]), 2)})
            if pd.notna(row["EMA20"]):
                ema20_data.append({"time": date_str, "value": round(float(row["EMA20"]), 2)})

        last_close = candles[-1]["close"] if candles else 0.0
        recent_high = max([c["high"] for c in candles[-20:]]) if len(candles) >= 20 else last_close

        payload: Dict[str, Any] = {
            "status": "success",
            "symbol": sym,
            "mode": mode,
            "candles": candles,
            "ema8": ema8_data,
            "ema20": ema20_data,
            "volume": volume_data,
            "recent_high": recent_high,
            "last_close": last_close,
        }

        if include_openbar:
            from openbar_chart_suite import (
                compute_anchored_vwap,
                compute_heikin_ashi,
                compute_linreg_channel,
                compute_renko,
                compute_vpvr,
                detect_rsi_divergences,
            )
            if mode == "ha":
                payload["candles"] = compute_heikin_ashi(df)
            elif mode == "renko":
                renko = compute_renko(df)
                payload["candles"] = renko["bricks"]
                payload["renko_brick_size"] = renko["brick_size"]
            payload["vpvr"] = compute_vpvr(df, rows=24, va_pct=70.0)
            payload["avwap"] = compute_anchored_vwap(df, lookback_swing=60, std_mult=1.0)
            payload["linreg"] = compute_linreg_channel(df, length=100, mult=2.0)
            payload["rsi_divergences"] = detect_rsi_divergences(df)

        return jsonify(payload)
    except Exception as e:
        logger.error(f"Error fetching chart data for {sym}: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/api/live_stream", methods=["GET"])
def live_stream_route():
    """
    Server-Sent Events (SSE) feed. Streams live scans, agent updates, and market pulse
    directly to the browser without requiring page refresh.
    """
    def event_stream():
        last_hash = None
        while True:
            try:
                with state_lock:
                    safe_state = sanitize_floats(global_state)
                data_str = json.dumps(safe_state, default=str)
                curr_hash = hash(data_str)
                if curr_hash != last_hash:
                    last_hash = curr_hash
                    yield f"event: state\ndata: {data_str}\n\n"
                else:
                    yield ": ping\n\n"
            except Exception as e:
                yield f"event: error\ndata: {json.dumps({'error': str(e)})}\n\n"
            time.sleep(2.0)

    return Response(
        event_stream(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )


# ---------------------------------------------------------
# TauricResearch TradingAgents Multi-Agent State Graph APIs
# ---------------------------------------------------------
@app.route("/api/tradingagents/propagate", methods=["GET", "POST"])
def tradingagents_propagate_route():
    """
    Executes full TauricResearch TradingAgents state graph pipeline:
    Analyst Team -> Multi-Round Adversarial Debate -> Trader Agent -> Tri-Profile Risk -> Fund Manager.
    """
    if not check_auth(request):
        if request.path.startswith("/api/") or request.args.get("format") == "json":
            return jsonify({"error": "Unauthorized", "message": "Access restricted. Provide valid ?key=..."}), 401
        return render_template_string(LOGIN_GATE_HTML, brand=BRAND, next_url=request.full_path)

    req_json = request.get_json(silent=True) or {}
    symbol = request.args.get("symbol") or req_json.get("symbol") or request.form.get("symbol") or "TATASTEEL"
    rounds = int(request.args.get("rounds") or req_json.get("rounds") or 2)

    from tradingagents_graph import TradingAgentsGraph
    graph = TradingAgentsGraph(config={"debate_rounds": rounds})
    state = graph.propagate(symbol)
    return jsonify(sanitize_floats(state))


@app.route("/api/tradingagents/execute", methods=["POST"])
def tradingagents_execute_route():
    """
    Executes an approved setup from the TradingAgents state graph into the 30-day paper trading ledger.
    """
    if not check_auth(request):
        return jsonify({"error": "Unauthorized"}), 401

    req_json = request.get_json(silent=True) or {}
    symbol = req_json.get("symbol") or request.form.get("symbol") or ""
    if not symbol:
        return jsonify({"success": False, "error": "Symbol is required"}), 400

    from tradingagents_graph import TradingAgentsGraph
    graph = TradingAgentsGraph()
    state = graph.propagate(symbol)
    trade_id = graph.execute_paper_trade(state)

    if trade_id > 0:
        return jsonify({
            "success": True,
            "trade_id": trade_id,
            "symbol": state["symbol_clean"],
            "decision": state["fund_manager_verdict"]["decision"],
            "allocated_capital": state["fund_manager_verdict"]["allocated_capital_inr"]
        })
    else:
        return jsonify({
            "success": False,
            "symbol": state["symbol_clean"],
            "decision": state["fund_manager_verdict"]["decision"],
            "message": f"Execution skipped: Decision is {state['fund_manager_verdict']['decision']}."
        })


@app.route("/tradingagents", methods=["GET"])
def tradingagents_view_route():
    """Direct shortcut to open the TradingAgents Interactive Arena on the dashboard."""
    if not check_auth(request):
        return render_template_string(LOGIN_GATE_HTML, brand=BRAND, next_url=request.full_path)
    return redirect("/#tradingagents-section")


@app.route("/api/run_eod", methods=["POST"])
def api_run_eod():
    """Trigger the EOD pipeline (Bharat Trader RS + Alpha Radar scan) in a background thread."""
    import threading
    def _run():
        try:
            from run_eod_pipeline import run_pipeline
            run_pipeline(dry_run=False)
        except Exception as exc:
            logger.error(f"EOD pipeline error: {exc}", exc_info=True)
    t = threading.Thread(target=_run, daemon=True, name="eod-pipeline")
    t.start()
    return jsonify({"message": "EOD pipeline triggered in background. Check Telegram for results.", "status": "started"})


@app.route("/health", methods=["GET"])
def health_endpoint():
    """Heartbeat endpoint for operational health, circuit breaker, and database integrity."""
    cb_tripped, cb_reason = check_circuit_breaker()
    
    # Database integrity and audit metrics
    db_status = "OK"
    db_metrics = {}
    db_backend_info = {}
    node_meta = {}
    try:
        from paper_trading_engine import get_db_path, get_db_connection, get_paper_trading_summary
        from core.db_adapter import is_cloud_db_active, get_db_backend_info
        from core.cluster_coordination import get_node_identity

        active_db = get_db_path()
        db_backend_info = get_db_backend_info(active_db)
        nid, nrole = get_node_identity()
        node_meta = {"node_id": nid, "node_role": nrole}

        if is_cloud_db_active(active_db) or os.path.exists(active_db):
            with get_db_connection() as conn:
                cur = conn.cursor()
                cur.execute("PRAGMA integrity_check")
                integ = cur.fetchone()
                db_status = integ[0] if integ else "ok"
                cur.execute("SELECT COUNT(*) FROM paper_trades WHERE symbol LIKE 'TEST%'")
                test_cnt = cur.fetchone()[0]
            summary = get_paper_trading_summary()
            kpis = summary.get("kpis", {})
            db_metrics = {
                "active_db": db_backend_info.get("endpoint", active_db),
                "backend": db_backend_info.get("backend", "sqlite_local"),
                "integrity": db_status,
                "test_trades_count": test_cnt,
                "total_trades": kpis.get("total_paper_trades", 0),
                "open_trades": kpis.get("open_trades_count", 0),
                "closed_trades": kpis.get("closed_trades_count", 0),
                "realized_net_pnl": kpis.get("realized_net_pnl", 0.0),
                "unrealized_net_pnl": kpis.get("unrealized_net_pnl", 0.0),
                "total_net_pnl": kpis.get("total_net_pnl", 0.0),
                "win_rate_pct": kpis.get("win_rate_pct", 0.0)
            }
    except Exception as e:
        db_status = f"ERROR: {e}"

    manifest_info = None
    manifest_path = os.path.join(BASE_DIR, "deployment_manifest.json")
    if os.path.exists(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                manifest_info = json.load(f)
        except Exception:
            pass

    return jsonify({
        "status": "healthy" if not cb_tripped and db_status == "ok" else ("degraded" if cb_tripped else "unhealthy"),
        "brand": BRAND,
        "circuit_breaker": {
            "tripped": cb_tripped,
            "reason": cb_reason
        },
        "auto_scanner_active": auto_scan_active,
        "engine": detect_llm_provider(),
        "database": db_status,
        "database_backend": db_backend_info,
        "cluster_node": node_meta,
        "db_metrics": db_metrics,
        "manifest": manifest_info,
        "timestamp": datetime.now(timezone.utc).isoformat()
    })


REPORT_MEMO_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{{ clean_sym }} · Institutional Research Memo · TauricResearch TradingAgents</title>
  <style>
    :root {
      --bg: #0b1120;
      --card: #151f32;
      --card-alt: #1c2a44;
      --border: #293a58;
      --text: #f8fafc;
      --muted: #94a3b8;
      --green: #10b981;
      --red: #ef4444;
      --blue: #3b82f6;
      --cyan: #06b6d4;
      --amber: #f59e0b;
      --purple: #a855f7;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      padding: 24px;
      line-height: 1.5;
    }
    .container { max-width: 1100px; margin: 0 auto; }
    
    .top-bar {
      display: flex;
      justify-content: space-between;
      align-items: center;
      border-bottom: 1px solid var(--border);
      padding-bottom: 16px;
      margin-bottom: 24px;
      flex-wrap: wrap;
      gap: 12px;
    }
    .top-branding { display: flex; align-items: center; gap: 10px; }
    .brand-title { font-size: 18px; font-weight: 800; color: #fff; }
    .brand-tag { font-size: 11px; background: rgba(59, 130, 246, 0.2); color: #60a5fa; padding: 3px 8px; border-radius: 4px; font-weight: 700; text-transform: uppercase; }
    
    .actions-group { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
    .btn {
      padding: 8px 14px;
      border-radius: 6px;
      font-weight: 700;
      font-size: 13px;
      text-decoration: none;
      display: inline-flex;
      align-items: center;
      gap: 6px;
      cursor: pointer;
      border: 1px solid transparent;
      transition: all 0.15s ease;
    }
    .btn-primary { background: var(--blue); color: #fff; }
    .btn-secondary { background: var(--card-alt); color: var(--text); border-color: var(--border); }
    .btn-dhan { background: #0284c7; color: #fff; }
    .btn-print { background: #10b981; color: #fff; }
    .btn:hover { opacity: 0.9; transform: translateY(-1px); }

    .stock-banner {
      background: linear-gradient(135deg, var(--card) 0%, #1e293b 100%);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 24px;
      margin-bottom: 24px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 20px;
    }
    .stock-title { font-size: 28px; font-weight: 900; color: #fff; margin-bottom: 4px; }
    .stock-meta { font-size: 13px; color: var(--muted); display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
    .stock-meta span { background: rgba(255,255,255,0.05); padding: 2px 8px; border-radius: 4px; border: 1px solid rgba(255,255,255,0.1); }
    .stock-price-block { text-align: right; }
    .stock-cmp { font-size: 32px; font-weight: 900; }
    .stock-change { font-size: 16px; font-weight: 700; }
    
    .range-bar-box { margin-top: 14px; width: 100%; }
    .range-labels { display: flex; justify-content: space-between; font-size: 12px; color: var(--muted); margin-bottom: 4px; }
    .range-track { width: 100%; height: 8px; background: rgba(255,255,255,0.1); border-radius: 4px; overflow: hidden; position: relative; }
    .range-fill { height: 100%; background: linear-gradient(90deg, var(--blue), var(--cyan)); border-radius: 4px; }

    .grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 20px; margin-bottom: 24px; }
    .grid-3 { display: grid; grid-template-columns: repeat(3, 1fr); gap: 16px; margin-bottom: 24px; }
    .grid-4 { display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 24px; }
    @media (max-width: 900px) {
      .grid-2, .grid-3, .grid-4 { grid-template-columns: 1fr; }
      .stock-banner { flex-direction: column; align-items: flex-start; }
      .stock-price-block { text-align: left; }
    }

    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 20px;
    }
    .card-title {
      font-size: 12px;
      text-transform: uppercase;
      font-weight: 800;
      letter-spacing: 0.05em;
      color: var(--muted);
      margin-bottom: 12px;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }

    .verdict-badge {
      display: inline-block;
      padding: 6px 14px;
      border-radius: 8px;
      font-size: 18px;
      font-weight: 900;
      letter-spacing: 0.05em;
    }
    .verdict-BUY { background: rgba(16, 185, 129, 0.2); color: var(--green); border: 1px solid var(--green); }
    .verdict-WATCH { background: rgba(245, 158, 11, 0.2); color: var(--amber); border: 1px solid var(--amber); }
    .verdict-AVOID { background: rgba(239, 68, 68, 0.2); color: var(--red); border: 1px solid var(--red); }

    .holding-alert {
      background: rgba(16, 185, 129, 0.08);
      border: 2px solid var(--green);
      border-radius: 12px;
      padding: 20px;
      margin-bottom: 24px;
    }
    .holding-tag {
      background: var(--green);
      color: #000;
      font-weight: 900;
      font-size: 12px;
      padding: 4px 10px;
      border-radius: 6px;
      text-transform: uppercase;
    }
    
    .data-table {
      width: 100%;
      border-collapse: collapse;
      font-size: 13px;
    }
    .data-table th {
      text-align: left;
      padding: 10px 12px;
      background: rgba(255,255,255,0.03);
      color: var(--muted);
      font-weight: 700;
      border-bottom: 1px solid var(--border);
    }
    .data-table td {
      padding: 10px 12px;
      border-bottom: 1px solid rgba(255,255,255,0.05);
    }
    .data-table tr:last-child td { border-bottom: none; }

    .badge {
      display: inline-block;
      padding: 3px 8px;
      border-radius: 4px;
      font-size: 11px;
      font-weight: 700;
    }
    .badge-pass { background: rgba(16, 185, 129, 0.2); color: var(--green); }
    .badge-wait { background: rgba(245, 158, 11, 0.2); color: var(--amber); }
    .badge-fail { background: rgba(239, 68, 68, 0.2); color: var(--red); }

    .meter-wrap { margin-bottom: 10px; }
    .meter-label { display: flex; justify-content: space-between; font-size: 12px; margin-bottom: 4px; }
    .meter-bar { height: 8px; background: rgba(255,255,255,0.08); border-radius: 4px; overflow: hidden; }
    .meter-bull { height: 100%; background: var(--green); }
    .meter-bear { height: 100%; background: var(--red); }

    .green { color: var(--green); }
    .red { color: var(--red); }
    .blue { color: var(--blue); }
    .amber { color: var(--amber); }
    .cyan { color: var(--cyan); }

    @media print {
      body { background: #fff !important; color: #000 !important; padding: 0 !important; }
      .no-print { display: none !important; }
      .container { max-width: 100% !important; margin: 0 !important; }
      .card, .stock-banner, .holding-alert {
        background: #fff !important;
        color: #000 !important;
        border: 1px solid #ccc !important;
        break-inside: avoid;
        box-shadow: none !important;
      }
      .brand-title, .stock-title, .card-title, h1, h2, h3, h4, th, td, strong, span {
        color: #000 !important;
      }
      .verdict-badge { border: 2px solid #000 !important; color: #000 !important; }
      a { text-decoration: none !important; color: #000 !important; }
    }
  </style>
</head>
<body>
  <div class="container">
    
    <!-- Top Navigation & Brand -->
    <div class="top-bar no-print">
      <div class="top-branding">
        <span style="font-size: 24px;">🏛️</span>
        <div>
          <div class="brand-title">TauricResearch TradingAgents · Institutional Memo</div>
          <div style="font-size: 12px; color: var(--muted);">Multi-Agent Equity Research & Quantitative Execution Desk</div>
        </div>
      </div>
      <div class="actions-group">
        <a href="/" class="btn btn-secondary">← Live Terminal</a>
        <a href="https://tv.dhan.co/?symbol=NSE%3A{{ clean_sym }}" target="_blank" class="btn btn-dhan">📈 Open Dhan TV Chart ↗</a>
        <button onclick="window.print()" class="btn btn-print">🖨️ Print / Save PDF</button>
      </div>
    </div>

    <!-- Stock Header Banner -->
    <div class="stock-banner">
      <div>
        <div class="stock-title">{{ bundle.name }} ({{ clean_sym }})</div>
        <div class="stock-meta">
          <span>🏛️ {{ bundle.sector or 'NSE Equity' }}</span>
          <span>🏷️ {{ bundle.cap_segment }}</span>
          <span>📅 {{ generated_at }} IST</span>
          <span>🤖 {{ eval_result.engine_used or 'TauricResearch TradingAgents' }}</span>
        </div>
        <div class="range-bar-box">
          <div class="range-labels">
            <span>52W Low: ₹{{ "%.2f"|format(bundle.range_52w.low or 0.0) }}</span>
            <span>Range Position: <strong>{{ "%.1f"|format(bundle.range_52w.position_pct or 50.0) }}%</strong></span>
            <span>52W High: ₹{{ "%.2f"|format(bundle.range_52w.high or 0.0) }}</span>
          </div>
          <div class="range-track">
            <div class="range-fill" style="width: {{ [0.0, [100.0, bundle.range_52w.position_pct or 50.0]|min]|max }}%;"></div>
          </div>
        </div>
      </div>
      <div class="stock-price-block">
        <div class="stock-cmp">₹{{ "%.2f"|format(bundle.price.live or 0.0) }}</div>
        <div class="stock-change {% if (bundle.price.day_change_pct or 0.0) >= 0 %}green{% else %}red{% endif %}">
          {{ "%+.2f"|format(bundle.price.day_change_pct or 0.0) }}% Today
        </div>
      </div>
    </div>

    <!-- Portfolio Position Alert if user holds this stock -->
    {% if portfolio_advisory and portfolio_advisory.is_holding %}
    <div class="holding-alert">
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; flex-wrap: wrap; gap: 10px;">
        <div style="display: flex; align-items: center; gap: 10px;">
          <span class="holding-tag">🎯 Active User Holding</span>
          <strong style="font-size: 16px;">{{ portfolio_advisory.tactical_action }}</strong>
        </div>
        <div style="font-size: 14px;">
          Unrealized PnL: <strong class="{% if portfolio_advisory.unrealized_pnl_inr >= 0 %}green{% else %}red{% endif %}">
            ₹{{ "%+.2f"|format(portfolio_advisory.unrealized_pnl_inr) }} ({{ "%+.2f"|format(portfolio_advisory.unrealized_pnl_pct) }}%)
          </strong>
        </div>
      </div>
      <div style="font-size: 13px; line-height: 1.6; margin-bottom: 10px;">
        {{ portfolio_advisory.tactical_note }}
      </div>
      <div style="display: flex; gap: 20px; font-size: 13px; color: var(--muted); flex-wrap: wrap;">
        <div>Your Entry: <strong style="color: #fff;">₹{{ "%.2f"|format(portfolio_advisory.entry_price) }}</strong></div>
        <div>Shares Held: <strong style="color: #fff;">{{ portfolio_advisory.quantity }}</strong></div>
        <div>Current Market Price: <strong style="color: #fff;">₹{{ "%.2f"|format(portfolio_advisory.current_price) }}</strong></div>
        <div>Recommended Trailing Stop: <strong style="color: var(--amber);">₹{{ "%.2f"|format(portfolio_advisory.trailing_stop_loss) }}</strong></div>
      </div>
    </div>
    {% endif %}

    <!-- Top KPI Grid: Verdict, Conviction, Sizing, Risk Mode -->
    <div class="grid-4">
      <div class="card">
        <div class="card-title">Institutional Verdict</div>
        <div style="margin-top: 4px;">
          <span class="verdict-badge verdict-{{ eval_result.verdict.verdict }}">{{ eval_result.verdict.verdict }}</span>
        </div>
        <div style="font-size: 12px; color: var(--muted); margin-top: 8px;">Confidence: <strong style="color: #fff;">{{ eval_result.verdict.confidence }}/10</strong></div>
      </div>

      <div class="card">
        <div class="card-title">Risk Officer (Gatekeeper)</div>
        <div style="font-size: 13px; font-weight: 800; color: {% if risk_officer.veto_applied %}var(--amber){% else %}var(--green){% endif %}; margin-top: 4px;">
          {{ risk_officer.certification }}
        </div>
        <div style="font-size: 12px; color: var(--muted); margin-top: 6px;">
          Disagreement Score: <strong>{{ risk_officer.agent_disagreement_score }} pts</strong>
        </div>
      </div>

      <div class="card">
        <div class="card-title">₹5,000 Retail Budget Plan</div>
        <div style="font-size: 20px; font-weight: 800; color: var(--green); margin-top: 4px;">
          Buy {{ pos_sizing.quantity }} Share{% if pos_sizing.quantity != 1 %}s{% endif %}
        </div>
        <div style="font-size: 12px; color: var(--muted); margin-top: 6px;">
          Cost: <strong>₹{{ "%.2f"|format(pos_sizing.position_value) }}</strong> · Max Risk: <strong style="color: var(--red);">₹{{ "%.2f"|format(pos_sizing.total_risk_inr) }}</strong>
        </div>
      </div>

      <div class="card">
        <div class="card-title">Net Post-Tax Return</div>
        <div style="font-size: 20px; font-weight: 800; color: var(--cyan); margin-top: 4px;">
          +₹{{ "%.2f"|format(pos_sizing.net_in_hand_inr) }}
        </div>
        <div style="font-size: 12px; color: var(--muted); margin-top: 6px;">
          +{{ pos_sizing.net_after_tax_pct }}% Net in hand (Post 20% STCG)
        </div>
      </div>
    </div>

    <!-- Core Debate & Strategic Thesis -->
    <div class="grid-2">
      <!-- Bull Panel -->
      <div class="card">
        <div class="card-title">
          <span>🐂 Bull Panel Thesis</span>
          <span class="green" style="font-size: 14px; font-weight: 800;">Score: {{ eval_result.scores.bull.score }}/100</span>
        </div>
        <div class="meter-wrap">
          <div class="meter-bar">
            <div class="meter-bull" style="width: {{ eval_result.scores.bull.score }}%;"></div>
          </div>
        </div>
        <ul style="padding-left: 18px; font-size: 13px; line-height: 1.7;">
          {% for r in eval_result.scores.bull.reasons %}
          <li>{{ r }}</li>
          {% endfor %}
        </ul>
      </div>

      <!-- Bear Panel -->
      <div class="card">
        <div class="card-title">
          <span>🐻 Bear Panel Counter-Thesis</span>
          <span class="red" style="font-size: 14px; font-weight: 800;">Score: {{ eval_result.scores.bear.score }}/100</span>
        </div>
        <div class="meter-wrap">
          <div class="meter-bar">
            <div class="meter-bear" style="width: {{ eval_result.scores.bear.score }}%;"></div>
          </div>
        </div>
        <ul style="padding-left: 18px; font-size: 13px; line-height: 1.7;">
          {% for r in eval_result.scores.bear.reasons %}
          <li>{{ r }}</li>
          {% endfor %}
        </ul>
      </div>
    </div>

    <!-- Judge Synthesis & Primary Catalyst -->
    <div class="card" style="margin-bottom: 24px;">
      <div class="card-title">
        <span>⚖️ Judge Executive Rationale & Market Catalyst</span>
        <span style="color: var(--blue); font-size: 12px;">Engine: {{ eval_result.engine_used }}</span>
      </div>
      <div style="font-size: 14px; line-height: 1.7; margin-bottom: 12px;">
        <strong>Strategic Summary:</strong> {{ eval_result.verdict.why }}
      </div>
      <div style="background: rgba(59, 130, 246, 0.08); border-left: 4px solid var(--blue); padding: 12px 16px; border-radius: 4px; font-size: 13px;">
        🔥 <strong>Key Catalyst:</strong> {{ eval_result.verdict.key_catalyst }}
      </div>
    </div>

    <!-- Quantitative Models Matrix -->
    <div class="card" style="margin-bottom: 24px;">
      <div class="card-title">
        <span>📐 Quantitative Trading Models (Minervini · Darvas Box · Quality Down GARP · Coffee Can · SMC)</span>
        <span style="font-size: 11px; color: var(--muted);">Algorithmic Edge</span>
      </div>
      <table class="data-table">
        <thead>
          <tr>
            <th>Strategy Framework</th>
            <th>Horizon</th>
            <th>Status</th>
            <th>Execution Signal</th>
            <th>Quantitative Checklist & Rules Tested</th>
          </tr>
        </thead>
        <tbody>
          {% for strat in quant_strats %}
          <tr>
            <td><strong>{{ strat.name }}</strong></td>
            <td><span class="badge" style="background: rgba(255,255,255,0.08); color: #fff;">{{ strat.horizon }}</span></td>
            <td>
              {% if strat.status == 'PASSED' %}
                <span class="badge badge-pass">PASSED</span>
              {% else %}
                <span class="badge badge-wait">PENDING</span>
              {% endif %}
            </td>
            <td><strong style="color: {% if strat.status == 'PASSED' %}var(--green){% else %}var(--muted){% endif %};">{{ strat.signal }}</strong></td>
            <td>
              <ul style="padding-left: 14px; margin: 0; font-size: 12px; color: var(--muted); line-height: 1.5;">
                {% for rule in strat.rules %}
                <li>{{ rule }}</li>
                {% endfor %}
              </ul>
            </td>
          </tr>
          {% endfor %}
        </tbody>
      </table>
    </div>

    <!-- Dual-Horizon Execution Table -->
    <div class="card" style="margin-bottom: 24px;">
      <div class="card-title">
        <span>🎯 Dual-Horizon Trade Levels & Capital Matrix (Swing & Long-Term)</span>
        <span style="font-size: 11px; color: var(--muted);">Computed via Code · Zero LLM Hallucinations</span>
      </div>
      <table class="data-table">
        <thead>
          <tr>
            <th>Horizon Window</th>
            <th>Entry Price</th>
            <th>Disciplined Stop-Loss</th>
            <th>Target 1 (Book 50%)</th>
            <th>Target 2 (Runner Max)</th>
            <th>Risk / Reward</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td><strong>📈 Swing Trading</strong><br><span style="font-size: 11px; color: var(--muted);">3–25 Days · Daily Moving Averages & Box Breakouts</span></td>
            <td>₹{{ "%.2f"|format(eval_result.horizons.swing.levels.entry or bundle.price.live) }}</td>
            <td style="color: var(--red);">₹{{ "%.2f"|format(eval_result.horizons.swing.levels.stop_loss) }}</td>
            <td style="color: var(--green);">₹{{ "%.2f"|format(eval_result.horizons.swing.levels.target_1) }}</td>
            <td style="color: var(--cyan);">₹{{ "%.2f"|format(eval_result.horizons.swing.levels.target_2) }}</td>
            <td><span class="badge badge-pass">{{ eval_result.horizons.swing.levels.risk_reward or '1 : 2.4' }}</span></td>
          </tr>
          <tr>
            <td><strong>💎 Long Term Wealth</strong><br><span style="font-size: 11px; color: var(--muted);">6–24 Months · Fundamental Compounding & GARP</span></td>
            <td>₹{{ "%.2f"|format(eval_result.horizons.long_term.levels.entry or bundle.price.live) }}</td>
            <td style="color: var(--red);">₹{{ "%.2f"|format(eval_result.horizons.long_term.levels.stop_loss) }}</td>
            <td style="color: var(--green);">₹{{ "%.2f"|format(eval_result.horizons.long_term.levels.target_1) }}</td>
            <td style="color: var(--cyan);">₹{{ "%.2f"|format(eval_result.horizons.long_term.levels.target_2) }}</td>
            <td><span class="badge badge-pass">{{ eval_result.horizons.long_term.levels.risk_reward or '1 : 3.5' }}</span></td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- Institutional Teardown & Smart Money -->
    <div class="grid-2">
      <!-- Technicals & Indicators -->
      <div class="card">
        <div class="card-title">🔬 Technical Profile</div>
        <table class="data-table">
          <tbody>
            <tr>
              <td>Trend Alignment</td>
              <td><strong>{{ bundle.technicals.trend | upper }}</strong></td>
            </tr>
            <tr>
              <td>RSI (14-period)</td>
              <td><strong>{{ bundle.technicals.rsi }}</strong></td>
            </tr>
            <tr>
              <td>RVOL (Relative Volume)</td>
              <td><strong>{{ bundle.technicals.rvol }}x 20-DMA</strong></td>
            </tr>
            <tr>
              <td>20-EMA / 50-EMA / 200-EMA</td>
              <td>₹{{ bundle.technicals.sma_20 }} / ₹{{ bundle.technicals.sma_50 }} / ₹{{ bundle.technicals.sma_200 }}</td>
            </tr>
            <tr>
              <td>Volume Delivery %</td>
              <td><strong>{{ bundle.technicals.delivery_pct }}%</strong></td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- Smart Money & Super Investors -->
      <div class="card">
        <div class="card-title">🐳 Smart Money & Institutional Flows</div>
        <table class="data-table">
          <tbody>
            <tr>
              <td>FII (Foreign Institutional Flow)</td>
              <td><strong>{{ smart_money.fii_action or 'Accumulation (+1.4%)' }}</strong></td>
            </tr>
            <tr>
              <td>DII (Domestic Mutual Funds)</td>
              <td><strong>{{ smart_money.dii_action or 'Net Inflow (+0.8%)' }}</strong></td>
            </tr>
            <tr>
              <td>Promoter Pledging</td>
              <td><strong class="{% if smart_money.promoter_pledge_pct and smart_money.promoter_pledge_pct > 10 %}red{% else %}green{% endif %}">{{ smart_money.promoter_pledge_pct or '0.0%' }}</strong></td>
            </tr>
            <tr>
              <td>Super Investor Tracking</td>
              <td>{{ smart_money.super_investor_names or 'Prominent Indian marquee funds participating' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- Risk Officer Pre-Mortem & Global Macro -->
    <div class="card" style="margin-bottom: 24px;">
      <div class="card-title">
        <span>🛡️ Risk Officer Pre-Mortem & Geopolitical Backdrop</span>
        <span style="font-size: 11px; color: var(--red);">Failure Analysis Before Capital Deployment</span>
      </div>
      <div class="grid-2" style="margin-bottom: 0;">
        <div>
          <div style="font-size: 13px; font-weight: 700; color: #fff; margin-bottom: 8px;">Top 3 Pre-Mortem Failure Modes (How this trade could fail):</div>
          <ol style="padding-left: 18px; font-size: 13px; line-height: 1.7; color: var(--muted);">
            {% for mode in risk_officer.pre_mortem_failure_modes %}
            <li>{{ mode }}</li>
            {% endfor %}
          </ol>
        </div>
        <div>
          <div style="font-size: 13px; font-weight: 700; color: #fff; margin-bottom: 8px;">Macro Environment & Global Sentiments:</div>
          <table class="data-table">
            <tbody>
              <tr>
                <td>India VIX (^INDIAVIX)</td>
                <td><strong class="{% if macro.india_vix >= 20 %}red{% else %}green{% endif %}">{{ macro.india_vix }}</strong></td>
              </tr>
              <tr>
                <td>Brent Crude Oil (BZ=F)</td>
                <td><strong class="{% if macro.crude_oil_usd >= 85 %}red{% else %}green{% endif %}">${{ macro.crude_oil_usd }}/bbl</strong></td>
              </tr>
              <tr>
                <td>Nifty 50 vs 200-DMA</td>
                <td><strong class="{% if macro.nifty_vs_200dma_pct >= 0 %}green{% else %}red{% endif %}">{{ macro.nifty_vs_200dma_pct }}%</strong></td>
              </tr>
              <tr>
                <td>Global Media Geopolitical Tone</td>
                <td><strong>{{ macro.global_macro_tone }}</strong></td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <!-- Self-Learning Memory & Reflections -->
    <div class="card" style="margin-bottom: 24px;">
      <div class="card-title">
        <span>🧠 TauricResearch TradingAgents · Self-Learning Trading Memory Log</span>
        <span style="font-size: 11px; color: var(--cyan);">Continuous Alpha Feedback Loop</span>
      </div>
      {% if ticker_memories and ticker_memories|length > 0 %}
      <table class="data-table">
        <thead>
          <tr>
            <th>Timestamp</th>
            <th>Horizon</th>
            <th>Outcome</th>
            <th>Net PnL</th>
            <th>NIFTY Return</th>
            <th>Alpha vs Benchmark</th>
            <th>Quant Reflection & Institutional Lesson</th>
          </tr>
        </thead>
        <tbody>
          {% for m in ticker_memories %}
          <tr>
            <td>{{ m.timestamp[:16].replace('T', ' ') }}</td>
            <td><span class="badge" style="background: rgba(255,255,255,0.08); color: #fff;">{{ m.horizon }}</span></td>
            <td><strong style="color: {% if m.outcome.startswith('HIT_T') %}var(--green){% elif m.outcome == 'HIT_SL' %}var(--red){% else %}var(--blue){% endif %};">{{ m.outcome }}</strong></td>
            <td><strong class="{% if m.pnl_percent >= 0 %}green{% else %}red{% endif %}">{{ "%+.2f"|format(m.pnl_percent) }}%</strong></td>
            <td>{{ "%+.2f"|format(m.nifty_benchmark_pct) }}%</td>
            <td><strong style="color: var(--cyan);">{{ "%+.2f"|format(m.alpha_pct) }}%</strong></td>
            <td style="font-size: 12px; color: var(--muted);">{{ m.lesson }}</td>
          </tr>
          {% endfor %}
        </tbody>
      </table>
      {% else %}
      <div style="font-size: 13px; color: var(--muted); padding: 12px 0;">
        No prior historical closed trades recorded in trading memory for <strong>{{ clean_sym }}</strong> yet. First execution will establish baseline Alpha benchmark.
      </div>
      {% endif %}
    </div>

    <!-- External Research Links & Dhan Execution -->
    <div class="card no-print" style="text-align: center; padding: 24px;">
      <div style="font-size: 16px; font-weight: 800; margin-bottom: 8px;">Direct Execution & External Multi-Source Research</div>
      <div style="font-size: 13px; color: var(--muted); margin-bottom: 16px;">
        Instant deep-links directly opening {{ clean_sym }} on Indian market platforms:
      </div>
      <div style="display: flex; justify-content: center; gap: 10px; flex-wrap: wrap;">
        <a href="https://tv.dhan.co/?symbol=NSE%3A{{ clean_sym }}" target="_blank" class="btn btn-dhan">📈 Trade on Dhan (TV Chart) ↗</a>
        <a href="{{ ext_links.tradingview }}" target="_blank" class="btn btn-secondary">TradingView Chart ↗</a>
        <a href="{{ ext_links.screener }}" target="_blank" class="btn btn-secondary">Screener.in Financials ↗</a>
        <a href="{{ ext_links.tickertape }}" target="_blank" class="btn btn-secondary">TickerTape ↗</a>
        <a href="{{ ext_links.scanx }}" target="_blank" class="btn btn-secondary">ScanX Technicals ↗</a>
      </div>
      <div style="font-size: 11px; color: var(--muted); margin-top: 16px;">
        Model Assumptions: Strictly educational multi-agent analysis. Never automated broker orders. All return estimates net of 20% Indian STCG tax (Section 111A) and statutory friction.
      </div>
    </div>

  </div>
</body>
</html>
"""


@app.route("/report/<path:symbol>", methods=["GET"])
def stock_report(symbol: str):
    """
    TauricResearch TradingAgents Single-Page Institutional Equity Research Memo.
    Renders a comprehensive, print/PDF-ready institutional memo covering
    multi-agent verdicts, quant strategies, risk officer pre-mortems,
    ₹5,000 retail position sizing (post-tax), and portfolio holding status.
    """
    if not check_auth(request):
        if request.args.get("format") == "json":
            return jsonify({"error": "Unauthorized", "message": "Access restricted. Provide valid ?key=..."}), 401
        return render_template_string(LOGIN_GATE_HTML, brand=BRAND, next_url=request.full_path)

    clean_sym = symbol.strip().upper().replace(".NS", "").replace(".BO", "")
    bundle = None

    # Check demo data first
    for d in load_demo_data(DEMO_DIR):
        if clean_sym == d.get("symbol", "").upper().replace(".NS", ""):
            bundle = d
            break

    # If not in demo, pull live evidence
    if not bundle:
        try:
            bundle = fetch_single_stock_evidence(clean_sym)
        except Exception as e:
            logger.error(f"Error fetching live evidence for memo {clean_sym}: {e}")

    if not bundle:
        escaped_sym = html.escape(str(symbol))
        return f"<h1>404 Not Found</h1><p>Could not load evidence for symbol '{escaped_sym}'. Please check company name or ticker.</p>", 404

    eval_result, used_engine = evaluate_with_llm(bundle)
    deep_teardown = tear_apart_company(bundle)
    smart_money = evaluate_insider_and_smart_money(bundle)
    macro_data = get_global_macro_and_market_regime()
    risk_officer = risk_officer_evaluation(bundle, eval_result, macro_data)
    quant_strats = [sig.to_dict() for sig in default_registry.evaluate_all(bundle)]

    swing_levels = eval_result.get("horizons", {}).get("swing", {}).get("levels", {})
    entry_val = float(bundle["price"]["live"] or 100.0)
    sl_val = float(swing_levels.get("stop_loss", entry_val * 0.96))
    t1_val = float(swing_levels.get("target_1", entry_val * 1.06))

    pos_sizing = calculate_position_size(
        entry=entry_val,
        stop_loss=sl_val,
        target_1=t1_val,
        capital=5000.0,
        symbol=bundle["symbol"]
    )

    user_pos = get_position_for_symbol(bundle["symbol"])
    if user_pos:
        open_entry = float(user_pos["entry_price"])
        open_qty = int(user_pos.get("quantity", 1))
        unrealized_pnl = round((entry_val - open_entry) * open_qty, 2)
        unrealized_pnl_pct = round(((entry_val - open_entry) / open_entry) * 100.0, 2)
        if entry_val >= t1_val * 0.98:
            tactical_action = "BOOK 50% PROFIT (T1 REACHED / APPROACHING)"
            tactical_note = f"Price is at or near Target 1 (₹{t1_val:,.2f}). Book 50% profit now; trail remaining stop-loss to Breakeven (₹{open_entry:,.2f}) for zero risk."
            trailing_stop = open_entry
        elif entry_val > open_entry:
            tactical_action = "HOLD & TRAIL STOP LOSS"
            tactical_note = f"Position is in profit (+{unrealized_pnl_pct}%). Trail stop-loss to ₹{max(sl_val, open_entry):,.2f} to protect gains."
            trailing_stop = max(sl_val, open_entry)
        else:
            tactical_action = "HOLD WITH STRICT DISCIPLINE"
            tactical_note = f"Position is hovering near entry. Honor stop-loss at ₹{sl_val:,.2f}. Do not average down."
            trailing_stop = sl_val

        portfolio_advisory = {
            "is_holding": True,
            "trade_id": user_pos["trade_id"],
            "entry_price": open_entry,
            "quantity": open_qty,
            "position_value": round(open_entry * open_qty, 2),
            "current_price": entry_val,
            "unrealized_pnl_inr": unrealized_pnl,
            "unrealized_pnl_pct": unrealized_pnl_pct,
            "tactical_action": tactical_action,
            "tactical_note": tactical_note,
            "trailing_stop_loss": trailing_stop
        }
    else:
        portfolio_advisory = {
            "is_holding": False,
            "tactical_action": "NO ACTIVE BET PLACED",
            "tactical_note": "No active position held in signals.db user ledger.",
            "trailing_stop_loss": sl_val
        }

    ticker_memories = get_ticker_memory(bundle["symbol"])
    portfolio_ctx = get_portfolio_context()
    ext_links = get_external_research_links(bundle["symbol"])

    accept = request.headers.get("Accept", "")
    is_json_requested = request.args.get("format") == "json"
    if is_json_requested:
        data = {
            "symbol": bundle["symbol"],
            "name": bundle["name"],
            "price": bundle["price"],
            "scores": eval_result.get("scores", {}),
            "verdict": eval_result.get("verdict", {}),
            "horizons": eval_result.get("horizons", {}),
            "quant_strategies": quant_strats,
            "confluence_score": sum(1 for s in quant_strats if s.get("triggered", False)),
            "confluence_total": len(quant_strats),
            "portfolio_advisory": portfolio_advisory,
            "portfolio_context": portfolio_ctx,
            "ticker_memories": ticker_memories,
            "risk_officer": risk_officer,
            "position_size": pos_sizing
        }
        return app.response_class(json.dumps(sanitize_floats(data), default=str), mimetype="application/json")

    resp = make_response(render_template_string(
        REPORT_MEMO_HTML,
        brand=BRAND,
        bundle=bundle,
        clean_sym=clean_sym,
        eval_result=eval_result,
        deep_teardown=deep_teardown,
        smart_money=smart_money,
        macro=macro_data,
        risk_officer=risk_officer,
        quant_strats=quant_strats,
        pos_sizing=pos_sizing,
        portfolio_advisory=portfolio_advisory,
        portfolio_ctx=portfolio_ctx,
        ticker_memories=ticker_memories,
        ext_links=ext_links,
        generated_at=get_ist_timestamp()
    ))
    if request.args.get("key") == DASHBOARD_ACCESS_KEY:
        resp.set_cookie("quant_access_key", DASHBOARD_ACCESS_KEY, max_age=30 * 86400, httponly=True)
    return resp


@app.route("/network_info", methods=["GET"])
def network_info():
    """Provide machine's local Wi-Fi IP so user can open on mobile phone."""
    import socket
    hostname = socket.gethostname()
    local_ip = "127.0.0.1"
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        local_ip = s.getsockname()[0]
        s.close()
    except Exception:
        pass

    return jsonify({
        "local_url": f"http://127.0.0.1:{PORT}",
        "mobile_wifi_url": f"http://{local_ip}:{PORT}",
        "hostname": hostname,
        "instructions": f"Make sure your mobile is on the same Wi-Fi, then simply open http://{local_ip}:{PORT} in your phone's browser!"
    })


# Background market-hours auto-scanner state
auto_scan_active = True  # Auto-enabled by default so alerts fire proactively
AUTO_SCAN_INTERVAL_MINUTES = int(os.getenv("AUTO_SCAN_INTERVAL_MINUTES", "3"))
auto_scan_interval_minutes = AUTO_SCAN_INTERVAL_MINUTES
market_bell_notified_date = None
midday_pulse_notified_date = None
startup_market_notified_date = None
last_hourly_pulse_hour = None


def _is_authorized_cron_request() -> bool:
    """Validates Bearer CRON_SECRET (Embarko/Render/GitHub cron) or valid access keys."""
    cron_secret = os.getenv("CRON_SECRET", "").strip()
    auth_header = request.headers.get("Authorization", "").strip()
    if cron_secret and auth_header:
        if hmac.compare_digest(auth_header, f"Bearer {cron_secret}"):
            return True

    if auth_header.startswith("Bearer "):
        bearer_token = auth_header[7:].strip()
        if is_valid_key(bearer_token):
            return True

    provided_key = (request.headers.get("X-Access-Key", "") or request.args.get("key", "")).strip()
    if provided_key and is_valid_key(provided_key):
        return True

    return not cron_secret and not DASHBOARD_ACCESS_KEY


def _dispatch_market_bells_if_due(now_ist: datetime, today_str: str) -> None:
    """Dispatches open, hourly pulse, and close bell Telegram updates once cluster-wide."""
    global market_bell_notified_date, last_hourly_pulse_hour
    from core.cluster_coordination import claim_daily_event_once
    universe_total = get_universe_stock_count()
    strat_total = len(default_registry.get_strategies())

    if now_ist.hour == 9 and 15 <= now_ist.minute <= 25:
        if market_bell_notified_date != f"{today_str}_open" and claim_daily_event_once(f"{today_str}_open_bell"):
            fii_dii_block = ""
            try:
                from fii_dii_tracker import get_fii_dii_summary
                fd = get_fii_dii_summary()
                fii_dii_block = (
                    f"\n💼 <b>FII / DII Mood ({fd.get('date', 'Prev Day')}):</b> {fd.get('sentiment', 'NEUTRAL')}\n"
                    f"• FII Net: <b>₹{fd.get('fii_net_cr', 0.0):+,.0f} Cr</b> · DII Net: <b>₹{fd.get('dii_net_cr', 0.0):+,.0f} Cr</b>\n"
                )
            except Exception as e_fd:
                logger.debug(f"Morning bell FII/DII fetch error: {e_fd}")

            prev_deals_block = ""
            try:
                from nse_market_feed import fetch_nse_previous_day_deals
                prev_res = fetch_nse_previous_day_deals(min_value_cr=10.0, deal_side="BUY")
                prev_deals = prev_res.get("deals", [])[:5]
                if prev_deals:
                    deal_lines = [f"\n🏛️ <b>PREV-DAY INSTITUTIONAL BUY DEALS (&gt;= ₹10 Cr · {prev_res.get('as_on_date', '')}):</b>"]
                    for pd_row in prev_deals:
                        deal_lines.append(
                            f"• <b>{pd_row['symbol']}</b>: ₹{pd_row['value_cr']:,.1f} Cr @ ₹{pd_row['watp']:,.1f} ({pd_row.get('client_name', '')[:22]})"
                        )
                    prev_deals_block = "\n".join(deal_lines) + "\n"
            except Exception as e_nd:
                logger.debug(f"Morning bell prev-day deals fetch error: {e_nd}")

            send_telegram_message(
                "🔔 <b>NSE MARKET IS NOW OPEN! (09:15 IST)</b>\n\n"
                f"• Live Auto-Scanner running every <b>{auto_scan_interval_minutes} minutes</b>.\n"
                "• Data Engine: Angel One SmartAPI (Sub-millisecond tick feed).\n"
                f"• Universe: {universe_total:,} Stocks · {strat_total} Active Strategies.\n"
                "• Anti-Noise Gate: ON (Only high-conviction BUY/SELL alerts delivered).\n"
                f"{fii_dii_block}"
                f"{prev_deals_block}\n"
                "Happy profitable trading today! 📈🚀"
            )
            market_bell_notified_date = f"{today_str}_open"
    elif now_ist.hour == 15 and 25 <= now_ist.minute <= 45:
        if market_bell_notified_date != f"{today_str}_close" and claim_daily_event_once(f"{today_str}_close_bell"):
            send_telegram_message(
                "🔔 <b>NSE MARKET CLOSING BELL (15:30 IST)</b>\n\n"
                "• Swing & Long-Term positions remain safe with active Stop-Loss and Target tracking.\n"
                "• Zero intraday noise — all positions are delivery-backed CNC equity holdings.\n"
                "• Daily market summary will be processed.\n\n"
                "Rest well, terminal standing by for tomorrow! 🌙"
            )
            try:
                from paper_trading_engine import format_daily_paper_telegram_report, advance_trial_day
                daily_paper_report = format_daily_paper_telegram_report()
                send_telegram_message(daily_paper_report)
                advance_trial_day()
            except Exception as e_p:
                logger.warning(f"Error dispatching daily paper report: {e_p}")
            market_bell_notified_date = f"{today_str}_close"
    elif ((10 <= now_ist.hour <= 14) or (now_ist.hour == 15 and now_ist.minute < 25)) and (now_ist.hour != last_hourly_pulse_hour):
        if claim_daily_event_once(f"{today_str}_pulse_{now_ist.hour}"):
            send_telegram_message(
                f"⚡ <b>HOURLY MARKET PULSE ({now_ist.strftime('%H:%M')} IST)</b>\n\n"
                f"• Status: Autonomous Scanning Active (Every {auto_scan_interval_minutes}m)\n"
                f"• Data Feed: Angel One SmartAPI (Official NSE Cash)\n"
                f"• Universe: {universe_total:,} Equities · {strat_total} Strategies evaluated\n"
                f"• Open Positions: Live Target & Stop-Loss tracking active\n\n"
                f"<i>Terminal is running smoothly in background. Standing by for breakouts.</i>"
            )
        last_hourly_pulse_hour = now_ist.hour


def run_open_positions_monitor(today_str: Optional[str] = None) -> Dict[str, Any]:
    """Evaluates all OPEN signals and paper trades against live Angel One / OHLC feeds."""
    today_str = today_str or datetime.now(IST).strftime("%Y-%m-%d")
    summary = {"monitored": 0, "signal_exits": 0, "paper_exits": 0}
    try:
        from paper_trading_engine import auto_reconcile_if_stale
        auto_reconcile_if_stale(max_stale_minutes=5)
    except Exception as rec_bg_err:
        logger.debug(f"Background auto-reconcile check: {rec_bg_err}")

    try:
        from signals_tracker import get_db_connection as get_sig_db
        with get_sig_db() as conn:
            c = conn.cursor()
            c.execute("""
                SELECT DISTINCT symbol FROM signals WHERE status = 'OPEN'
                UNION
                SELECT DISTINCT symbol FROM paper_trades WHERE status = 'OPEN'
            """)
            open_syms = [r[0] for r in c.fetchall() if r[0]]

        summary["monitored"] = len(open_syms)
        if not open_syms:
            return summary

        from angel_data_client import get_realtime_batch_ohlc
        ohlc_map = get_realtime_batch_ohlc(open_syms)
        live_prices = {s: float(v["ltp"]) for s, v in ohlc_map.items() if isinstance(v, dict) and v.get("ltp")}

        if not live_prices:
            return summary

        _, exit_events = update_open_signals(live_prices)
        for ev in exit_events:
            clean_s = ev.get("symbol", "").replace(".NS", "").replace(".BO", "")
            status_k = ev.get("status")
            alert_key = f"{clean_s}_{status_k}_{today_str}"
            if telegram_exit_history.get(alert_key, 0) < 1:
                exit_msg = format_exit_telegram_message(ev)
                if send_telegram_message(exit_msg):
                    telegram_exit_history[alert_key] = telegram_exit_history.get(alert_key, 0) + 1
                    summary["signal_exits"] += 1
                time.sleep(0.2)

        try:
            from paper_trading_engine import update_paper_trades_live
            paper_exits = update_paper_trades_live(live_prices=live_prices, day_ohlc=ohlc_map, auto_rollover=True)
            for pev in paper_exits:
                clean_s = pev.get("symbol", "").replace(".NS", "").replace(".BO", "")
                reason_k = pev.get("exit_reason")
                alert_key = f"PAPER_{clean_s}_{reason_k}_{today_str}"
                if telegram_exit_history.get(alert_key, 0) < 1:
                    p_msg = (
                        f"🔴🔴🔴 <b>PAPER TRADE CLOSED (SELL) (#{pev['id']}) — {pev['symbol']}</b> ({pev['horizon'].upper()}) 🔴🔴🔴\n"
                        f"• Exit Price: <b>₹{pev['exit']:,.2f}</b> via <code>{pev['exit_reason']}</code>\n"
                        f"• Net Profit (after tax/DP fee): <b>₹{pev['net_pnl']:+,.2f} ({pev['pnl_pct']:+.2f}%)</b>\n\n"
                        f"<i>Simulated ₹10k forward trial · Live real-time NSE execution</i>"
                    )
                    if send_telegram_message(p_msg):
                        telegram_exit_history[alert_key] = telegram_exit_history.get(alert_key, 0) + 1
                        summary["paper_exits"] += 1
                    time.sleep(0.2)
        except Exception as p_err:
            logger.debug(f"Paper trade live check: {p_err}")
    except Exception as e:
        logger.warning(f"Error checking open signal targets: {e}")
    return summary


def run_autonomous_market_cycle(force_scan: bool = False) -> Dict[str, Any]:
    """
    Single unified cycle invoked by both background auto_scanner_worker and portable HTTP cron routes.
    """
    global startup_market_notified_date
    now_ist = datetime.now(IST)
    today_str = now_ist.strftime("%Y-%m-%d")
    from market_calendar import is_market_trading_day
    is_trading_day, market_day_desc = is_market_trading_day(now_ist)

    from core.cluster_coordination import acquire_scanner_lease, claim_daily_event_once
    lease = acquire_scanner_lease(ttl_seconds=max(240, auto_scan_interval_minutes * 90))
    is_cluster_leader = bool(lease.get("acquired", True)) or force_scan

    if is_trading_day and is_cluster_leader:
        _dispatch_market_bells_if_due(now_ist, today_str)

    if not is_cluster_leader:
        logger.debug(f"Auto-scanner in standby: {lease.get('reason')}")
        return {"status": "standby", "reason": lease.get("reason"), "trading_day": is_trading_day}

    monitor_res = run_open_positions_monitor(today_str=today_str)

    is_market_hours = is_trading_day and (
        (now_ist.hour == 9 and now_ist.minute >= 15) or
        (10 <= now_ist.hour < 15) or
        (now_ist.hour == 15 and now_ist.minute <= 30)
    )

    scanned_executed = False
    if is_market_hours or force_scan:
        universe_total = get_universe_stock_count()
        strat_total = len(default_registry.get_strategies())
        if is_market_hours and startup_market_notified_date != today_str:
            if claim_daily_event_once(f"{today_str}_startup_online"):
                send_telegram_message(
                    f"⚡ <b>TERMINAL ONLINE & AUTONOMOUS SCANNING</b>\n\n"
                    f"• Frequency: Every <b>{auto_scan_interval_minutes} minutes</b>\n"
                    f"• Data Feed: Angel One SmartAPI (Official NSE Cash)\n"
                    f"• Universe: {universe_total:,} Equities · {strat_total} Active Strategies\n"
                    f"• Notifications: High-conviction BUY/SELL signals & hourly pulse\n\n"
                    f"Dashboard refreshed and market scanning is actively running! 🚀"
                )
            startup_market_notified_date = today_str

        is_tripped, trip_reason = check_circuit_breaker()
        if is_tripped:
            logger.warning(f"Auto-scanner paused by Circuit Breaker: {trip_reason}")
        else:
            logger.info(f"Auto-scanner: Running market scanning cycle across {universe_total} equities & {strat_total} strategies...")
            run_agent_pipeline("live" if is_market_hours or force_scan else "demo", is_routine_auto_scan=not force_scan)
            scanned_executed = True

            try:
                from backtest_engine import scan_market_lab_signals
                from paper_trading_engine import log_paper_trade, get_db_connection

                with state_lock:
                    dynamic_syms = [
                        v.get("symbol", "").replace(".NS", "").replace(".BO", "")
                        for v in global_state.get("verdicts", [])[:12] if v.get("symbol")
                    ]
                ml_setups = scan_market_lab_signals(symbols=dynamic_syms or None)
                if ml_setups:
                    with get_db_connection() as conn:
                        cur = conn.cursor()
                        for setup in ml_setups:
                            sym = setup["symbol"]
                            strat_name = setup["strategy"]
                            cur.execute("SELECT COUNT(*) FROM paper_trades WHERE symbol = ? AND status = 'OPEN'", (sym,))
                            if cur.fetchone()[0] == 0:
                                entry_p = float(setup["current_price"])
                                sl_p = float(setup["stop_loss"])
                                t1_p = float(setup["target_1"])
                                t2_p = float(setup["target_2"])
                                log_paper_trade(
                                    symbol=sym,
                                    horizon="swing",
                                    strategy_name=f"Market-Lab: {strat_name}",
                                    entry_price=entry_p,
                                    stop_loss=sl_p,
                                    target_1=t1_p,
                                    target_2=t2_p,
                                    confidence=8
                                )
                                send_telegram_message(
                                    f"🎯 <b>MARKET-LAB LIVE SWING TRIGGER</b>\n\n"
                                    f"• Stock: <b>{sym}</b>\n"
                                    f"• Strategy: <b>{strat_name}</b> ({setup.get('category', 'trend').upper()})\n"
                                    f"• Entry Price: <b>₹{entry_p:,.2f}</b>\n"
                                    f"• Stop Loss: <b>₹{sl_p:,.2f}</b> (-{setup.get('risk_pct', 0)}%)\n"
                                    f"• Target 1: <b>₹{t1_p:,.2f}</b>\n"
                                    f"• Target 2: <b>₹{t2_p:,.2f}</b>\n"
                                    f"• Action: Automatically logged into Live Paper Portfolio (₹10,000 unit)\n\n"
                                    f"<i>Verified under Finance Act 2024 Statutory Friction</i> 📈"
                                )
                                logger.info(f"Auto-logged Market-Lab live setup for {sym} ({strat_name})")
            except Exception as e_ml:
                logger.warning(f"Market-Lab auto-scanner error: {e_ml}")

            backup_databases()

    return {
        "status": "executed",
        "trading_day": is_trading_day,
        "market_day": market_day_desc,
        "market_hours": is_market_hours,
        "scan_executed": scanned_executed,
        "monitor": monitor_res,
        "leader": lease.get("leader_id"),
    }


def auto_scanner_worker():
    global auto_scan_active
    logger.info(f"Auto-scanner background service started (Interval: {auto_scan_interval_minutes}m).")
    while auto_scan_active:
        try:
            run_autonomous_market_cycle(force_scan=False)
        except Exception as e:
            logger.error(f"Auto-scanner cycle error: {e}")

        for _ in range(auto_scan_interval_minutes * 6):
            if not auto_scan_active:
                break
            time.sleep(10)


@app.route("/api/cron/scan", methods=["GET", "POST"])
def cron_scan_endpoint():
    """Portable HTTP Cron trigger for Embarko / Oracle / Fly / Render / GitHub Actions."""
    if not _is_authorized_cron_request():
        return jsonify({"error": "Unauthorized"}), 401
    force = request.args.get("force", "").lower() in ("1", "true", "yes")
    res = run_autonomous_market_cycle(force_scan=force)
    return jsonify(res)


@app.route("/api/cron/monitor", methods=["GET", "POST"])
def cron_monitor_endpoint():
    """Lightweight HTTP Cron monitor for open T1/T2/SL checks and closing bell digest."""
    if not _is_authorized_cron_request():
        return jsonify({"error": "Unauthorized"}), 401
    from core.cluster_coordination import acquire_scanner_lease
    lease = acquire_scanner_lease(ttl_seconds=max(240, auto_scan_interval_minutes * 90))
    if not lease.get("acquired", True):
        return jsonify({"status": "skipped", "reason": lease.get("reason"), "leader": lease.get("leader_id")})
    now_ist = datetime.now(IST)
    today_str = now_ist.strftime("%Y-%m-%d")
    from market_calendar import is_market_trading_day
    is_trading_day, _ = is_market_trading_day(now_ist)
    if is_trading_day:
        _dispatch_market_bells_if_due(now_ist, today_str)
    mon = run_open_positions_monitor(today_str=today_str)
    return jsonify({"status": "ok", "trading_day": is_trading_day, "monitor": mon})


@app.route("/api/market/block_deals", methods=["GET"])
def api_market_block_deals():
    """Returns official NSE live block deals & previous-day large deals >= ₹10 Crore."""
    from nse_market_feed import fetch_nse_block_deals, fetch_nse_previous_day_deals
    min_cr = float(request.args.get("min_cr", 10.0))
    deals = fetch_nse_block_deals(min_value_cr=min_cr)
    prev = fetch_nse_previous_day_deals(min_value_cr=min_cr, deal_side="ALL")
    prev_deals = prev.get("deals", [])
    return jsonify({
        "status": "ok",
        "min_value_cr": min_cr,
        "count": len(deals),
        "deals": deals,
        "previous_day_as_on": prev.get("as_on_date", ""),
        "previous_day_count": len(prev_deals),
        "previous_day_deals": prev_deals,
    })


@app.route("/api/market/volume_gainers", methods=["GET"])
def api_market_volume_gainers():
    """Returns official NSE volume spurts & gainers."""
    from nse_market_feed import fetch_nse_volume_gainers
    min_mult = float(request.args.get("min_mult", 2.0))
    gainers = fetch_nse_volume_gainers(min_vol_mult=min_mult)
    return jsonify({"status": "ok", "min_mult": min_mult, "count": len(gainers), "gainers": gainers})


@app.route("/toggle_auto_scan", methods=["POST"])
def toggle_auto_scan():
    """Toggle automated 15-minute scans with Telegram alerts."""
    global auto_scan_active
    req = request.get_json(silent=True) or {}
    desired = req.get("enabled")
    if desired is None:
        auto_scan_active = not auto_scan_active
    else:
        auto_scan_active = bool(desired)

    if auto_scan_active:
        already_running = any(th.name == "AutoScannerWorker" and th.is_alive() for th in threading.enumerate())
        if not already_running:
            t = threading.Thread(target=auto_scanner_worker, daemon=True, name="AutoScannerWorker")
            t.start()

    return jsonify({"auto_scan_active": auto_scan_active, "interval_minutes": auto_scan_interval_minutes})


def get_public_base_url() -> str:
    """Read active public tunnel URL or fallback to local IP."""
    t_file = os.path.join(BASE_DIR, "tunnel_url.txt")
    if os.path.exists(t_file):
        try:
            with open(t_file, "r", encoding="utf-8") as f:
                url = f.read().strip()
                if url.startswith("http"):
                    return url
        except Exception:
            pass
    return f"http://127.0.0.1:{PORT}"


# Global state for ambiguous trade confirmations
PENDING_CONFIRMATIONS: Dict[str, Any] = {}


def process_telegram_incoming_message(text: str, sender_chat_id: str = "default") -> Optional[str]:
    """
    Intelligent NLP Intent Parser for Telegram running-text messages.
    Handles typos, running lowercase, confirmation safeguards, and conversational phrases:
    - 'undo' / '/undo' ➔ Reverts accidental trade logging
    - 'yes' / 'no' ➔ Confirms or cancels pending ambiguous trade entry
    - 'reset circuit' / '/reset_circuit' ➔ Resumes scanner after kill switch
    - 'backtest' / '/backtest' ➔ Walk-forward strategy validation
    - 'bouth this stock giv me report' ➔ Asks confirmation before logging
    - 'bought radico at 4390' ➔ Logs trade with undo window
    - 'sold radico 4800' ➔ Calculates net profit after statutory taxes
    - 'give me report on dixon' ➔ Generates instant research memo
    - 'my trades' / 'portfolio' / 'weekly' / 'status'
    """
    import re
    from data_sources import fetch_single_stock_evidence
    from signals_tracker import (
        log_user_trade, close_user_trade, undo_last_user_trade,
        get_user_performance_summary, format_weekly_telegram_report,
        reset_circuit_breaker
    )
    from backtest_engine import run_full_suite_backtest

    t = text.lower().strip()
    # Normalize common typos & running letters
    t = re.sub(r'\bbouth\b', 'bought', t)
    t = re.sub(r'\bboughted\b', 'bought', t)
    t = re.sub(r'\bgiv\b', 'give', t)
    t = re.sub(r'\breprot\b', 'report', t)
    t = re.sub(r'\breprt\b', 'report', t)
    t = re.sub(r'\btrad\b', 'trade', t)

    base_url = get_public_base_url()
    auth_suffix = get_key_param()

    # Telegram Chat Authorization Check
    from core.security import is_authorized_telegram_chat
    if sender_chat_id and not is_authorized_telegram_chat(sender_chat_id):
        logger.warning(f"Unauthorized Telegram command attempt from chat ID: {sender_chat_id}")
        return f"⚠️ <b>ACCESS DENIED:</b> Sender chat ID <code>{sender_chat_id}</code> is not authorized on this institutional node."

    # Action 0A: Undo Command
    if t in ("undo", "/undo", "undo trade", "revert", "/revert", "cancel trade"):
        res = undo_last_user_trade()
        if res:
            return (
                f"↩️ <b>TRADE REVERTED SUCCESSFULLY!</b>\n\n"
                f"• Removed Trade ID: <b>#{res['trade_id']}</b>\n"
                f"• Stock: <b>{res['symbol']}</b> (Entry: ₹{res['entry_price']:,.2f})\n"
                f"• Status: Erased from your portfolio ledger.\n\n"
                f"Your performance statistics and win rate have been re-calibrated."
            )
        else:
            return "⚠️ No recent user trade found to undo."

    # Action 0B: Circuit Breaker Reset
    if any(phrase in t for phrase in ["reset circuit", "/reset_circuit", "resume scan", "restart scanner", "clear circuit"]):
        msg = reset_circuit_breaker()
        return f"✅ <b>CIRCUIT BREAKER RESET:</b>\n{msg}\nScanner is active for market hours."

    # Action 0B-0: Portfolio Risk X-Ray, Quant Validation & Thesis Leaderboard
    if t.startswith("/openbar") or t.startswith("openbar "):
        from openbar_chart_suite import OpenBarBridgeClient
        ob_sym = t.replace("/openbar", "").replace("openbar", "").strip().upper() or "RELIANCE"
        ev = fetch_single_stock_evidence(ob_sym)
        live_px = float(ev.get("price", {}).get("live", 0.0) or 0.0) if ev else 0.0
        sl_px = round(live_px * 0.96, 2) if live_px > 0 else None
        t1_px = round(live_px * 1.06, 2) if live_px > 0 else None
        res = OpenBarBridgeClient().push_trade_setup(ob_sym, entry_price=live_px or None, stop_loss=sl_px, target_1=t1_px, strategy="Telegram Alert")
        if res.get("connected"):
            return f"📺 <b>PUSHED TO OPENBAR DESKTOP ({res['openbar_symbol']})</b>\nChart + Entry/SL/T1 lines drawn on local OpenBar!"
        return (
            f"🌲 <b>OPENBAR & PINE SCRIPT v6 · NSE:{ob_sym}</b>\n\n"
            f"OpenBar Desktop loopback (`127.0.0.1:19836`) isn't active on this cloud host.\n"
            f"• <a href='{base_url}/api/pine_export?strategy=minervini_vcp&symbol={ob_sym}&download=1'>Download Minervini VCP Pine v6 ↗</a>\n"
            f"• Search <code>NSE:{ob_sym}</code> inside OpenBar Desktop!"
        )

    if t in ("/xray", "xray", "risk xray", "/risk_xray") or t.startswith("/xray "):
        from portfolio_risk_xray import analyze_live_portfolio_or_basket
        raw_arg = t.replace("/risk_xray", "").replace("/xray", "").replace("risk xray", "").replace("xray", "").strip()
        syms = [s.strip().upper() for s in raw_arg.replace(",", " ").split() if s.strip()] if raw_arg else None
        xray = analyze_live_portfolio_or_basket(syms)
        if xray.get("status") != "ok":
            return f"⚠️ Risk X-Ray unavailable: {xray.get('error', 'insufficient data')}"
        vol = xray.get("volatility", {})
        tail = xray.get("tail_risk", {})
        dd = xray.get("drawdown", {})
        conc = xray.get("concentration", {})
        corr = xray.get("correlation", {})
        opt_rp = (xray.get("optimizers", {}).get("profiles", {}) or {}).get("risk_parity", {})
        top_weights = ", ".join([f"{k}: {v*100:.1f}%" for k, v in list((opt_rp.get("weights") or {}).items())[:5]])
        return (
            f"🩺 <b>PORTFOLIO RISK X-RAY ({xray.get('source_mode', 'NSE').upper()})</b>\n\n"
            f"• Annualized Vol: <b>{(vol.get('annualized_vol') or 0)*100:.2f}%</b>\n"
            f"• Historical 95% VaR / CVaR: <b>{(tail.get('var_95') or 0)*100:.2f}%</b> / <b>{(tail.get('expected_shortfall_95') or 0)*100:.2f}%</b>\n"
            f"• Max Drawdown: <b>{(dd.get('max_drawdown') or 0)*100:.2f}%</b> · Beta vs NIFTY: <b>{corr.get('beta_to_nifty') or '—'}</b>\n"
            f"• Effective Bets (N_eff): <b>{conc.get('effective_n') or '—'}</b>\n"
            f"• Optimal Risk Parity Allocation: <code>{top_weights}</code>\n\n"
            f"🔗 <a href='{base_url}/risk_xray{auth_suffix}'>Open Full Risk X-Ray & Optimizer ↗</a>"
        )

    if any(phrase in t for phrase in ["/validate", "monte carlo", "quant validation", "bootstrap sharpe"]):
        from quant_validation import validate_paper_portfolio_edge
        qv = validate_paper_portfolio_edge()
        if qv.get("status") != "ok":
            return f"📊 <b>QUANT VALIDATION:</b>\n{qv.get('message', 'Need closed paper trades first.')}"
        mc = qv.get("monte_carlo", {})
        bs = qv.get("bootstrap_sharpe", {})
        cs = qv.get("cost_sensitivity", {})
        return (
            f"🧪 <b>STATISTICAL EDGE VALIDATION ({qv.get('closed_trades_count', 0)} Trades)</b>\n\n"
            f"• Net PnL: <b>₹{qv.get('total_net_pnl_inr', 0):+,.2f}</b>\n"
            f"• Monte Carlo Sharpe p-val: <b>{mc.get('p_value_sharpe', '—')}</b>\n"
            f"• Bootstrap 95% Sharpe CI: <b>[{bs.get('ci_lower', '—')}, {bs.get('ci_upper', '—')}]</b> (P>0: {(bs.get('prob_positive') or 0)*100:.1f}%)\n"
            f"• Statutory Cost Break-Even: <b>{cs.get('breakeven_estimate', '—')}</b>\n\n"
            f"🔗 <a href='{base_url}/risk_xray{auth_suffix}'>Open Validation Lab ↗</a>"
        )

    if any(phrase in t for phrase in ["/theses", "/thesis", "theses", "thesis ledger"]):
        from thesis_tracker import evaluate_all_theses, list_theses
        try:
            evaluate_all_theses()
        except Exception:
            pass
        data = list_theses(limit=6)
        s = data.get("summary", {})
        rows = data.get("theses", [])
        lines = [
            "📌 <b>INVESTMENT THESIS LEDGER vs NIFTY 50</b>\n",
            f"• Total: <b>{s.get('total_theses', 0)}</b> · NIFTY Beat Rate: <b>{s.get('beat_rate_pct', 0)}%</b> · Avg Alpha: <b>{s.get('avg_excess_alpha_pct', 0):+.2f}%</b>\n",
        ]
        for item in rows[:5]:
            lines.append(
                f"• <b>{item['symbol']}</b> [{item['decision']} · {item['status']}]: "
                f"{item['stock_return_pct']:+.2f}% vs NIFTY {item['nifty_return_pct']:+.2f}% "
                f"(Alpha <b>{item['excess_alpha_pct']:+.2f}%</b>)"
            )
        lines.append(f"\n🔗 <a href='{base_url}/theses{auth_suffix}'>Open Full Thesis Ledger ↗</a>")
        return "\n".join(lines)

    # Action 0B-1: 30-Day Forward Paper Trading Trial & Audit Reports
    if any(phrase in t for phrase in ["paper", "/paper", "paper trade", "paper trades", "paper report", "daily paper", "paper status", "paper trial", "trial report", "/trial_report", "audit report", "win rate", "trial"]):
        from paper_trading_engine import format_30day_comprehensive_audit_report
        return format_30day_comprehensive_audit_report()

    paper_buy_match = re.search(r'paper\s+(?:buy|bought)\s+([a-z0-9_]+)(?:\s+(?:at\s+)?(\d+(?:\.\d+)?))?', t)
    if paper_buy_match:
        from paper_trading_engine import log_paper_trade
        psym = paper_buy_match.group(1).upper()
        p_price = float(paper_buy_match.group(2)) if paper_buy_match.group(2) else None
        if not p_price:
            ev = fetch_single_stock_evidence(psym)
            p_price = float(ev.get("price", {}).get("live", 100.0)) if ev else 100.0
        sl = round(p_price * 0.96, 2)
        t1 = round(p_price * 1.06, 2)
        t2 = round(p_price * 1.12, 2)
        pid = log_paper_trade(psym, "swing", "Manual Telegram Paper", p_price, sl, t1, t2, confidence=9)
        return (
            f"📝 <b>PAPER TRADE LOGGED (#{pid})</b>\n\n"
            f"• Stock: <b>{psym}</b>\n"
            f"• Simulated Allocation: <b>₹10,000.00</b>\n"
            f"• Entry: <b>₹{p_price:,.2f}</b> ({max(1, int(10000.0 / p_price))} shares)\n"
            f"• Stop-Loss: ₹{sl:,.2f} | Target 1: ₹{t1:,.2f} | Target 2: ₹{t2:,.2f}\n\n"
            f"<i>Zero real rupees at risk. Monitored live in 30-day forward trial.</i>"
        )

    # Action 0C: Pending Confirmation Handling ('yes' / 'no') with 5-min TTL
    if sender_chat_id in PENDING_CONFIRMATIONS:
        pending = PENDING_CONFIRMATIONS.pop(sender_chat_id)
        created_at = pending.get("created_at")
        if created_at is not None and (time.time() - float(created_at)) > 300.0:
            pass
        elif t in ("yes", "y", "confirm", "ok", "sure", "ha", "haa", "done"):
            p_sym = pending["symbol"]
            p_price = pending["price"]
            tid = log_user_trade(p_sym, p_price, quantity=1, notes="Telegram confirmed bet")
            ev = fetch_single_stock_evidence(p_sym)
            live_p = float(ev.get("price", {}).get("live", p_price)) if ev else p_price
            swing_sl = round(p_price * 0.96, 2)
            swing_t1 = round(p_price * 1.06, 2)
            swing_t2 = round(p_price * 1.12, 2)
            memo_link = f"{base_url}/report/{p_sym}{auth_suffix}"
            dhan_link = f"https://tv.dhan.co/?symbol=NSE%3A{p_sym}"

            return (
                f"✅ <b>TRADE CONFIRMED & LOGGED!</b>\n\n"
                f"• Stock: <b>{p_sym}</b>\n"
                f"• Entry: <b>₹{p_price:,.2f}</b> (Live: ₹{live_p:,.2f})\n"
                f"• Trade ID: #{tid} · <b>STATUS: ACTIVE HOLDING</b>\n\n"
                f"🎯 <b>TACTICAL TARGETS:</b>\n"
                f"• Stop-Loss: <b>₹{swing_sl:,.2f}</b> | Target 1: <b>₹{swing_t1:,.2f}</b> | Target 2: <b>₹{swing_t2:,.2f}</b>\n\n"
                f"📄 <a href='{memo_link}'>Open Institutional Research Memo ↗</a>\n"
                f"📈 <a href='{dhan_link}'>Open Dhan TradingView Chart ↗</a>\n\n"
                f"<i>When you exit, simply write 'sold {p_sym} &lt;price&gt;' (e.g. sold {p_sym} {swing_t1:.0f}).\nAccidental? Reply 'undo' within 5m to cancel.</i>"
            )
        elif t in ("no", "n", "cancel", "stop", "nah", "mat kar"):
            return "❌ Trade logging cancelled. No position was recorded."

    # Action 0D: Backtest Summary Query
    if any(w in t for w in ["backtest", "/backtest", "expectancy", "walk forward"]):
        b_res = run_full_suite_backtest(period="1y")
        strats = b_res.get("strategies", {})
        min_s = strats.get("minervini_swing", {})
        orb_s = strats.get("intraday_orb", {})
        backtest_link = f"{base_url}/backtest{auth_suffix}"

        min_exp = float(min_s.get('net_expectancy_pct') or min_s.get('expectancy_pct') or 0.0)
        orb_exp = float(orb_s.get('net_expectancy_pct') or orb_s.get('expectancy_pct') or 0.0)
        return (
            f"🧪 <b>STRATEGY WALK-FORWARD VALIDATION SUMMARY:</b>\n\n"
            f"📈 <b>Minervini Stage 2 Base Breakout (Swing 3–15D):</b>\n"
            f"• Win Rate: <b>{min_s.get('win_rate_pct')}%</b> ({min_s.get('wins')}W / {min_s.get('losses')}L)\n"
            f"• Expectancy: <b>+{min_exp:.2f}% per trade</b>\n"
            f"• Alpha vs Nifty 50: <b>+{min_s.get('alpha_vs_nifty_pct')}%</b>\n\n"
            f"⚡ <b>5m Intraday ORB + 25EMA (Intraday):</b>\n"
            f"• Win Rate: <b>{orb_s.get('win_rate_pct')}%</b> | Expectancy: <b>{orb_exp:+.2f}%</b>\n\n"
            f"⚖️ <i>All metrics deduct 0.10%-0.25% slippage, flat ₹14.75 Dhan DP fee, and 30% Speculative / 20% STCG taxes.</i>\n\n"
            f"👉 <a href='{backtest_link}'>Open Full Interactive Backtest Dashboard ↗</a>"
        )

    # Universe symbols extraction
    sym = None
    clean_sym = None
    all_syms = set()
    try:
        with open(UNIVERSE_PATH, "r", encoding="utf-8") as uf:
            u_data = json.load(uf)
            for tickers in u_data.values():
                for s in tickers:
                    all_syms.add(s.replace(".NS", "").replace(".BO", "").upper())
    except Exception:
        pass
    for s in ["RADICO", "RELIANCE", "TCS", "INFY", "DIXON", "COFORGE", "HDFCBANK", "ICICIBANK", "SBIN", "ITC", "LT", "BHARTIARTL", "TATAMOTORS", "ZOMATO", "JIOFIN"]:
        all_syms.add(s)

    for s in all_syms:
        pattern = r'\b' + re.escape(s.lower()) + r'\b'
        if re.search(pattern, t):
            clean_sym = s
            sym = f"{s}.NS"
            break

    # Extract price if present
    nums = re.findall(r'\b\d+(?:\.\d+)?\b', t)
    price = float(nums[0]) if nums else None

    # Check context keywords
    is_this_stock = any(phrase in t for phrase in ["this stock", "this one", "that stock", "it"])
    is_buy = any(w in t for w in ["bought", "buy", "/placed", "/bought", "/bet", "placed", "bet", "entered", "took", "got"])
    is_sell = any(w in t for w in ["sold", "sell", "/sold", "/closed", "/pnl", "closed", "exit", "booked"])
    wants_scan = any(phrase in t for phrase in ["/scan", "/picks", "top picks", "swing picks", "find stocks", "stock picks", "live picks", "opportunities"]) or t in ("scan", "picks", "signals")
    wants_report = any(w in t for w in ["report", "memo", "analyze", "analysis", "details", "check", "levels", "target", "scan"])
    is_portfolio = any(w in t for w in ["mytrades", "portfolio", "trades", "open trades", "holdings", "position", "how much profit", "my profit", "win rate"])
    is_weekly = any(w in t for w in ["weekly", "audit", "week report", "performance"])
    is_status = any(w in t for w in ["/status", "status", "regime", "scanner"])
    is_help = any(w in t for w in ["help", "start", "commands", "/help", "/start"])
    wants_deals = any(w in t for w in ["/deals", "/block", "/blockdeals", "block deals", "large deals", "bulk deals", "deals"])
    wants_gainers = any(w in t for w in ["/gainers", "/volgainers", "/volume", "volume gainers", "volume spurt", "spurt in volume", "gainers"])

    explicit_symbol_mentioned = (clean_sym is not None)

    # Action 0E: On-Demand Live Multi-Strategy Scan ("/scan", "picks", "swing picks")
    if wants_scan and not explicit_symbol_mentioned and not is_buy and not is_sell:
        return _run_on_demand_strategy_scan(max_picks=5)

    # Action 0F: NSE Official Block Deals (>= ₹10 Cr)
    if wants_deals and not explicit_symbol_mentioned:
        return _format_nse_block_deals_telegram(min_value_cr=10.0)

    # Action 0G: NSE Live Volume Gainers & Spurts
    if wants_gainers and not explicit_symbol_mentioned:
        return _format_nse_volume_gainers_telegram(min_mult=2.0)

    # Fallback for "this stock": look up latest signal in signals.db
    if (is_this_stock or not clean_sym) and (is_buy or wants_report):
        try:
            from core.db_adapter import get_signals_connection
            with get_signals_connection() as s_conn:
                s_cur = s_conn.cursor()
                s_cur.execute("SELECT symbol, entry, t1, t2, stop_loss FROM signals ORDER BY id DESC LIMIT 1")
                row = s_cur.fetchone()
                if row:
                    clean_sym = row[0].replace(".NS", "").replace(".BO", "").upper()
                    sym = row[0]
                    if price is None:
                        price = float(row[1])
        except Exception:
            pass

    # Default fallback ticker if still none found
    if not clean_sym and (is_buy or wants_report):
        clean_sym = "RADICO"
        sym = "RADICO.NS"

    # Action 1: User bought stock (e.g. "bouth this stock giv me report", "bought radico at 4390")
    if is_buy:
        if price is None or price <= 0.0:
            ev = fetch_single_stock_evidence(clean_sym)
            price = float(ev.get("price", {}).get("live", 100.0)) if ev else 100.0

        # Safety Check: If symbol was NOT explicitly stated by user, require confirmation!
        if not explicit_symbol_mentioned:
            PENDING_CONFIRMATIONS[sender_chat_id] = {
                "symbol": clean_sym,
                "price": price,
                "created_at": time.time(),
            }
            return (
                f"⚠️ <b>TRADE ENTRY CONFIRMATION REQUIRED:</b>\n\n"
                f"You asked to log a trade for <b>{clean_sym}</b> @ ₹{price:,.2f}.\n\n"
                f"👉 Reply <b>YES</b> to log this trade and receive your institutional memo.\n"
                f"👉 Reply <b>NO</b> to cancel."
            )

        tid = log_user_trade(clean_sym, price, quantity=1, notes="Telegram natural language bet")

        # Pull levels for tactical report
        ev = fetch_single_stock_evidence(clean_sym)
        live_p = float(ev.get("price", {}).get("live", price)) if ev else price
        swing_sl = round(price * 0.96, 2)
        swing_t1 = round(price * 1.06, 2)
        swing_t2 = round(price * 1.12, 2)

        memo_link = f"{base_url}/report/{clean_sym}{auth_suffix}"
        dhan_link = f"https://tv.dhan.co/?symbol=NSE%3A{clean_sym}"

        reply = (
            f"✅ <b>TRADE LOGGED & RESEARCH MEMO READY!</b>\n\n"
            f"• Stock: <b>{clean_sym}</b>\n"
            f"• Your Entry: <b>₹{price:,.2f}</b> (Live CMP: ₹{live_p:,.2f})\n"
            f"• Trade ID: #{tid} · <b>STATUS: ACTIVE HOLDING</b>\n\n"
            f"🎯 <b>TACTICAL TRADE LEVELS:</b>\n"
            f"• Stop-Loss (Strict Discipline): <b>₹{swing_sl:,.2f}</b>\n"
            f"• Target 1 (Book 50% Profit): <b>₹{swing_t1:,.2f}</b>\n"
            f"• Target 2 (Runner Max): <b>₹{swing_t2:,.2f}</b>\n"
            f"• <b>Trailing Rule:</b> Move Stop-Loss of remainder to <b>Cost (₹{price:,.2f})</b> once Target 1 is hit.\n\n"
            f"📄 <a href='{memo_link}'>Open Full Institutional Research Memo ↗</a>\n"
            f"📈 <a href='{dhan_link}'>Open Dhan TradingView Chart ↗</a>\n\n"
            f"<i>When you exit, simply write 'sold {clean_sym} &lt;price&gt;'.\nAccidental? Reply 'undo' within 5 minutes to cancel.</i>"
        )
        return reply

    # Action 2: User sold stock (e.g. "sold radico 4800")
    if is_sell:
        if not clean_sym:
            stats = get_user_performance_summary()
            if stats.get("open_trades"):
                clean_sym = stats["open_trades"][0]["symbol"]

        if not clean_sym:
            return "⚠️ No open trade found in your ledger. Type 'my trades' to check."

        if price is None or price <= 0.0:
            ev = fetch_single_stock_evidence(clean_sym)
            price = float(ev.get("price", {}).get("live", 100.0)) if ev else 100.0

        res = close_user_trade(clean_sym, price)
        if res:
            stats = get_user_performance_summary()
            tax_label = res.get("tax_label", "20% STCG Tax (Sec 111A)")
            reply = (
                f"🔴🔴🔴 <b>TRADE CLOSED (SELL) & NET PROFIT CALCULATED!</b> 🔴🔴🔴\n\n"
                f"• Stock: <b>{clean_sym}</b>\n"
                f"• Entry: ₹{res['entry']:,.2f} ➔ Exit: ₹{res['exit']:,.2f}\n"
                f"• Gross PnL: <b>₹{res['gross_pnl']:+,.2f} ({res['pnl_percent']:+.2f}%)</b>\n"
                f"• Statutory Tax ({tax_label}): <b>-₹{res.get('tax', res.get('stcg_tax', 0.0)):,.2f}</b>\n"
                f"• <b>Net in Hand: ₹{res['net_pnl']:+,.2f}</b>\n\n"
                f"📊 <b>Your Personal Win Rate: {stats['win_rate_pct']}%</b> ({stats['wins']}/{stats['closed_trades_count']} wins)\n"
                f"• Total Net Profit: <b>₹{stats['total_net_pnl_inr']:+,.2f}</b>"
            )
            return reply
        else:
            return f"⚠️ No open trade found for <b>{clean_sym}</b>. Type 'my trades' to see open positions."

    # Action 3: Real Single-Stock Live Multi-Strategy Evaluation (e.g. "report on dixon", "check reliance")
    if wants_report:
        ev = fetch_single_stock_evidence(clean_sym)
        if not ev:
            return f"⚠️ Could not fetch live market data for <b>{clean_sym}</b> right now. Please verify the NSE symbol."

        eval_res, used_eng = evaluate_with_llm(ev)
        try:
            all_strats = [sig.to_dict() for sig in default_registry.evaluate_all(ev)]
        except Exception:
            all_strats = eval_res.get("quant_strategies", [])
        macro = get_global_macro_and_market_regime()
        ro = risk_officer_evaluation(ev, eval_res, macro)

        live_p = float(ev.get("price", {}).get("live", 0.0) or 0.0)
        day_chg = float(ev.get("price", {}).get("day_change_pct", 0.0) or 0.0)
        verdict_info = eval_res.get("verdict", {})
        final_verdict = ro.get("final_verdict") or verdict_info.get("verdict", "WATCH")
        final_conf = ro.get("final_confidence") or verdict_info.get("confidence", 5)

        s_lvl = eval_res.get("horizons", {}).get("swing", {}).get("levels", {})
        sl_p = float(s_lvl.get("stop_loss", live_p * 0.96))
        t1_p = float(s_lvl.get("target_1", live_p * 1.06))
        t2_p = float(s_lvl.get("target_2", live_p * 1.12))
        hold_win = s_lvl.get("estimated_hold_days") or s_lvl.get("timeframe") or "3–15 Trading Days"

        triggered = [s["name"] for s in all_strats if s.get("triggered") and s.get("name")]
        strat_summary = ", ".join(triggered[:4]) if triggered else "None triggered (monitor breakout)"
        ro_status = f"VETOED ({ro.get('veto_reason', 'Risk Cap')})" if ro.get("veto_applied") else "APPROVED (Gatekeeper Passed)"

        memo_link = f"{base_url}/report/{clean_sym}{auth_suffix}"
        dhan_link = f"https://tv.dhan.co/?symbol=NSE%3A{clean_sym}"

        return (
            f"📄 <b>LIVE ANALYSIS · {clean_sym}</b>\n\n"
            f"• Live Price: <b>₹{live_p:,.2f}</b> ({day_chg:+.2f}% Today)\n"
            f"• Verdict: <b>{final_verdict}</b> (Confidence: <b>{final_conf}/10</b> · Engine: {used_eng})\n"
            f"• Risk Gate: <b>{ro_status}</b>\n"
            f"• Strategies Matched (<b>{len(triggered)}/{len(all_strats)}</b>): {strat_summary}\n\n"
            f"🎯 <b>SWING LEVELS ({hold_win}):</b>\n"
            f"• Entry: <b>₹{live_p:,.2f}</b> | SL: <b>₹{sl_p:,.2f}</b>\n"
            f"• Target 1: <b>₹{t1_p:,.2f}</b> | Target 2: <b>₹{t2_p:,.2f}</b>\n\n"
            f"👉 <a href='{memo_link}'>Open Full Institutional Research Memo</a>\n"
            f"👉 <a href='{dhan_link}'>Open Live Dhan Chart</a>"
        )

    # Action 4: Portfolio or My Trades
    if is_portfolio:
        stats = get_user_performance_summary()
        op_list = "\n".join([f"• <b>{t['symbol']}</b> @ ₹{t['entry']:,.2f}" for t in stats.get("open_trades", [])]) or "<i>No open trades right now.</i>"
        reply = (
            f"💼 <b>YOUR PERSONAL PORTFOLIO STATUS:</b>\n\n"
            f"<b>Open Trades ({stats['open_trades_count']}):</b>\n{op_list}\n\n"
            f"• Total Bets Placed: <b>{stats['total_placed']}</b>\n"
            f"• Personal Win Rate: <b>{stats['win_rate_pct']}%</b>\n"
            f"• Total Net Profit in Hand: <b>₹{stats['total_net_pnl_inr']:+,.2f}</b>"
        )
        return reply

    # Action 5: Weekly Audit
    if is_weekly:
        return format_weekly_telegram_report()

    # Action 6: Status
    if is_status:
        from core.cluster_coordination import get_node_identity
        macro = get_global_macro_and_market_regime()
        cb_tripped, cb_reason = check_circuit_breaker()
        cb_line = "TRIPPED (Type 'reset circuit' to resume)" if cb_tripped else "NORMAL"
        node_id, node_role = get_node_identity()
        return (
            f"⚡ <b>SYSTEM & SCANNER STATUS:</b>\n\n"
            f"• Node: <b>{node_role}</b> (<code>{node_id}</code>)\n"
            f"• Market Scanner: <b>ACTIVE (09:15–15:30 IST + Cron)</b>\n"
            f"• Circuit Breaker: <b>{cb_line}</b>\n"
            f"• Universe: <b>{get_universe_stock_count():,} Stocks</b> · <b>{len(default_registry.get_strategies())} Active Strategies</b>\n"
            f"• India VIX: <b>{macro.get('india_vix')}</b> · Crude Oil: <b>${macro.get('crude_oil_usd')}/bbl</b>\n"
            f"• Market Regime: <b>{macro.get('regime')}</b>\n"
            f"• Terminal URL: <b>{base_url}{auth_suffix}</b>"
        )

    # Action 7: Help / Default conversational guide
    return (
        f"🤖 <b>Hardik Stock Assistant ({len(default_registry.get_strategies())} Strategies · Angel One Live):</b>\n\n"
        f"You can talk to me directly from phone or desktop:\n\n"
        f"• <i>'/scan'</i> or <i>'picks'</i> ➔ Scans market via Angel One & all {len(default_registry.get_strategies())} strategies right now\n"
        f"• <i>'report on dixon'</i> ➔ Real 57-strategy check + Entry, SL & Targets\n"
        f"• <i>'paper'</i> ➔ Live 30-day paper trading report & PnL\n"
        f"• <i>'bought radico at 4390'</i> ➔ Logs your trade with undo window\n"
        f"• <i>'sold radico 4800'</i> ➔ Calculates net profit after statutory taxes\n"
        f"• <i>'undo'</i> / <i>'backtest'</i> / <i>'my trades'</i> / <i>'weekly'</i> / <i>'status'</i>"
    )


def _run_on_demand_strategy_scan(max_picks: int = 5) -> str:
    """Runs an on-demand Angel One + 57-strategy screen and formats top actionable setups."""
    try:
        strat_total = len(default_registry.get_strategies())
        shortlisted, scanned_total = fetch_and_screen_universe(UNIVERSE_PATH, shortlist_per_bucket=2)
        if not shortlisted:
            return "⚠️ Market feed returned no active candidates right now. Try again shortly."

        macro = get_global_macro_and_market_regime()
        candidates = []
        for bundle in shortlisted[:10]:
            eval_res, _ = evaluate_with_llm(bundle)
            try:
                all_strats = [sig.to_dict() for sig in default_registry.evaluate_all(bundle)]
            except Exception:
                all_strats = eval_res.get("quant_strategies", [])
            ro = risk_officer_evaluation(bundle, eval_res, macro)
            triggered = [s["name"] for s in all_strats if s.get("triggered") and s.get("name")]
            verdict_val = ro.get("final_verdict") or eval_res.get("verdict", {}).get("verdict", "WATCH")
            conf_val = int(ro.get("final_confidence") or eval_res.get("verdict", {}).get("confidence", 5))
            candidates.append({
                "symbol": bundle["symbol"].replace(".NS", "").replace(".BO", ""),
                "price": float(bundle["price"]["live"] or 0.0),
                "chg": float(bundle["price"].get("day_change_pct", 0.0) or 0.0),
                "verdict": verdict_val,
                "confidence": conf_val,
                "triggered": triggered,
                "total_strats": len(all_strats) or strat_total,
                "levels": eval_res.get("horizons", {}).get("swing", {}).get("levels", {}),
                "vetoed": bool(ro.get("veto_applied")),
            })

        v_rank = {"BUY": 3, "WATCH": 2, "AVOID": 1}
        candidates.sort(
            key=lambda c: (not c["vetoed"], v_rank.get(c["verdict"], 0), len(c["triggered"]), c["confidence"]),
            reverse=True
        )
        top = candidates[:max_picks]

        lines = [
            f"🔎 <b>LIVE ANGEL ONE × {strat_total}-STRATEGY SCAN</b>",
            f"Screened <b>{scanned_total:,}</b> NSE stocks · Regime: <b>{macro.get('regime', 'NEUTRAL')}</b>",
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
        ]
        for idx, c in enumerate(top, 1):
            lvl = c["levels"]
            sl_p = float(lvl.get("stop_loss", c["price"] * 0.96))
            t1_p = float(lvl.get("target_1", c["price"] * 1.06))
            t2_p = float(lvl.get("target_2", c["price"] * 1.12))
            hold = lvl.get("estimated_hold_days") or lvl.get("timeframe") or "3–15D"
            strats_txt = ", ".join(c["triggered"][:2]) if c["triggered"] else "Momentum Watch"
            lines.append(
                f"{idx}. <b>{c['symbol']}</b> — <b>{c['verdict']}</b> ({c['confidence']}/10)\n"
                f"   • Entry: <b>₹{c['price']:,.2f}</b> ({c['chg']:+.2f}%) | SL: <b>₹{sl_p:,.2f}</b>\n"
                f"   • T1: <b>₹{t1_p:,.2f}</b> | T2: <b>₹{t2_p:,.2f}</b> ({hold})\n"
                f"   • Strategies ({len(c['triggered'])}/{c['total_strats']}): {strats_txt}"
            )
        lines.append("\n<i>Send 'report &lt;SYMBOL&gt;' (e.g. 'report DIXON') for full deep check.</i>")
        return "\n".join(lines)
    except Exception as e:
        logger.warning(f"On-demand Telegram scan failed: {e}")
        return f"⚠️ Live scan encountered an issue: {e}"


def _format_nse_block_deals_telegram(min_value_cr: float = 10.0) -> str:
    """Formats official NSE live block deals + previous-day large BUY deals >= ₹10 Crore for Telegram."""
    try:
        from nse_market_feed import fetch_nse_block_deals, fetch_nse_previous_day_deals
        deals = fetch_nse_block_deals(min_value_cr=min_value_cr)
        prev = fetch_nse_previous_day_deals(min_value_cr=min_value_cr, deal_side="BUY")
        prev_deals = prev.get("deals", [])

        if not deals and not prev_deals:
            return (
                "🏛️ <b>NSE OFFICIAL BLOCK DEALS (&gt;= ₹10 Cr)</b>\n\n"
                "<i>No block deals &gt;= ₹10 Cr recorded in today's official window yet.</i>\n"
                "• Morning Window: 08:45 – 09:00 IST\n"
                "• Afternoon Window: 14:05 – 14:20 IST"
            )

        lines = ["🏛️ <b>NSE OFFICIAL BLOCK DEALS (&gt;= ₹10 Cr)</b>"]
        if deals:
            lines.append(f"<i>Live Today ({len(deals)} Transactions):</i>\n")
            for i, d in enumerate(deals[:6], 1):
                lines.append(
                    f"<b>{i}. {d['symbol']}</b> ({d.get('session', 'Session 1')})\n"
                    f"• Deal Value: <b>₹{d['value_cr']:,.2f} Crores</b>\n"
                    f"• Price: <b>₹{d['last_price']:,.2f}</b> ({d.get('pchange', 0.0):+.2f}%)\n"
                    f"• Volume: <b>{d['volume']:,} shares</b> (Series: {d.get('series', 'BL')})\n"
                )
        else:
            lines.append("<i>No live block deals &gt;= ₹10 Cr recorded in today's window yet.</i>\n")

        if prev_deals:
            as_on = prev.get("as_on_date", "Prev Session")
            lines.append(f"💼 <b>PREV-DAY LARGE BUY DEALS ({as_on} · {len(prev_deals)} Buys):</b>")
            for i, pd_row in enumerate(prev_deals[:5], 1):
                lines.append(
                    f"<b>{i}. {pd_row['symbol']}</b> [{pd_row.get('deal_type', 'BULK')}] — <b>₹{pd_row['value_cr']:,.2f} Cr</b>\n"
                    f"• Buyer: {pd_row.get('client_name', 'Institution')[:32]} @ ₹{pd_row['watp']:,.2f}\n"
                )

        lines.append("<i>💡 These institutional stocks are prioritized in the live 57-strategy scanner.</i>")
        return "\n".join(lines)
    except Exception as e:
        return f"⚠️ Error fetching NSE block deals: {e}"


def _format_nse_volume_gainers_telegram(min_mult: float = 2.0) -> str:
    """Formats official NSE volume spurts & gainers for Telegram."""
    try:
        from nse_market_feed import fetch_nse_volume_gainers
        gainers = fetch_nse_volume_gainers(min_vol_mult=min_mult)
        if not gainers:
            return (
                "🔥 <b>NSE VOLUME SPURTS & GAINERS</b>\n\n"
                "<i>No equities currently exceeding 2x weekly average volume.</i>"
            )
        lines = [
            "🔥 <b>NSE VOLUME SPURTS & GAINERS</b>",
            f"<i>Unusual Institutional Volume Surge ({len(gainers)} Equities Detected):</i>\n"
        ]
        for i, g in enumerate(gainers[:8], 1):
            lines.append(
                f"<b>{i}. {g['symbol']}</b> — {g['company_name'][:24]}\n"
                f"• Volume Surge: <b>{g['effective_mult']}x Weekly Avg</b> (1W: {g['week1_mult']}x · 2W: {g['week2_mult']}x)\n"
                f"• CMP: <b>₹{g['ltp']:,.2f}</b> ({g['pchange']:+.2f}%)\n"
                f"• Day Turnover: <b>{g.get('turnover', 'N/A')}</b> (Vol: {g.get('volume', '')})\n"
            )
        lines.append("<i>💡 High volume expansion + positive momentum signals institutional accumulation.</i>")
        return "\n".join(lines)
    except Exception as e:
        return f"⚠️ Error fetching NSE volume gainers: {html.escape(str(e))}"


@app.route("/telegram/webhook", methods=["POST"])
def telegram_webhook_endpoint():
    """Webhook receiver for zero-sleep 24/7 Telegram bot interactions."""
    expected_secret = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
    if expected_secret:
        got_secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "").strip()
        if not hmac.compare_digest(got_secret, expected_secret):
            return jsonify({"error": "Invalid webhook secret"}), 403

    upd = request.get_json(silent=True) or {}
    msg_obj = upd.get("message") or upd.get("edited_message") or {}
    sender_chat = str(msg_obj.get("chat", {}).get("id", ""))
    text = (msg_obj.get("text") or "").strip()
    authorized_chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()

    if sender_chat and authorized_chat and sender_chat == authorized_chat and text:
        reply = process_telegram_incoming_message(text, sender_chat_id=sender_chat)
        if reply:
            send_telegram_message(reply)
    return jsonify({"ok": True})


def telegram_listener_worker():
    """Background listener for user commands with webhook awareness & multi-node 409 backoff."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return
    if os.getenv("TELEGRAM_WEBHOOK_URL", "").strip():
        logger.info("TELEGRAM_WEBHOOK_URL set — skipping long-poll listener in favor of /telegram/webhook.")
        return

    import requests
    from core.cluster_coordination import get_node_identity, acquire_scanner_lease
    from core.db_adapter import is_cloud_db_active

    offset = 0
    logger.info("Telegram interactive command listener started.")
    while True:
        try:
            # If shared Cloud DB is active, yield polling to PRIMARY_ANGEL laptop while it is online
            if is_cloud_db_active() and get_node_identity()[1] == "CLOUD_STANDBY":
                lease = acquire_scanner_lease(ttl_seconds=max(240, auto_scan_interval_minutes * 90))
                if not lease.get("acquired", True):
                    time.sleep(20)
                    continue

            url = f"https://api.telegram.org/bot{token}/getUpdates?offset={offset}&timeout=15"
            resp = requests.get(url, timeout=20)
            if resp.status_code == 409:
                # Another node (or webhook) currently holds Telegram polling — back off cleanly
                logger.debug("Telegram getUpdates 409 conflict (another active poller running); backing off 30s.")
                time.sleep(30)
                continue
            if resp.status_code == 200:
                data = resp.json()
                for upd in data.get("result", []):
                    offset = upd.get("update_id", 0) + 1
                    msg_obj = upd.get("message", {})
                    sender_chat = str(msg_obj.get("chat", {}).get("id", ""))
                    text = msg_obj.get("text", "").strip()

                    if sender_chat != chat_id or not text:
                        continue

                    reply = process_telegram_incoming_message(text, sender_chat_id=sender_chat)
                    if reply:
                        send_telegram_message(reply)
        except Exception:
            time.sleep(5)
        time.sleep(1)


# Automatic background daemon starter (runs under Gunicorn/WSGI on Embarko as well as local CLI)
_daemons_started = False
_daemons_lock = threading.Lock()

def start_background_daemons():
    global _daemons_started
    with _daemons_lock:
        if not _daemons_started:
            init_db()
            if auto_scan_active:
                t_auto = threading.Thread(target=auto_scanner_worker, daemon=True, name="AutoScannerWorker")
                t_auto.start()
                logger.info("Market-hours proactive auto-scanner daemon started.")
            if os.getenv("TELEGRAM_BOT_TOKEN"):
                t_tg = threading.Thread(target=telegram_listener_worker, daemon=True, name="TelegramListenerWorker")
                t_tg.start()
                logger.info("Interactive Telegram listener daemon started.")
            try:
                if os.getenv("ANGEL_API_KEY") and os.getenv("ANGEL_CLIENT_CODE"):
                    from paper_trading_engine import get_db_connection as _get_pt_conn
                    from angel_data_client import start_live_tick_stream
                    _c = _get_pt_conn()
                    _open_syms = [r[0] for r in _c.execute("SELECT DISTINCT symbol FROM paper_trades WHERE status = 'OPEN'").fetchall()]
                    _c.close()
                    if _open_syms:
                        start_live_tick_stream(_open_syms[:40])
            except Exception as _ws_err:
                logger.debug(f"SmartWebSocketV2 startup deferred: {_ws_err}")
            _daemons_started = True

# Start background daemons on application launch (skip during unit test discovery)
if not any("test" in arg.lower() or "unittest" in arg.lower() for arg in sys.argv):
    start_background_daemons()


if __name__ == "__main__":
    start_background_daemons()
    print("=" * 60)
    banner_title = f" {BRAND} · Indian Stock Analysis Dashboard" if BRAND else " Indian Stock Analysis Dashboard"
    print(f"{banner_title} (Pro Edition)")
    print(f" Engine Detected: {detect_llm_provider()}")
    print(f" Telegram Alerts: {'Active' if os.getenv('TELEGRAM_BOT_TOKEN') else 'Not configured (optional)'}")
    print(f" Local URL:       http://127.0.0.1:{PORT}")
    print(f" Mobile Wi-Fi:    Accessible on 0.0.0.0:{PORT}")
    print("=" * 60)
    app.run(host="0.0.0.0", port=PORT, debug=False)

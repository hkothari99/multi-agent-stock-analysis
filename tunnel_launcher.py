"""
Tunnel Manager & Telegram Notifier.
Starts Cloudflare Quick Tunnel in the background, extracts the public HTTPS URL,
and immediately notifies Hardik on Telegram so he can open the dashboard from anywhere.
"""

import os
import re
import sys
import time
import json
import subprocess
import urllib.request
import logging

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("tunnel_launcher")

# Load environment variables from .env
env_path = os.path.join(os.path.dirname(__file__), ".env")
if os.path.exists(env_path):
    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ[k.strip()] = v.strip().strip("'\"")

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

CLOUDFLARED_PATH = r"C:\Program Files (x86)\cloudflared\cloudflared.exe"


def send_telegram_url(public_url: str):
    """Deliver the active dashboard URL to Hardik's Telegram."""
    if not BOT_TOKEN or not CHAT_ID:
        logger.warning("Telegram bot credentials not found in .env")
        return

    msg = (
        "🚀 <b>Hardik Stock Dashboard is LIVE!</b>\n\n"
        "Your private terminal is running and ready for you:\n\n"
        f"📱 <b>Mobile Link (Tap to open from anywhere):</b>\n"
        f"👉 {public_url}\n\n"
        "💡 <i>Tip: Tap the 3 dots in Chrome on your phone and select 'Add to Home screen' for 1-tap app access!</i>\n\n"
        "⏰ Automated NSE scanner is active (09:15–15:30 IST)."
    )

    api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = json.dumps({"chat_id": int(CHAT_ID), "text": msg, "parse_mode": "HTML"}).encode("utf-8")

    try:
        req = urllib.request.Request(api_url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("ok"):
                logger.info("Delivered active tunnel URL to Telegram successfully!")
            else:
                logger.error(f"Telegram response: {data}")
    except Exception as e:
        logger.error(f"Failed to notify Telegram: {e}")


def launch_and_monitor_tunnel():
    """Starts cloudflared and captures the trycloudflare.com URL."""
    if not os.path.exists(CLOUDFLARED_PATH):
        logger.error(f"cloudflared not found at {CLOUDFLARED_PATH}")
        return

    logger.info("Starting Cloudflare Tunnel...")
    cmd = [CLOUDFLARED_PATH, "tunnel", "--url", "http://127.0.0.1:5000"]

    # Start subprocess capturing stderr where cloudflared logs its URL
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
        encoding="utf-8",
        errors="replace"
    )

    url_found = None
    pattern = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")

    # Read output lines to find the URL
    start_time = time.time()
    while time.time() - start_time < 30:
        line = proc.stderr.readline()
        if not line:
            time.sleep(0.5)
            continue

        match = pattern.search(line)
        if match:
            url_found = match.group(0)
            logger.info(f"Captured Cloudflare URL: {url_found}")
            try:
                with open(os.path.join(os.path.dirname(__file__), "tunnel_url.txt"), "w", encoding="utf-8") as f:
                    f.write(url_found.strip())
            except Exception:
                pass
            send_telegram_url(url_found)
            break

    if not url_found:
        logger.error("Timed out waiting for Cloudflare URL.")

    # Keep process running
    proc.wait()


if __name__ == "__main__":
    launch_and_monitor_tunnel()

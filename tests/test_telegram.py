import os, urllib.request, json, sys

# Force UTF-8 output on Windows
sys.stdout.reconfigure(encoding='utf-8')

with open('.env') as f:
    for line in f:
        line = line.strip()
        if line and not line.startswith('#') and '=' in line:
            k, v = line.split('=', 1)
            os.environ[k.strip()] = v.strip()

token = os.environ.get('TELEGRAM_BOT_TOKEN', '').strip()
chat  = os.environ.get('TELEGRAM_CHAT_ID', '').strip()

def send(msg):
    url = f'https://api.telegram.org/bot{token}/sendMessage'
    payload = json.dumps({'chat_id': int(chat), 'text': msg, 'parse_mode': 'HTML'}).encode()
    req = urllib.request.Request(url, data=payload, headers={'Content-Type': 'application/json'}, method='POST')
    resp = urllib.request.urlopen(req, timeout=10)
    result = json.loads(resp.read())
    return result.get('ok'), result.get('result', {}).get('message_id')

ok, mid = send(
    "✅ <b>CONNECTION CONFIRMED!</b>\n\n"
    "Hardik, your stock alert bot is 100% live and working!\n\n"
    "⏰ <b>Auto-scan schedule:</b>\n"
    "Mon–Fri, 09:15 – 15:30 IST\n"
    "Every 15 minutes during market hours\n\n"
    "📲 You will receive BUY signals with:\n"
    "  • Entry price\n"
    "  • Stop Loss (SL)\n"
    "  • Target 1 (T1) and Target 2 (T2)\n"
    "  • Risk/Reward ratio\n"
    "  • Intraday + Swing + Long Term\n\n"
    "🔇 No action needed from you.\n"
    "Just wait for alerts during market hours.\n\n"
    "Good night! See you at 9:15 AM tomorrow. 🌙"
)
print(f"Sent: {ok}, Message ID: {mid}")

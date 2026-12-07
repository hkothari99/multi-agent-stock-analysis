#!/usr/bin/env bash
# ==============================================================================
# Hardik Quant Terminal — Oracle Cloud Always-Free VM One-Click Setup Script
# ==============================================================================
# Target OS: Ubuntu 22.04 LTS / 24.04 LTS (x86_64 or ARM64 Ampere A1)
# Features:
#   1. Zero localhost dependency: Runs 24/7 with laptop CLOSED.
#   2. Systemd self-healing daemon: Auto-restarts on reboot or network hiccups.
#   3. Native Angel One + Telegram + NSE Block Deals & Volume Spurt scanning.
# ==============================================================================

set -e

APP_DIR="/opt/hardik-quant-terminal"
SERVICE_NAME="quant-terminal"
USER_NAME="ubuntu"

echo "=========================================================="
echo " Starting Hardik Quant Terminal 24/7 Cloud Provisioning..."
echo "=========================================================="

# 1. Update OS packages
echo "[1/6] Updating system packages..."
sudo apt-get update -y && sudo apt-get upgrade -y
sudo apt-get install -y python3 python3-pip python3-venv git curl htop sqlite3 ufw

# 2. Setup project directory
echo "[2/6] Configuring application directory at ${APP_DIR}..."
sudo mkdir -p "${APP_DIR}"
sudo chown -R "${USER_NAME}:${USER_NAME}" "${APP_DIR}"

# If repo not yet cloned here, clone or copy
if [ ! -f "${APP_DIR}/app.py" ]; then
    echo "Cloning repository..."
    # If using git:
    # git clone <REPO_URL> "${APP_DIR}"
    echo "Please copy project files to ${APP_DIR} if not already present."
fi

cd "${APP_DIR}"

# 3. Virtual Environment & Dependencies
echo "[3/6] Setting up isolated Python virtual environment..."
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip setuptools wheel
if [ -f "requirements.txt" ]; then
    pip install -r requirements.txt
fi

# 4. Create persistent data directory for databases & cache
echo "[4/6] Creating persistent data directory..."
sudo mkdir -p /data
sudo chown -R "${USER_NAME}:${USER_NAME}" /data
sudo chmod -R 775 /data

# 5. Configure Systemd 24/7 Service
echo "[5/6] Registering systemd background daemon (/etc/systemd/system/${SERVICE_NAME}.service)..."
sudo bash -c "cat <<EOF > /etc/systemd/system/${SERVICE_NAME}.service
[Unit]
Description=Hardik Quant Terminal 24/7 Autonomous Scanner
After=network.target network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${USER_NAME}
WorkingDirectory=${APP_DIR}
Environment=\"NODE_ROLE=PRIMARY_ANGEL\"
Environment=\"DATA_DIR=/data\"
EnvironmentFile=-${APP_DIR}/.env
ExecStart=${APP_DIR}/venv/bin/python ${APP_DIR}/app.py
Restart=always
RestartSec=5
KillMode=process
LimitNOFILE=65536

# Security sandbox
ProtectSystem=full
ReadWritePaths=/data ${APP_DIR}

[Install]
WantedBy=multi-user.target
EOF"

sudo systemctl daemon-reload
sudo systemctl enable "${SERVICE_NAME}"
echo "Service ${SERVICE_NAME} enabled on boot."

# 6. Configure UFW Firewall (Allow HTTP/HTTPS & Webhook)
echo "[6/6] Configuring firewall..."
sudo ufw allow 22/tcp comment 'SSH'
sudo ufw allow 5000/tcp comment 'Quant Dashboard'
sudo ufw allow 80/tcp comment 'HTTP'
sudo ufw allow 443/tcp comment 'HTTPS'
sudo ufw --force enable || true

echo "=========================================================="
echo " PROVISIONING COMPLETE!"
echo " Next Steps:"
echo " 1. Populate ${APP_DIR}/.env with your Angel One & Telegram keys:"
echo "    ANGEL_API_KEY=..."
echo "    ANGEL_CLIENT_CODE=..."
echo "    ANGEL_PIN=..."
echo "    ANGEL_TOTP_KEY=..."
echo "    TELEGRAM_BOT_TOKEN=..."
echo "    TELEGRAM_CHAT_ID=..."
echo "    DASHBOARD_ACCESS_KEY=your_strong_dashboard_key"
echo ""
echo " 2. Start the 24/7 terminal service:"
echo "    sudo systemctl restart ${SERVICE_NAME}"
echo "    sudo systemctl status ${SERVICE_NAME}"
echo ""
echo " 3. Check live logs anytime:"
echo "    journalctl -u ${SERVICE_NAME} -f"
echo "=========================================================="

@echo off
:: ============================================================
:: Hardik Stock Analysis Dashboard — 1-Click Launcher
:: Starts Flask Server + Cloudflare Tunnel + Auto-Telegram Link
:: ============================================================

title Hardik Stock Terminal Launcher

cd /d "%~dp0"

echo.
echo ============================================================
echo   HARDIK STOCK ANALYSIS DASHBOARD
echo   Starting local server & Cloudflare mobile tunnel...
echo ============================================================
echo.

:: 1. Launch Cloudflare Tunnel in background (auto-pings your Telegram!)
start "" /b python tunnel_launcher.py

:: 2. Launch Browser after 3 seconds
start "" /b cmd /c "timeout /t 3 /nobreak >nul && start http://localhost:5000"

:: 3. Run Flask App in this window
python app.py

pause

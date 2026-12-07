# NSE Quant Terminal & Multi-Agent Telegram Stock Assistant

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](requirements.txt)
[![Strategies](https://img.shields.io/badge/Quant%20Strategies-57%20Active-blue)](strategies/)
[![NSE Universe](https://img.shields.io/badge/NSE%20Universe-2%2C677%20Equities-6f42c1)](universe_expanded.json)
[![Live Cloud](https://img.shields.io/badge/Cloud-Live%2024%2F7-brightgreen)](https://hardik-quant-terminal.embarko.app)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

An automated Indian equity (NSE) research, institutional flow tracker, and paper-trading assistant that runs 24/7 in the cloud and delivers filtered, risk-checked alerts straight to Telegram—without needing a laptop turned on.

> **Live Cloud Deployment:** [https://hardik-quant-terminal.embarko.app](https://hardik-quant-terminal.embarko.app)

---

## Project Overview

- **Problem:** Retail Indian stock traders spend 2–3 hours daily checking 2,600+ NSE charts, FII/DII flows, `>= ₹10 Cr` block/bulk deals, and volume spurts across scattered websites—leading to missed breakouts or impulsive entries without structured risk checks.
- **Solution:** I built a 24/7 cloud-hosted automation platform that screens 2,677 NSE stocks across 57 technical/quantitative setups, ingests live and previous-day NSE institutional deals (`>= ₹10 Cr`) and volume gainers, runs a multi-agent Bull vs. Bear evaluation, and sends high-conviction BUY/exit alerts plus interactive commands (`/deals`, `/gainers`, `report <SYMBOL>`, `undo`, `reset circuit`) on Telegram—enforced by read-only broker access and a 3-loss circuit-breaker kill switch requiring manual reset.
- **Tech Stack:** Python, Flask, SQLite (WAL + FTS5) with Turso libSQL HTTP sync, Pandas, NumPy, Angel One SmartAPI, NSE live/snapshot APIs, `yfinance`, Telegram Bot API, Multi-Agent LLM Debate (Claude/OpenAI with deterministic rule fallback), and scheduled cloud crons (`embarko.json` / Ubuntu systemd).
- **My Contribution:** Designed the 7-layer modular backend, implemented the 57-strategy scanner, NSE large-deal & volume-gainer scraper (`nse_market_feed.py`), multi-agent Bull/Bear/Risk-Veto pipeline, SQLite/Telegram forward paper-trading ledger with post-tax math, and cloud cron deployment.
- **Impact:** Automated institutional deal ingestion (filtering live block deals and 125+ previous-day large deals) and multi-strategy evaluation across 2,677 stocks every few minutes, replacing ~2–3 hours/day of manual screening while remaining covered by automated unit and integration tests.

---

## Key Features

### 1. NSE Institutional Flow & Volume Intelligence
- **Live & Previous-Day Large Deals (`nse_market_feed.py`):** Pulls today's live NSE block deals (`/api/block-deal`) and previous session EOD block/bulk deals (`/api/snapshot-capital-market-largedeal`), filtering exclusively for institutional transactions `>= ₹10 Crore`.
- **Volume Spurts (`>= 2x` Weekly Avg):** Tracks unusual equity volume expansion (`/api/live-analysis-volume-gainers`) and automatically prioritizes those tickers inside the Stage-1 scanner universe.
- **FII/DII & Market Breadth (`fii_dii_tracker.py`, `market_breadth.py`, `sector_rotation.py`):** Summarizes FII/DII net cash activity, NSE advance/decline breadth, and 20-day Mansfield Relative Strength across 12 NSE sectoral indices, injecting context into the 09:15 IST morning bell on Telegram.

### 2. Multi-Agent Debate & Arbitration Pipeline (`agents/`, `tradingagents_graph.py`, `llm.py`)
Before any alert is sent, every shortlisted stock goes through a structured role-separated pipeline so a single bullish indicator cannot push a bad trade:

| Agent / Stage | Module | Role & What It Does |
| :--- | :--- | :--- |
| **Scout / Universe Screener** | `data_sources.py`, `nse_market_feed.py` | Scans **2,677 NSE equities** plus live/previous-day `>= ₹10 Cr` block/bulk deals and `>= 2x` volume spurts into candidate bundles. |
| **Analyst Team (4 Specialists)** | `tradingagents_graph.py`, `llm.py` | **Fundamental** (valuation, ROCE, broker targets), **Technical** (trend, 8/20/50/200 MA, RVOL, 52W range), **Sentiment** (SEBI insider filings, retail vs. smart money), and **News** (macro catalysts & sector tailwinds). |
| **Bull Agent** | `agents/specialists.py`, `tradingagents_graph.py` | Scores upside momentum, volume expansion, breakout strength, and positive catalysts across multi-round debate. |
| **Bear Agent** | `agents/specialists.py`, `tradingagents_graph.py` | Argues the counter-case: overhead resistance, weak participation, breakdown risk, and negative news headwinds. |
| **Chief Judge / Fund Manager** | `agents/judge.py`, `llm.py`, `tradingagents_graph.py` | Arbitrates Bull vs. Bear net score, runs **anti-hallucination grounding verification** (`verify_grounding` rejects untraced numbers), checks Bayesian FTS5 memory edge, and computes Entry, SL, T1/T2, and post-tax net return. |
| **Trader Agent** | `tradingagents_graph.py`, `risk/sizing.py` | Sizes the position and validates risk/reward (`>= 2:1`) and Indian Finance Act 2024 statutory costs (20% STCG + DP/brokerage friction). |
| **Tri-Profile Risk Team & Risk Officer** | `risk/officer.py`, `risk_engine.py`, `tradingagents_graph.py` | Conservative, Neutral, and Aggressive risk evaluators paired with an **Independent Risk Officer holding unilateral veto power** over earnings blackouts, circuit bands, sector concentration caps, and high cost-friction trades. |
| **Messenger Agent** | `app.py`, `telegram_alerts.py` | Delivers high-conviction (`>= 8/10`) BUY/exit alerts to Telegram with anti-noise cooldowns and handles `/deals`, `/gainers`, and `report <SYMBOL>`. |

- **57 Quantitative Strategy Plugins (`strategies/`):** Runs alongside the debate pipeline, covering Minervini VCP, Weinstein Stage 2, Raschke Holy Grail & Turtle Soup, Wealth Star 10 EMA pullback, 52-week high breakouts, and SMC order blocks.
- **LLM + Deterministic Fallback (`llm.py`):** Supports Claude (`ANTHROPIC_API_KEY` / Claude CLI) and OpenAI (`OPENAI_API_KEY`), with a fast rule-based deterministic fallback (`LLM_PROVIDER=deterministic`) so scheduled scans never stall or incur runaway token costs.

### 3. Human-in-the-Loop Guardrails & Paper-Trade Ledger
- **Read-Only Broker Access (`angel_data_client.py`):** Authenticates with Angel One SmartAPI (auto-TOTP) purely for live OHLC quotes; order placement/modification/cancellation calls are blocked at client level so no unattended code can move real money.
- **Independent Risk Officer & Circuit Breaker (`risk_engine.py`, `signals_tracker.py`):** Enforces earnings blackouts, circuit-band proximity checks, sector concentration caps, and automatically halts scanning after 3 consecutive stop-loss hits until manually reset (`/reset circuit`).
- **Forward Paper Trading (`paper_trading_engine.py`):** Logs paper positions, tracks live targets/stop-losses during NSE hours, trails stops on Target 1 hit, and reports realized/unrealized P&L on the dashboard and daily EOD Telegram digest.

### 4. 24/7 Cloud Automation & Telegram Control
- **Zero-Laptop Operation:** Runs continuously via Embarko HTTP cron schedules (`*/5 9-15 * * 1-5` for market-hour scans and `35 15 * * 1-5` for EOD close audit in `embarko.json`) or on an Ubuntu VPS (`deploy_oracle_vps.sh`).
- **Cluster Coordination (`core/cluster_coordination.py`):** Coordinates single-leader scanning across local and cloud nodes so duplicate Telegram alerts are prevented.
- **Interactive Telegram Commands:**
  - `/deals` — Today's live NSE block deals + previous-day `>= ₹10 Cr` institutional BUY deals
  - `/gainers` — Live NSE equities showing `>= 2x` weekly volume spurts
  - `report <SYMBOL>` — On-demand multi-agent analysis for any NSE stock
  - `status` / `performance` / `weekly` — Portfolio summary, win-rate, and P&L audit
  - `undo` / `reset circuit` — Revert the last manual log or re-arm the circuit breaker

---

## Architecture

```
+-----------------------------------------------------------------------+
|  Interfaces: Web Dashboard (dashboard.html + SSE)  |  Telegram Bot    |
+-----------------------------------+-----------------------------------+
                                    |
+-----------------------------------v-----------------------------------+
|  Flask App & Security Gate (app.py)                                   |
|  - Constant-time access key / CRON_SECRET auth                        |
|  - Cloud cron endpoints (/api/cron/scan, /api/cron/monitor)           |
|  - Cluster leader lease & daily bell deduplication                    |
+-----------------------------------+-----------------------------------+
                                    |
       +----------------------------+----------------------------+
       v                            v                            v
+--------------+           +------------------+        +----------------+
| Market Data  |           | Quant & Agents   |        | Risk & Storage |
| - Angel One  |           | - 57 Strategies  |        | - Risk Veto    |
| - NSE Deals  |           | - Bull vs Bear   |        | - Circuit Brk  |
| - FII / DII  |           | - Bayesian Mem   |        | - SQLite WAL / |
| - yfinance   |           |   (FTS5 recall)  |        |   Turso HTTP   |
+--------------+           +------------------+        +----------------+
```

---

## Quick Start (Local Development)

### 1. Clone and install dependencies
```bash
git clone https://github.com/hkothari99/multi-agent-stock-analysis.git
cd multi-agent-stock-analysis
python -m venv .venv
source .venv/bin/activate   # On Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Configure environment variables
Copy `.env.example` to `.env` and fill in your own keys:
```bash
cp .env.example .env
```
Core variables:
- `DASHBOARD_ACCESS_KEY` — Protects admin/API endpoints
- `TELEGRAM_BOT_TOKEN` & `TELEGRAM_CHAT_ID` — Enables live Telegram alerts and bot commands
- `ANGELONE_API_KEY`, `ANGELONE_CLIENT_ID`, `ANGELONE_PIN`, `ANGELONE_TOTP_SECRET` — Optional read-only Angel One live quotes (falls back cleanly to `yfinance` if omitted)
- `TURSO_DATABASE_URL` & `TURSO_AUTH_TOKEN` — Optional remote libSQL sync (uses local SQLite WAL by default)

### 3. Run locally
```bash
python app.py
```
Open `http://127.0.0.1:5000` in your browser, or query `/health`, `/api/market/block_deals`, and `/api/market/volume_gainers`.

---

## Verification & Tests

Run the core integration, cloud scanner, database parity, paper trading, and NSE deal test suites:

```bash
python -m unittest \
  tests/test_nse_institutional_deals.py \
  tests/test_cloud_autonomous_scanner.py \
  tests/test_portable_turso_db.py \
  tests/test_paper_trading.py \
  tests/test_system.py -v
```

Additional module suites under `tests/` cover TradingAgents graph propagation (`tests/test_tradingagents_suite.py`), market regime filters, sector rotation, FII/breadth, and strategy variants (`test_swing_v3_strategies.py`, `test_swing_v4_strategies.py`, `test_v5_new_strategies.py`).

---

## Repository Layout

| Path | Purpose |
| :--- | :--- |
| `app.py` | Flask server, security gates, Telegram listener/webhook, cron routes, market bells |
| `nse_market_feed.py` | NSE live block deals (`>= ₹10 Cr`), previous-day snapshot deals, and volume gainers |
| `data_sources.py` | Multi-source OHLC ingestion, validation, and candidate universe filtering |
| `angel_data_client.py` | Read-only Angel One SmartAPI client with TOTP auto-refresh and order veto |
| `strategies/` | 57 modular quantitative strategy plugins and `StrategyRegistry` |
| `tradingagents_graph.py` | Multi-agent Analyst -> Debate -> Trader -> Risk -> Fund Manager state pipeline |
| `risk_engine.py`, `risk/` | Earnings blackout, circuit band, sector cap, and statutory cost hurdle checks |
| `signals_tracker.py` | Signal persistence, reflection logs, backup, and 3-loss circuit breaker |
| `paper_trading_engine.py` | Forward paper-trade simulator with trailing stop management |
| `core/` | Cluster leader coordination (`cluster_coordination.py`) and Turso/SQLite adapter |
| `deploy_oracle_vps.sh`, `embarko.json`, `Dockerfile` | Cloud deployment configs for Embarko and Ubuntu VPS (systemd) |
| `tests/` | Automated unit and integration test suites |

---

## Disclaimer

This software is built for educational and quantitative research purposes only and is not SEBI-registered investment advice. Automated market scans and paper-trading simulations do not guarantee future performance. Always verify risk parameters independently before committing real capital.

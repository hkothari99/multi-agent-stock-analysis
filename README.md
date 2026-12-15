# NSE Quant Terminal & Multi-Agent Telegram Stock Assistant

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](requirements.txt)
[![Strategies](https://img.shields.io/badge/Quant%20Strategies-57%20Active-blue)](strategies/registry.py)
[![Agents](https://img.shields.io/badge/Multi--Agent%20Pipeline-9%20Roles-0ea5e9)](tradingagents_graph.py)
[![Data Spine](https://img.shields.io/badge/Primary%20Feed-Angel%20One%20SmartAPI%20%2B%20WS-orange)](angel_data_client.py)
[![Tests](https://img.shields.io/badge/Unit%20Tests-238%20Passing-22c55e)](tests/)
[![Live Cloud](https://img.shields.io/badge/Cloud-Live%2024%2F7-brightgreen)](https://hardik-quant-terminal.embarko.app)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

An automated Indian equity (NSE) research terminal, institutional flow tracker, and forward paper-trading engine powered by **Angel One SmartAPI (`SmartWebSocketV2`)**, **57 quantitative strategy plugins**, and a **9-role Multi-Agent Arbitration Pipeline**—running 24/7 in the cloud with Telegram alerts and read-only broker isolation.

> **Live Cloud Terminal:** [https://hardik-quant-terminal.embarko.app](https://hardik-quant-terminal.embarko.app) · **Paper Trial:** [/paper_trades](https://hardik-quant-terminal.embarko.app/paper_trades) · **Market-Lab 24 Suite:** [/market_lab_backtest](https://hardik-quant-terminal.embarko.app/market_lab_backtest?format=html)

---

## Visual Architecture & Codebase Atlas

> Standalone interactive HTML artifacts are also included in [`docs/visuals/`](docs/visuals/) ([`system-architecture.html`](docs/visuals/system-architecture.html), [`project-overview.html`](docs/visuals/project-overview.html)). Download and open them locally in any browser for interactive node zoom, focus lenses, step-by-step walkthroughs, and clickable source links.

### 1. System Architecture & Trust Boundaries
![System Architecture & Trust Boundaries](docs/visuals/system-architecture.png)

### 2. Whole-Repo Code Analysis Atlas (`202` Files · `389` Dependencies · `1,117` Functions)
![Code Analysis Radial Dependency Atlas](docs/visuals/code-analysis-atlas.png)

### 3. One-Page Project Explainer Snapshot
![Interactive Project Explainer Overview](docs/visuals/project-overview.png)

---

## Problem, Solution & Measurable Impact

- **Problem:** Retail Indian stock traders spend 2–3 hours daily checking charts, FII/DII flows, `>= ₹10 Cr` NSE block/bulk deals, and sectoral momentum across fragmented portals—leading to missed setups or undisciplined entries.
- **Solution:** I built a 24/7 cloud-hosted automation platform combining an **Angel One SmartAPI + `SmartWebSocketV2`** data spine (`angel_data_client.py`), official NSE institutional deal/volume/option-chain ingestion, **Screener.in** fundamentals, **57 quantitative strategies**, a **9-role multi-agent debate & risk-veto pipeline**, and a closed-loop forward paper-trading engine with **50% `T1` partial scale-out** and **FTS5 Bayesian memory**—controlled via web dashboard (`62` Flask routes) and interactive Telegram bot commands.
- **Tech Stack:** Python, Flask (`Gunicorn`), Angel One SmartAPI & `SmartWebSocketV2`, NSE Official APIs, Screener.in, SQLite (`WAL` + `FTS5`) + Turso libSQL HTTP (`Hrana v2`), Pandas, NumPy, Lightweight Charts, Docker, Embarko cloud cron schedules, and Multi-Agent LLM Debate (Claude / OpenAI with deterministic fallback).
- **My Contribution:** Architected the end-to-end 9-role pipeline (including `SectorMomentumAgent`, numeric grounding verifier, and unilateral Risk Officer), built the read-only Angel One SmartAPI/WebSocket client, 57-strategy registry, Finance Act 2024 after-tax backtesting engines (`backtest_engine.py`, `market_lab_engine.py`, `vector_grid_optimizer.py`), distributed cluster leader leases, and automated test suites.
- **Impact:** Screens expanded multi-cap NSE equities (`2,677` stocks when `universe_expanded.json` is built) across `57` quantitative setups continuously during market hours with `0` real-order risk, `58%` modular convergence around the zero-trust Angel One spine (`42/72` modules), and `238` passing unit tests across `25` test modules.

---

## Multi-Agent Pipeline (`9` Roles)

```mermaid
flowchart LR
    Feed["Angel One + NSE + Screener"] --> Sector["1. Sector Momentum Agent"]
    Sector --> Scout["2. Universe Scout & 57 Strategies"]
    Scout --> Analysts["3. 4-Specialist Analysts"]
    Analysts --> Debate["4. Bull vs Bear Debate"]
    Debate --> Judge["5. Chief Judge + Grounding Check"]
    FTS["Bayesian FTS5 Memory"] -.-> Judge
    Judge --> Trader["6. Trader Sizing & 2:1 R:R"]
    Trader --> Risk["7. Tri-Profile Risk + 9-Filter Veto"]
    Risk -->|Approved| Paper["8. Paper Engine (50% T1 Scale-Out)"]
    Risk -->|Approved| Bot["9. Telegram Messenger & Bells"]
    Paper -.-> FTS
```

| Stage / Agent | Module(s) | Core Responsibility |
| :--- | :--- | :--- |
| **1. Sector Momentum Agent** | `sector_momentum_agent.py`, `sector_rotation.py` | Evaluates live NSE `/api/allIndices` breadth & 20-day Mansfield Relative Strength to tag `LEADING`/`IMPROVING` vs `LAGGING` sectors upstream. |
| **2. Universe Scout** | `universe_manager.py`, `data_sources.py`, `nse_market_feed.py` | Combines multi-cap NSE tickers (`universe_expanded.json`), `>= ₹10 Cr` NSE block/large deals, and `>= 2x` volume gainers via Angel One OHLCV + Screener fundamentals. |
| **3. Analyst Team (4 Specialists)** | `tradingagents_graph.py`, `llm.py` | **Fundamental** (P/E, ROCE, cash flow), **Technical** (8/20/50/200 MA, VWAP/ORB, RVOL), **Sentiment** (SEBI insider filings, retail vs smart money), and **News** catalysts. |
| **4. Bull & Bear Researchers** | `llm.py`, `tradingagents_graph.py` | Multi-round adversarial pitch & rebuttal weighing breakout momentum against overhead resistance and macro headwinds. |
| **5. Chief Judge + Grounding** | `scoring.py`, `llm.py` | Arbitrates consensus verdict and runs [`verify_grounding`](scoring.py#L42) so LLM-cited figures must match the raw evidence bundle. |
| **6. Trader Agent** | `scoring.py`, `risk_engine.py` | Formulates entry zone, Stop-Loss, `T1`/`T2`, `>= 1:2` risk/reward, and statutory Finance Act 2024 taxes (`20%` STCG Swing / `30%` Intraday + `₹14.75` DP fee). |
| **7. Tri-Profile Risk & Officer** | `risk_engine.py`, `pre_trade_discipline_gate.py` | Enforces `9` risk checks (earnings blackouts, ASM/GSM surveillance, circuit bands, max `2` per sector, `35%` cost hurdle, VIX/crude regime, `3`-loss circuit breaker). |
| **8. Paper & Lifecycle Engine** | `paper_trading_engine.py`, `trade_lifecycle.py` | Simulated forward ledger with `50%` partial profit booking at `T1` (recycling principal into `available_cash`), trailing SL cushion, and `FTS5` reflection logging. |
| **9. Messenger Agent** | `app.py`, `telegram_alerts.py` | Dispatches cluster-deduplicated Open (`09:15 IST`), Gap (`09:20 IST`), Hourly Pulse, and Closing (`15:25–15:45 IST`) bells + interactive Telegram commands. |

---

## Core Platform Capabilities

### Angel One Primary Spine & Read-Only Guardrails (`angel_data_client.py`)
- **Zero-Trust Order Veto:** `placeOrder`, `modifyOrder`, `cancelOrder`, `getHolding`, and `getPosition` explicitly raise hard exceptions so no unattended scan or agent can touch real brokerage funds.
- **Unified OHLCV & `SmartWebSocketV2`:** `fetch_ohlcv_angel_first` serves historical daily/15m candles and real-time `_WS_LTP_CACHE` WebSocket ticks first, keeping `yfinance` strictly as a last-resort fallback.
- **Data Health Telemetry (`/api/data_health`):** Reports Angel authentication status, live WebSocket tick count (`ws_stream`), Yahoo independence %, and circuit-breaker state (`circuit_breaker_tripped`).

### Quantitative Suites & Institutional Validation
- **57 Quantitative Strategy Plugins (`strategies/registry.py`):** Includes Minervini VCP, Weinstein Stage 2, Raschke Holy Grail & Turtle Soup, Wealth Star 10 EMA, CANSLIM, Tori Trades Trendlines, MTF Swing ScanX, Triple RSI, and 23 Market-Lab swing setups.
- **Walk-Forward & Vectorized Backtesting (`backtest_engine.py`, `market_lab_engine.py`, `vector_grid_optimizer.py`):** Models realistic delivery STT (`0.20%`), DP fees (`₹14.75` inclusive of GST), STCG/speculative taxes, stateful `SuperTrend(10,3)`, and non-lookahead next-bar `ORB` fills.
- **Alpha Radar & Live Options Pulse (`alpha_radar.py`):** Combines Angel 1Y daily swings with live NSE Option Chain Put-Call Ratio (`PCR`) and `Max Pain` strike calculation.
- **Cluster Coordination (`core/cluster_coordination.py`, `core/db_adapter.py`):** Shares state via local SQLite `WAL` or Turso Cloud `Hrana v2` HTTP with thread-local sessions and leader leases (`PRIMARY_ANGEL` preempting `CLOUD_STANDBY`).

### Interactive Telegram Commands
- `/scan` or `picks` — Runs an on-demand Angel One + 57-strategy screen
- `/deals` — Live NSE block deals + previous-day `>= ₹10 Cr` institutional deals
- `/gainers` — Live NSE volume spurts (`>= 2x` weekly average)
- `report <SYMBOL>` — Live 9-agent analysis & Entry/SL/Target levels for any stock
- `/paper`, `my trades`, `weekly`, `status` — Live 30-day paper ledger & win-rate summary
- `bought <SYM> <PRICE>` / `sold <SYM> <PRICE>` / `undo` / `reset circuit` — Personal trade tracking & kill-switch reset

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
```bash
cp .env.example .env
```
Key environment variables (never commit `.env`):
- `DASHBOARD_ACCESS_KEY` — Protects admin endpoints, `/config`, and `/vector_grid`
- `ANGEL_API_KEY`, `ANGEL_CLIENT_CODE`, `ANGEL_PIN`, `ANGEL_TOTP_KEY`, `ANGEL_READ_ONLY_ENFORCED=true` — Read-only Angel One SmartAPI & `SmartWebSocketV2` credentials
- `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TELEGRAM_WEBHOOK_SECRET` — Telegram bot notifications & webhook verification
- `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN` — Optional remote Turso libSQL sync (`signals.db` local WAL used by default)
- `CRON_SECRET` — Bearer token for cloud cron endpoints (`/api/cron/scan`, `/api/cron/monitor`)

### 3. Run locally
```bash
python main.py
# Or with Gunicorn (single worker + 8 threads):
gunicorn -w 1 -k gthread --threads 8 --timeout 120 -b 0.0.0.0:5000 app:app
```
Open `http://127.0.0.1:5000` for the main dashboard, `/paper_trades` for the 30-day paper ledger, or `/market_lab_backtest?format=html` for the 24-strategy backtest lab.

---

## Verification & Tests

Run the full automated unit test suite (`25` modules, `238` passing unit tests—excluding network-only integration scripts `test_telegram.py`, `test_live_12.py`, and `test_comprehensive_audit.py`):

```powershell
# PowerShell: run all 25 unit test modules
$mods = Get-ChildItem tests\test_*.py | Where-Object { $_.Name -notin @('test_telegram.py','test_live_12.py','test_comprehensive_audit.py') } | ForEach-Object { 'tests.' + $_.BaseName }
python -m unittest $mods
```

```bash
# POSIX / Bash: run targeted core regression modules
python -m unittest \
  tests.test_wave_upgrades \
  tests.test_angel_primary_upgrade \
  tests.test_sector_momentum_agent \
  tests.test_nse_institutional_deals \
  tests.test_cloud_autonomous_scanner \
  tests.test_portable_turso_db \
  tests.test_paper_trading \
  tests.test_system
```

---

## Repository Layout

| Path | Responsibility |
| :--- | :--- |
| `app.py`, `main.py`, `dashboard.html` | Flask server (`62` routes), security gates, SSE updates, Telegram webhook, market bells |
| `angel_data_client.py`, `scrip_master.py` | Read-only Angel One SmartAPI (`58%` module centrality), `SmartWebSocketV2`, auto-TOTP |
| `nse_market_feed.py`, `data_sources.py` | Official NSE block deals/volume gainers/option chain, Screener fundamentals, news RSS |
| `sector_momentum_agent.py`, `sector_gate.py` | Upstream Sector Radar agent & Mansfield RS sector gate |
| `strategies/`, `scoring.py`, `llm.py`, `tradingagents_graph.py` | `57` strategy plugins, Bull/Bear/Judge debate, numeric grounding verifier |
| `risk_engine.py`, `pre_trade_discipline_gate.py` | `9`-filter risk officer veto, `35%` cost hurdle, `1:2` min R:R, `3`-loss circuit breaker |
| `paper_trading_engine.py`, `trade_lifecycle.py`, `signals_tracker.py` | Paper ledger (`50%` `T1` scale-out), exit reconciliation, WAL backups |
| `backtest_engine.py`, `market_lab_engine.py`, `vector_grid_optimizer.py` | Finance Act 2024 walk-forward backtests, `24`-strategy lab, VectorBT grid sweeps |
| `memory/trading_memory.py`, `core/` | FTS5 trade memory, `TursoHttpConnection` DB adapter, cluster leader lease, HMAC security |
| `docs/visuals/`, `tests/` | Curated architecture visuals, interactive explainers, and `25` unit test modules |

---

## Disclaimer

This software is built strictly for educational and quantitative research purposes and is not SEBI-registered investment advice. Automated scans, alerts, and paper-trading simulations do not guarantee future performance. Always verify risk parameters independently before committing real capital.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/visuals/hero-banner-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/visuals/hero-banner-light.svg">
    <img alt="Multi-Agent Indian Stock Analysis & Autonomous Quant Terminal" src="docs/visuals/hero-banner-light.svg" width="960">
  </picture>
</p>

<p align="center">
  <a href="requirements.txt"><img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+"></a>
  <a href="strategies/registry.py"><img src="https://img.shields.io/badge/Quant%20Strategies-57%20Active-0ea5e9?style=for-the-badge" alt="57 Quant Strategies"></a>
  <a href="tradingagents_graph.py"><img src="https://img.shields.io/badge/Agents-9%20Roles-8b5cf6?style=for-the-badge" alt="9 Agent Roles"></a>
  <a href="angel_data_client.py"><img src="https://img.shields.io/badge/Broker%20Mode-Read--Only%20Veto-10b981?style=for-the-badge" alt="Read-Only Veto"></a>
  <a href="tests/"><img src="https://img.shields.io/badge/Tests-238%20Passing-22c55e?style=for-the-badge" alt="238 Passing Tests"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-64748b?style=for-the-badge" alt="MIT License"></a>
</p>

<p align="center">
  <b>The autonomous NSE equity intelligence terminal: screen, debate, risk-veto, and forward-test — without risking real capital.</b>
</p>

<p align="center">
  Angel One SmartAPI + WebSocket. 57 quantitative setups. 9-role Bull vs. Bear arbitration. 24/7 Telegram alerts.
</p>

<p align="center">
  <a href="https://hardik-quant-terminal.embarko.app"><img src="docs/visuals/cta-live-terminal.svg" height="44" alt="Launch Live Terminal"></a>&nbsp;&nbsp;&nbsp;
  <a href="https://hardik-quant-terminal.embarko.app/market_lab_backtest?format=html"><img src="docs/visuals/cta-market-lab.svg" height="44" alt="Open Market-Lab 24 Suite"></a>
</p>

<p align="center">
  <a href="#live-workspace-preview">Live Previews</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#9-role-multi-agent-pipeline">Agent Pipeline</a> ·
  <a href="#quickstart">Quickstart</a> ·
  <a href="#verification--tests">Tests</a> ·
  <a href="https://hardik-quant-terminal.embarko.app/market_lab_backtest?format=html">Market-Lab 24</a>
</p>

---

Retail Indian equity traders spend 2–3 hours every day bouncing between NSE circulars, FII/DII sheets, block deal tables, sector indices, and chart scanners—still taking emotional trades without post-tax math. **Multi-Agent Stock Analysis** automates the full workflow: a zero-trust **Angel One SmartAPI (`SmartWebSocketV2`)** data spine screens NSE equities across **57 strategies**, passes live **NSE sectoral direction** into an adversarial **9-agent debate & risk-veto pipeline**, and manages a closed-loop **30-day paper ledger** with **50% `T1` profit scale-out** and **FTS5 Bayesian memory**—24/7 on Embarko Cloud and Telegram.

---

## Why This System Exists

| Stage | What Replaced 2–3 Hours of Manual Screening | Enforced Safety / Verification |
| :--- | :--- | :--- |
| **Data Spine** | `angel_data_client.py` serves `42/72` modules (`58%` centrality) via SmartAPI + `SmartWebSocketV2` (`yfinance` strictly last fallback) | Hard-coded exceptions veto `placeOrder`, `modifyOrder`, `cancelOrder`, `getHolding`, `getPosition` |
| **Institutional Flow** | `nse_market_feed.py` ingests `>= ₹10 Cr` block/bulk deals, `>= 2x` volume spurts, and live NSE Option Chain PCR / Max Pain | Separate cluster leader leases (`PRIMARY_ANGEL` vs `CLOUD_STANDBY`) prevent duplicate alerts |
| **9-Role Decision** | `SectorMomentumAgent` + 4 Analysts + Bull/Bear Debate + Chief Judge across **57 quantitative plugins** | Numeric grounding verifier rejects hallucinated LLM prices not backed by evidence |
| **Hard Risk Veto** | Independent Risk Officer enforces `9` filters, `35%` Finance Act 2024 cost-friction hurdle, and `1:2` min R:R | Automatic **3-loss circuit breaker** halts new scans until manual `/reset circuit` |
| **Paper Execution** | 30-day simulated ledger books **50% at `T1`** to recycle cash and trails stops with `+0.5%` friction shield | Isolated test DB (`SIGNALS_DB_PATH`) + atomic SQLite `.backup()` + `238` passing unit tests |

---

## Live Workspace Preview

### 1. Live Multi-Agent Command Terminal ([`hardik-quant-terminal.embarko.app`](https://hardik-quant-terminal.embarko.app))
![Live Quant Terminal Dashboard](docs/visuals/preview-terminal.png)

### 2. Multi-Agent Debate, Bayesian Recall & Tri-Profile Risk Arena
![Multi-Agent Debate & Risk Governance Arena](docs/visuals/preview-trading-agents.png)

### 3. VectorBT Parameter Robustness Grid & Half-Kelly Sizing (`/vector_grid`)
![VectorBT Robustness Sweeper](docs/visuals/preview-vector-grid.png)

### 4. Market-Lab 24-Strategy Quantitative Suite & Zero-Lookahead Backtester (`/market_lab_backtest`)
![Market-Lab Quantitative Swing Suite](docs/visuals/preview-market-lab.png)

---

## Architecture

<p align="center">
  <img src="docs/visuals/architecture-diagram.svg" alt="System Architecture & Trust Boundaries" width="100%">
</p>

> Want interactive node exploration, clickable source citations, and ERD diagrams? Open the standalone offline HTML viewers locally from [`docs/visuals/system-architecture.html`](docs/visuals/system-architecture.html) or [`docs/visuals/project-overview.html`](docs/visuals/project-overview.html).

---

## 9-Role Multi-Agent Pipeline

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

<details>
<summary><strong>Inspect all 9 agent roles, modules, and responsibilities</strong></summary>

| # | Agent / Stage | Module(s) | What It Owns |
| :-: | :--- | :--- | :--- |
| **1** | **Sector Momentum Agent** | `sector_momentum_agent.py`, `sector_rotation.py` | Evaluates live NSE `/api/allIndices` advance/decline breadth and 20-day Mansfield Relative Strength to tag `LEADING` vs `LAGGING` sectors upstream. |
| **2** | **Universe Scout** | `universe_manager.py`, `data_sources.py`, `nse_market_feed.py` | Merges multi-cap NSE equities (`universe_expanded.json`), `>= ₹10 Cr` block/bulk deals, and `>= 2x` volume spurts using Angel One OHLCV + Screener fundamentals. |
| **3** | **4-Specialist Analysts** | `tradingagents_graph.py`, `llm.py` | **Fundamental** (P/E, ROCE, cash flow), **Technical** (8/20/50/200 MA, VWAP/ORB, RVOL), **Sentiment** (SEBI insider filings), and **News** catalysts. |
| **4** | **Bull & Bear Debate** | `llm.py`, `tradingagents_graph.py` | Multi-round adversarial rebuttal pitting breakout catalysts against overhead supply and macro headwinds. |
| **5** | **Chief Judge + Grounding** | `scoring.py`, `llm.py` | Synthesizes consensus verdict, queries historical `FTS5` edge, and runs [`verify_grounding`](scoring.py#L42) against raw market data. |
| **6** | **Trader Agent** | `scoring.py`, `risk_engine.py` | Computes entry zone, Stop-Loss, `T1`/`T2`, `>= 1:2` risk/reward, and statutory Finance Act 2024 friction (`20%` STCG / `30%` Intraday + `₹14.75` DP fee). |
| **7** | **Tri-Profile Risk Officer** | `risk_engine.py`, `pre_trade_discipline_gate.py` | Enforces `9` hard filters (earnings blackouts, ASM/GSM surveillance, circuit bands, max `2` per sector, `35%` cost hurdle, VIX/crude regime, `3`-loss breaker). |
| **8** | **Paper & Lifecycle Engine** | `paper_trading_engine.py`, `trade_lifecycle.py` | Tracks simulated positions, books **50% partial exit at `T1`** to free principal into `available_cash`, and logs reflections to `trading_memory.db`. |
| **9** | **Telegram Messenger** | `app.py`, `telegram_alerts.py` | Dispatches cluster-deduplicated Open (`09:15 IST`), Gap (`09:20 IST`), Hourly Pulse, and Closing (`15:25–15:45 IST`) bells + bot commands. |

</details>

---

## Quickstart

### 1. Clone and install
```bash
git clone https://github.com/hkothari99/multi-agent-stock-analysis.git
cd multi-agent-stock-analysis
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Configure `.env`
```bash
cp .env.example .env
```

<details>
<summary><strong>Required & optional environment variables (zero-trust defaults)</strong></summary>

| Variable | Purpose |
| :--- | :--- |
| `ANGEL_API_KEY`, `ANGEL_CLIENT_CODE`, `ANGEL_PIN`, `ANGEL_TOTP_KEY` | Read-only Angel One SmartAPI + `SmartWebSocketV2` credentials (`ANGEL_READ_ONLY_ENFORCED=true`) |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TELEGRAM_WEBHOOK_SECRET` | Telegram bells, alerts, and authenticated webhook/command bot |
| `DASHBOARD_ACCESS_KEY` | Constant-time auth gate protecting admin routes, `/config`, and `/vector_grid` |
| `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN` | Optional remote Turso libSQL HTTP sync (local WAL `signals.db` used when omitted) |
| `CRON_SECRET` | Bearer token securing `/api/cron/scan` and `/api/cron/monitor` |
| `LLM_PROVIDER` | `deterministic` (default zero-cost), `anthropic`, `openai`, or `claude_code` |

</details>

### 3. Run the terminal
```bash
python main.py
# Or production WSGI (single worker + 8 threads):
gunicorn -w 1 -k gthread --threads 8 --timeout 120 -b 0.0.0.0:5000 app:app
```

Open `http://127.0.0.1:5000` (Dashboard), `/paper_trades` (30-Day Trial), `/market_lab_backtest?format=html` (24-Strategy Lab), or `/api/data_health` (Feed Telemetry).

---

## Telegram Bot Commands & HTTP Routes

| Interface | Key Endpoints / Commands | Purpose |
| :--- | :--- | :--- |
| **Telegram Bot** | `/scan`, `/deals`, `/gainers`, `report <SYM>`, `/xray`, `/validate`, `/theses` | Live 57-strategy screen, NSE deals/spurts, Risk X-Ray & Risk Parity, Monte Carlo edge, Thesis Alpha |
| **Telegram Portfolio** | `/paper`, `my trades`, `weekly`, `undo`, `reset circuit` | Live 30-day paper ledger, personal win rate, undo last entry, reset 3-loss kill switch |
| **Web & APIs** | `/`, `/paper_trades`, `/vector_grid`, `/risk_xray`, `/theses`, `/market_lab_backtest` | Live terminal, VectorBT sweeps, Portfolio Risk X-Ray + 5-strategy optimizer, Thesis vs NIFTY 50, Market-Lab 24 |

---

## Verification & Tests

Run the full automated unit test suite (**25 test modules, 238 passing tests** — excluding network-only integration scripts `test_telegram.py`, `test_live_12.py`, and `test_comprehensive_audit.py`):

```powershell
# PowerShell: full 25-module suite
$mods = Get-ChildItem tests\test_*.py | Where-Object { $_.Name -notin @('test_telegram.py','test_live_12.py','test_comprehensive_audit.py') } | ForEach-Object { 'tests.' + $_.BaseName }
python -m unittest $mods
```

```bash
# Core targeted verification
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

<details>
<summary><strong>Repository directory structure</strong></summary>

| Path | Responsibility |
| :--- | :--- |
| `app.py`, `main.py`, `dashboard.html` | Flask server (`62` routes), security gates, SSE stream, Telegram webhook, IST bells |
| `angel_data_client.py`, `scrip_master.py` | Read-only Angel One SmartAPI (`58%` module hub), `SmartWebSocketV2`, auto-TOTP |
| `nse_market_feed.py`, `data_sources.py` | Official NSE deals/gainers/option chain, Screener fundamentals, Google News RSS |
| `sector_momentum_agent.py`, `sector_gate.py` | Single-purpose Sector Radar agent & Mansfield RS sector gate |
| `strategies/`, `scoring.py`, `llm.py`, `tradingagents_graph.py` | `57` strategy plugins, Bull/Bear/Judge debate, numeric grounding verifier |
| `risk_engine.py`, `pre_trade_discipline_gate.py` | `9`-filter risk officer veto, `35%` cost hurdle, `1:2` R:R, `3`-loss circuit breaker |
| `paper_trading_engine.py`, `trade_lifecycle.py`, `signals_tracker.py` | Paper ledger (`50%` `T1` scale-out), exit reconciliation, SQLite WAL online backups |
| `backtest_engine.py`, `market_lab_engine.py`, `vector_grid_optimizer.py` | Finance Act 2024 walk-forward backtests, `24`-strategy lab, VectorBT grid sweeps |
| `portfolio_risk_xray.py`, `quant_validation.py` | Euler Risk X-Ray, 5-strategy optimizer (Risk Parity/Max Div), Monte Carlo, Bootstrap CI, Cost stress, AST timing check |
| `india_quant_factors.py`, `thesis_tracker.py`, `vibe_quant_views.py` | 6 academic NSE quant factors, T+1/circuit delivery rules, NIFTY 100 sync, Investment Thesis vs NIFTY 50 ledger |
| `openbar_chart_suite.py` | VPVR (`POC`/`VAH`/`VAL`), Anchored VWAP (`±1σ`), Heikin Ashi / Renko, LinReg (`R²`), RSI Div, Pine v6 export & Desktop bridge |
| `memory/trading_memory.py`, `core/` | FTS5 Bayesian memory, `TursoHttpConnection`, cluster leader lease, HMAC security |
| `docs/visuals/`, `tests/` | Razor-sharp SVG banners/architecture, 2x Retina previews, standalone HTML viewers, `25` test modules |

</details>

---

## Disclaimer

Built strictly for quantitative research and educational simulation — **not** SEBI-registered investment advice. Broker order execution calls are blocked at the client layer (`angel_data_client.py`). Always evaluate risk parameters independently before trading real capital.

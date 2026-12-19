"""
Flask Views & REST APIs for Vibe-Trading Indian Quant Capabilities:
  - /risk_xray & /api/risk_xray       (Portfolio Risk X-Ray & 5-Strategy Optimizer)
  - /api/quant_validation             (Monte Carlo, Bootstrap CI, Walk-Forward, Cost Sensitivity)
  - /api/quant_factors                (6 Academic NSE Quant Factors + Alpha Score)
  - /api/nifty100_roster              (Official NSE NIFTY 100 CSV sync + Industry tags)
  - /theses & /api/theses             (Investment Thesis Ledger vs NIFTY 50 Benchmark)
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from flask import jsonify, make_response, render_template_string, request

logger = logging.getLogger("vibe_quant_views")


RISK_XRAY_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Portfolio Risk X-Ray & Quant Validation · {{ brand or 'NSE Quant Terminal' }}</title>
  <style>
    :root {
      --bg: #090d16;
      --surface: #0f1623;
      --surface-2: #162033;
      --border: #22304a;
      --text: #e2e8f0;
      --muted: #8b9bb4;
      --green: #10b981;
      --red: #f43f5e;
      --amber: #f59e0b;
      --cyan: #2dd4bf;
      --indigo: #818cf8;
      --mono: 'JetBrains Mono', 'Fira Code', ui-monospace, SFMono-Regular, monospace;
      --sans: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { background: var(--bg); color: var(--text); font-family: var(--sans); padding: 20px; line-height: 1.5; }
    .container { max-width: 1360px; margin: 0 auto; }
    .topbar { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 18px; padding-bottom: 14px; border-bottom: 1px solid var(--border); }
    .brand { font-size: 20px; font-weight: 800; letter-spacing: -0.02em; display: flex; align-items: center; gap: 10px; }
    .badge { font-size: 11px; padding: 3px 9px; border-radius: 999px; font-weight: 700; border: 1px solid rgba(45, 212, 191, 0.4); background: rgba(20, 184, 166, 0.14); color: var(--cyan); }
    .nav-links { display: flex; gap: 8px; flex-wrap: wrap; }
    .nav-links a { text-decoration: none; font-size: 12px; font-weight: 700; padding: 6px 12px; border-radius: 6px; border: 1px solid var(--border); background: var(--surface); color: var(--text); }
    .nav-links a.active { border-color: rgba(45, 212, 191, 0.5); color: var(--cyan); background: rgba(20, 184, 166, 0.14); }
    .controls { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 14px; margin-bottom: 18px; }
    .controls input, .controls select { background: var(--bg); color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 8px 11px; font-size: 13px; }
    .controls input[name="symbols"] { min-width: 290px; flex: 1; font-family: var(--mono); }
    .btn { cursor: pointer; border: none; border-radius: 6px; padding: 8px 14px; font-size: 12.5px; font-weight: 700; transition: opacity .15s; }
    .btn:hover { opacity: 0.9; }
    button:focus-visible, a:focus-visible, input:focus-visible, select:focus-visible { outline: 2px solid #38bdf8; outline-offset: 2px; }
    .btn-primary { background: var(--cyan); color: #042f2e; }
    .btn-secondary { background: var(--surface-2); color: var(--text); border: 1px solid var(--border); }
    .kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(185px, 1fr)); gap: 12px; margin-bottom: 18px; }
    .kpi { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 14px; }
    .kpi-label { font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--muted); font-weight: 700; }
    .kpi-val { font-size: 22px; font-weight: 800; font-family: var(--mono); margin-top: 4px; }
    .kpi-sub { font-size: 11.5px; color: var(--muted); margin-top: 2px; }
    .panel-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(460px, 1fr)); gap: 16px; margin-bottom: 18px; }
    .card { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 16px; overflow-x: auto; }
    .card h2 { font-size: 14.5px; font-weight: 800; margin-bottom: 4px; display: flex; justify-content: space-between; align-items: center; }
    .card-sub { font-size: 12px; color: var(--muted); margin-bottom: 12px; }
    table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
    th { text-align: left; color: var(--muted); font-weight: 700; font-size: 11px; text-transform: uppercase; padding: 8px 6px; border-bottom: 1px solid var(--border); }
    td { padding: 8px 6px; border-bottom: 1px solid rgba(34, 48, 74, 0.5); font-family: var(--mono); font-size: 12px; }
    td.text { font-family: var(--sans); }
    .bar-wrap { width: 100%; background: var(--bg); border-radius: 999px; height: 8px; overflow: hidden; margin-top: 4px; }
    .bar-fill { height: 100%; border-radius: 999px; background: linear-gradient(90deg, var(--indigo), var(--cyan)); }
    .pos { color: var(--green); }
    .neg { color: var(--red); }
    .amb { color: var(--amber); }
    .tabs { display: flex; gap: 8px; margin-bottom: 14px; flex-wrap: wrap; }
    .tab-btn { background: var(--surface); color: var(--muted); border: 1px solid var(--border); padding: 7px 14px; border-radius: 6px; font-size: 12.5px; font-weight: 700; cursor: pointer; }
    .tab-btn.active { background: rgba(129, 140, 248, 0.16); color: var(--indigo); border-color: rgba(129, 140, 248, 0.5); }
    .tab-pane { display: none; }
    .tab-pane.active { display: block; }
    .loading { color: var(--muted); font-size: 13px; padding: 16px 0; }
    @media (max-width: 600px) { .panel-grid { grid-template-columns: 1fr; } }
  </style>
</head>
<body>
<div class="container">
  <div class="topbar">
    <div class="brand">
      <span>Portfolio Risk X-Ray & Quant Validation</span>
      <span class="badge">NSE INDIA ENGINE</span>
    </div>
    <div class="nav-links">
      <a href="/">Terminal</a>
      <a href="/paper_trades">Paper Trial</a>
      <a href="/vector_grid">VectorBT Grid</a>
      <a href="/risk_xray" class="active">Risk X-Ray</a>
      <a href="/theses">Thesis Ledger</a>
    </div>
  </div>

  <form class="controls" id="xray-form" onsubmit="event.preventDefault(); runXray();">
    <input name="symbols" id="inp-symbols" value="{{ symbols_q }}" placeholder="Leave blank for LIVE Open Paper Portfolio, or enter e.g. RELIANCE,TCS,INFY,MCX,DIXON" />
    <input name="capital" id="inp-capital" type="number" step="1000" value="{{ capital_q }}" style="width: 130px;" title="Total INR Capital" />
    <select id="inp-days">
      <option value="180">6M History</option>
      <option value="365" selected>1Y History</option>
      <option value="730">2Y History</option>
    </select>
    <button type="submit" class="btn btn-primary">Run Risk X-Ray</button>
    <button type="button" class="btn btn-secondary" onclick="document.getElementById('inp-symbols').value=''; runXray();">Use Open Paper Trades</button>
  </form>

  <div class="tabs">
    <button class="tab-btn active" onclick="switchTab('xray', this)">Risk X-Ray & Optimizers</button>
    <button class="tab-btn" onclick="switchTab('validation', this); loadValidation();">Monte Carlo & Cost Stress</button>
    <button class="tab-btn" onclick="switchTab('factors', this); loadFactors();">Academic Quant Factors</button>
  </div>

  <div id="pane-xray" class="tab-pane active">
    <div class="kpi-grid" id="xray-kpis"><div class="loading">Loading NSE Risk X-Ray...</div></div>
    <div class="panel-grid">
      <div class="card">
        <h2>Euler Volatility Risk Contribution <span id="xray-source-tag" class="badge">--</span></h2>
        <div class="card-sub">Marginal risk share per holding vs actual capital weight (sums to 100%).</div>
        <div id="xray-rc-table"></div>
      </div>
      <div class="card">
        <h2>5-Strategy Allocation Optimizer <span class="badge">RBI 7.0% Rf</span></h2>
        <div class="card-sub">Compares Equal Weight, Inverse Vol, Risk Parity (ERC), Max Diversification, and Max Sharpe.</div>
        <div id="xray-opt-table"></div>
      </div>
    </div>
    <div class="panel-grid">
      <div class="card">
        <h2>Risk Parity Rebalance Plan (INR)</h2>
        <div class="card-sub">Exact rupee shift needed to equalize marginal volatility across holdings.</div>
        <div id="xray-rebal-table"></div>
      </div>
      <div class="card">
        <h2>Observed Drawdown Episodes</h2>
        <div class="card-sub">Deepest historical peak-to-trough declines and recovery durations.</div>
        <div id="xray-dd-table"></div>
      </div>
    </div>
    <div class="card">
      <h2>Cross-Asset Return Correlation Matrix</h2>
      <div class="card-sub">Pairwise daily return correlations across overlapping NSE trading sessions.</div>
      <div id="xray-corr-table"></div>
    </div>
  </div>

  <div id="pane-validation" class="tab-pane">
    <div class="kpi-grid" id="val-kpis"><div class="loading">Click tab to run Monte Carlo & Indian Cost Stress...</div></div>
    <div class="panel-grid">
      <div class="card">
        <h2>Indian Statutory Cost Sensitivity Matrix</h2>
        <div class="card-sub">Finance Act 2024 STT (0.20%), STCG (20%), DP fee (₹14.75) stressed at 1x–3x + adverse slippage bps.</div>
        <div id="val-cost-table"></div>
      </div>
      <div class="card">
        <h2>Walk-Forward Sequential Consistency</h2>
        <div class="card-sub">Boundary-anchored chronological windows across realized equity.</div>
        <div id="val-wf-table"></div>
      </div>
    </div>
  </div>

  <div id="pane-factors" class="tab-pane">
    <div class="card" style="margin-bottom: 16px;">
      <h2>6-Factor Cross-Sectional Quant Alpha Ranker <span id="fac-meta" class="badge">NSE Universe</span></h2>
      <div class="card-sub">Adapted from Vibe-Trading Academic Zoo: 52W-High Proximity, Carhart 12M-1M, Betting-Against-Beta, Short-Term Reversal, Inverse Skew, Amihud Liquidity.</div>
      <div id="fac-table"><div class="loading">Click tab to score live NSE universe...</div></div>
    </div>
  </div>
</div>

<script>
const authKey = new URLSearchParams(window.location.search).get('key') || '';
const keyQS = authKey ? '&key=' + encodeURIComponent(authKey) : '';

function switchTab(name, btn) {
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
  document.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));
  if (btn) btn.classList.add('active');
  document.getElementById('pane-' + name).classList.add('active');
}

function pct(v, digits=2) { return (v === null || v === undefined) ? '—' : (v * 100).toFixed(digits) + '%'; }
function num(v, digits=2) { return (v === null || v === undefined) ? '—' : Number(v).toFixed(digits); }
function inr(v) { return (v === null || v === undefined) ? '—' : '₹' + Number(v).toLocaleString('en-IN', {maximumFractionDigits: 2}); }

async function runXray() {
  const syms = document.getElementById('inp-symbols').value.trim();
  const cap = document.getElementById('inp-capital').value || '100000';
  const days = document.getElementById('inp-days').value || '365';
  document.getElementById('xray-kpis').innerHTML = '<div class="loading">Computing Risk X-Ray from Angel One / NSE historical series...</div>';
  const url = `/api/risk_xray?symbols=${encodeURIComponent(syms)}&capital=${encodeURIComponent(cap)}&days=${days}${keyQS}`;
  const resp = await fetch(url);
  const d = await resp.json();
  if (d.status !== 'ok') {
    document.getElementById('xray-kpis').innerHTML = `<div class="kpi neg">${d.error || 'Error running Risk X-Ray'}</div>`;
    return;
  }
  document.getElementById('xray-source-tag').textContent = `${d.source_mode.replace(/_/g, ' ').toUpperCase()} · ${d.inputs.aligned_days}D`;

  const kpis = [
    ['Annualized Vol', pct(d.volatility.annualized_vol), `Downside Dev: ${pct(d.volatility.downside_deviation_annualized)}`],
    ['Historical VaR (95%)', pct(d.tail_risk.var_95), `CVaR (ES 95%): ${pct(d.tail_risk.expected_shortfall_95)}`],
    ['Max Drawdown', pct(d.drawdown.max_drawdown), `${d.drawdown.max_drawdown_start || ''} → ${d.drawdown.max_drawdown_trough || ''}`],
    ['Effective Bets (N_eff)', num(d.concentration.effective_n, 2), `HHI: ${num(d.concentration.hhi, 4)} · Top3: ${pct(d.concentration.top3_weight, 1)}`],
    ['Diversification Ratio', num(d.diversification.diversification_ratio, 2), `Avg |Corr|: ${num(d.correlation.avg_pairwise_abs, 2)}`],
    ['Beta vs NIFTY 50', num(d.correlation.beta_to_nifty, 2), `Equal-Wt Beta: ${num(d.correlation.beta_to_equal_weight, 2)}`],
  ];
  document.getElementById('xray-kpis').innerHTML = kpis.map(([l, v, s]) =>
    `<div class="kpi"><div class="kpi-label">${l}</div><div class="kpi-val">${v}</div><div class="kpi-sub">${s}</div></div>`
  ).join('');

  const assets = (d.risk_contributions && d.risk_contributions.assets) || [];
  document.getElementById('xray-rc-table').innerHTML = `<table><thead><tr><th>Symbol</th><th>Weight</th><th>Risk Share</th><th>Ann. Vol Contrib</th></tr></thead><tbody>` +
    assets.map(a => `<tr><td><b>${a.symbol}</b></td><td>${pct(a.weight, 1)}</td><td>${num(a.contribution_pct, 1)}%<div class="bar-wrap"><div class="bar-fill" style="width:${Math.max(0, Math.min(100, a.contribution_pct || 0))}%"></div></div></td><td>${pct(a.risk_contribution, 2)}</td></tr>`).join('') +
    `</tbody></table>`;

  const profs = (d.optimizers && d.optimizers.profiles) || {};
  document.getElementById('xray-opt-table').innerHTML = `<table><thead><tr><th>Strategy</th><th>Exp Return</th><th>Ann. Vol</th><th>Sharpe</th><th>Div Ratio</th></tr></thead><tbody>` +
    Object.entries(profs).map(([k, p]) => `<tr><td class="text"><b>${k.replace(/_/g, ' ').toUpperCase()}</b></td><td class="${(p.expected_annual_return_pct||0)>=0?'pos':'neg'}">${num(p.expected_annual_return_pct,1)}%</td><td>${num(p.annualized_vol_pct,1)}%</td><td><b>${num(p.sharpe_vs_rbi,2)}</b></td><td>${num(p.diversification_ratio,2)}</td></tr>`).join('') +
    `</tbody></table>`;

  const reb = (d.optimizers && d.optimizers.rebalance_to_risk_parity) || [];
  document.getElementById('xray-rebal-table').innerHTML = `<table><thead><tr><th>Symbol</th><th>Curr %</th><th>RP %</th><th>Target INR</th><th>Shift</th></tr></thead><tbody>` +
    reb.map(r => `<tr><td><b>${r.symbol}</b></td><td>${r.current_weight_pct}%</td><td><b>${r.risk_parity_weight_pct}%</b></td><td>${inr(r.target_inr)}</td><td class="${r.delta_inr>=0?'pos':'neg'}">${r.delta_inr>=0?'+':''}${inr(r.delta_inr)}</td></tr>`).join('') +
    `</tbody></table>`;

  const eps = (d.drawdown && d.drawdown.episodes && d.drawdown.episodes.items) || [];
  document.getElementById('xray-dd-table').innerHTML = eps.length
    ? `<table><thead><tr><th>Depth</th><th>Peak</th><th>Trough</th><th>Recovery</th><th>Bars</th></tr></thead><tbody>` +
      eps.map(e => `<tr><td class="neg"><b>${pct(e.depth, 2)}</b></td><td>${e.peak}</td><td>${e.trough}</td><td>${e.recovery || '<span class="amb">Ongoing</span>'}</td><td>${e.duration_bars}</td></tr>`).join('') + `</tbody></table>`
    : `<div class="card-sub">No significant drawdown episodes in window.</div>`;

  const mat = (d.correlation && d.correlation.matrix) || {};
  const symsList = Object.keys(mat);
  document.getElementById('xray-corr-table').innerHTML = `<table><thead><tr><th>Symbol</th>` + symsList.map(s => `<th>${s}</th>`).join('') + `</tr></thead><tbody>` +
    symsList.map(r => `<tr><td><b>${r}</b></td>` + symsList.map(c => {
      const v = mat[r][c];
      const cls = v === null ? '' : (v > 0.65 && r !== c ? 'amb' : (v < 0.2 ? 'pos' : ''));
      return `<td class="${cls}">${num(v, 2)}</td>`;
    }).join('') + `</tr>`).join('') + `</tbody></table>`;
}

let valLoaded = false;
async function loadValidation() {
  if (valLoaded) return;
  document.getElementById('val-kpis').innerHTML = '<div class="loading">Running 500x Monte Carlo permutations & Bootstrap Sharpe CI on closed paper trades...</div>';
  const resp = await fetch(`/api/quant_validation${authKey ? '?key=' + encodeURIComponent(authKey) : ''}`);
  const d = await resp.json();
  if (d.status !== 'ok') {
    document.getElementById('val-kpis').innerHTML = `<div class="kpi amb">${d.message || d.error || 'Need closed paper trades first.'}</div>`;
    return;
  }
  valLoaded = true;
  const mc = d.monte_carlo || {};
  const bs = d.bootstrap_sharpe || {};
  const cs = d.cost_sensitivity || {};
  const wf = d.walk_forward_consistency || {};
  const kpis = [
    ['Closed Paper Trades', d.closed_trades_count, `Net PnL: ${inr(d.total_net_pnl_inr)}`],
    ['Monte Carlo Sharpe p-val', mc.p_value_sharpe ?? '—', `Actual Sharpe: ${mc.actual_sharpe ?? '—'} (5%-95%: ${mc.simulated_sharpe_p5}..${mc.simulated_sharpe_p95})`],
    ['Bootstrap 95% Sharpe CI', `[${bs.ci_lower ?? '—'}, ${bs.ci_upper ?? '—'}]`, `P(Sharpe > 0): ${pct(bs.prob_positive, 1)}`],
    ['Walk-Forward Consistency', pct(wf.consistency_rate, 1), `${wf.profitable_windows || 0}/${wf.n_windows || 0} windows profitable`],
    ['Cost Break-Even', cs.breakeven_estimate || '—', `Base statutory + slippage stress`],
  ];
  document.getElementById('val-kpis').innerHTML = kpis.map(([l, v, s]) =>
    `<div class="kpi"><div class="kpi-label">${l}</div><div class="kpi-val" style="font-size:18px;">${v}</div><div class="kpi-sub">${s}</div></div>`
  ).join('');

  const scen = (cs.scenarios || []).slice(0, 12);
  document.getElementById('val-cost-table').innerHTML = `<table><thead><tr><th>Fee Mult</th><th>Extra Slip</th><th>Net PnL</th><th>Win %</th><th>Expectancy</th></tr></thead><tbody>` +
    scen.map(s => `<tr><td>${s.fee_multiplier}x</td><td>+${s.extra_slippage_bps} bps</td><td class="${s.profitable?'pos':'neg'}">${inr(s.total_net_pnl_inr)}</td><td>${s.win_rate_pct}%</td><td class="${(s.expectancy_pct||0)>=0?'pos':'neg'}">${s.expectancy_pct}%</td></tr>`).join('') +
    `</tbody></table>`;

  const wins = wf.windows || [];
  document.getElementById('val-wf-table').innerHTML = wins.length
    ? `<table><thead><tr><th>Win</th><th>Period</th><th>Return %</th><th>Sharpe</th><th>Max DD</th></tr></thead><tbody>` +
      wins.map(w => `<tr><td>#${w.window}</td><td>${w.start} → ${w.end}</td><td class="${(w.return_pct||0)>=0?'pos':'neg'}">${w.return_pct}%</td><td>${w.sharpe}</td><td class="neg">${w.max_dd_pct}%</td></tr>`).join('') + `</tbody></table>`
    : `<div class="card-sub">${wf.error || 'Insufficient window points.'}</div>`;
}

let facLoaded = false;
async function loadFactors() {
  if (facLoaded) return;
  document.getElementById('fac-table').innerHTML = '<div class="loading">Fetching Angel One / NSE OHLCV panels & computing 6 Academic Quant Factors...</div>';
  const syms = document.getElementById('inp-symbols').value.trim();
  const resp = await fetch(`/api/quant_factors?symbols=${encodeURIComponent(syms)}${keyQS}`);
  const d = await resp.json();
  if (d.status !== 'ok') {
    document.getElementById('fac-table').innerHTML = `<div class="kpi neg">${d.error || 'Factor load failed'}</div>`;
    return;
  }
  facLoaded = true;
  document.getElementById('fac-meta').textContent = `${d.universe_count} Stocks · ${d.lookback_bars} Bars`;
  document.getElementById('fac-table').innerHTML = `<table><thead><tr><th>Rank</th><th>Symbol</th><th>Close</th><th>Alpha Score</th><th>Profile</th><th>52W High Z</th><th>Carhart Mom Z</th><th>BAB Z</th><th>21D Rev Z</th><th>Turnover Cr</th></tr></thead><tbody>` +
    d.rankings.map(r => `<tr><td><b>#${r.rank}</b></td><td><b>${r.symbol}</b></td><td>${inr(r.last_close)}</td><td><b class="${r.alpha_score>=60?'pos':(r.alpha_score<=40?'neg':'')}">${r.alpha_score}</b></td><td class="text">${r.profile}</td><td>${num(r.factors.high52w_z,2)}</td><td>${num(r.factors.carhart_mom_z,2)}</td><td>${num(r.factors.bab_z,2)}</td><td>${num(r.factors.strev_z,2)}</td><td>${num(r.raw_metrics.avg_turnover_cr,1)}</td></tr>`).join('') +
    `</tbody></table>`;
}

runXray();
</script>
</body>
</html>
"""


THESES_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Investment Thesis Ledger vs NIFTY 50 · {{ brand or 'NSE Quant Terminal' }}</title>
  <style>
    :root {
      --bg: #090d16; --surface: #0f1623; --border: #22304a; --text: #e2e8f0;
      --muted: #8b9bb4; --green: #10b981; --red: #f43f5e; --amber: #f59e0b; --cyan: #2dd4bf;
      --mono: 'JetBrains Mono', ui-monospace, monospace;
      --sans: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { background: var(--bg); color: var(--text); font-family: var(--sans); padding: 20px; line-height: 1.5; }
    .container { max-width: 1320px; margin: 0 auto; }
    .topbar { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 18px; padding-bottom: 14px; border-bottom: 1px solid var(--border); }
    .nav-links { display: flex; gap: 8px; flex-wrap: wrap; }
    .nav-links a { text-decoration: none; font-size: 12px; font-weight: 700; padding: 6px 12px; border-radius: 6px; border: 1px solid var(--border); background: var(--surface); color: var(--text); }
    .nav-links a.active { border-color: rgba(244, 63, 94, 0.5); color: #fb7185; background: rgba(244, 63, 94, 0.14); }
    .kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; margin-bottom: 18px; }
    .kpi { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 14px; }
    .kpi-label { font-size: 11px; text-transform: uppercase; color: var(--muted); font-weight: 700; }
    .kpi-val { font-size: 22px; font-weight: 800; font-family: var(--mono); margin-top: 4px; }
    .card { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 16px; margin-bottom: 18px; overflow-x: auto; }
    .form-row { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
    .form-row input, .form-row select { background: var(--bg); color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 8px 10px; font-size: 12.5px; }
    .btn { cursor: pointer; border: none; border-radius: 6px; padding: 8px 14px; font-size: 12.5px; font-weight: 700; }
    .btn-primary { background: var(--cyan); color: #042f2e; }
    .btn-sec { background: #1e293b; color: var(--text); border: 1px solid var(--border); }
    table { width: 100%; border-collapse: collapse; font-size: 12.5px; margin-top: 10px; }
    th { text-align: left; color: var(--muted); font-size: 11px; text-transform: uppercase; padding: 8px 6px; border-bottom: 1px solid var(--border); }
    td { padding: 9px 6px; border-bottom: 1px solid rgba(34, 48, 74, 0.5); font-family: var(--mono); font-size: 12px; }
    td.text { font-family: var(--sans); }
    .pos { color: var(--green); } .neg { color: var(--red); } .amb { color: var(--amber); }
  </style>
</head>
<body>
<div class="container">
  <div class="topbar">
    <div style="font-size: 20px; font-weight: 800;">Investment Thesis Ledger vs NIFTY 50</div>
    <div class="nav-links">
      <a href="/">Terminal</a>
      <a href="/paper_trades">Paper Trial</a>
      <a href="/risk_xray">Risk X-Ray</a>
      <a href="/theses" class="active">Thesis Ledger</a>
    </div>
  </div>

  <div class="kpi-grid" id="th-kpis"></div>

  <div class="card">
    <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;">
      <b>Record Verified Investment Thesis (Market-Fetched Entry + NIFTY Benchmark)</b>
      <button class="btn btn-sec" onclick="evalAll()">Evaluate All vs Live NSE</button>
    </div>
    <form class="form-row" onsubmit="event.preventDefault(); createThesis();">
      <input id="f-sym" placeholder="NSE Symbol (e.g. MCX)" required style="width: 140px; text-transform: uppercase;">
      <select id="f-dec"><option value="BUY">BUY</option><option value="WATCH">WATCH</option><option value="AVOID">AVOID</option></select>
      <input id="f-sl" type="number" step="0.05" placeholder="Stop Loss ₹" style="width: 120px;">
      <input id="f-t1" type="number" step="0.05" placeholder="Target 1 ₹" style="width: 120px;">
      <input id="f-sum" placeholder="Core Bull/Bear Thesis" required style="flex: 2; min-width: 220px;">
      <input id="f-inv" placeholder="Invalidation Trigger (e.g. Close < SL)" required style="flex: 1.5; min-width: 180px;">
      <button type="submit" class="btn btn-primary">Record Thesis</button>
    </form>
  </div>

  <div class="card">
    <b>Tracked Investment Theses & Excess Alpha Audit</b>
    <div id="th-table">Loading theses...</div>
  </div>
</div>

<script>
const authKey = new URLSearchParams(window.location.search).get('key') || '';
const keyQS = authKey ? '?key=' + encodeURIComponent(authKey) : '';
function inr(v) { return (v === null || v === undefined) ? '—' : '₹' + Number(v).toLocaleString('en-IN', {maximumFractionDigits: 2}); }

async function loadTheses() {
  const resp = await fetch('/api/theses' + keyQS);
  const d = await resp.json();
  const s = d.summary || {};
  document.getElementById('th-kpis').innerHTML = [
    ['Total Theses', s.total_theses || 0, `Active: ${s.active_count || 0}`],
    ['NIFTY Beat Rate', (s.beat_rate_pct || 0) + '%', `${s.beating_nifty_count || 0} beating NIFTY 50`],
    ['Avg Excess Alpha', ((s.avg_excess_alpha_pct || 0) >= 0 ? '+' : '') + (s.avg_excess_alpha_pct || 0) + '%', 'vs NIFTY 50 entry'],
    ['Targets / Invalidated', `${s.targets_met_count || 0} / ${s.invalidated_count || 0}`, 'Automated rule triggers'],
  ].map(([l, v, sub]) => `<div class="kpi"><div class="kpi-label">${l}</div><div class="kpi-val">${v}</div><div style="font-size:11.5px;color:var(--muted)">${sub}</div></div>`).join('');

  const items = d.theses || [];
  document.getElementById('th-table').innerHTML = items.length
    ? `<table><thead><tr><th>Symbol</th><th>Call</th><th>Entry ₹</th><th>Live ₹</th><th>Stock %</th><th>NIFTY %</th><th>Alpha %</th><th>Status</th><th>Thesis / Invalidation</th></tr></thead><tbody>` +
      items.map(t => `<tr><td><b>${t.symbol}</b></td><td>${t.decision} (${t.confidence}/10)</td><td>${inr(t.entry_price)}</td><td>${inr(t.last_price)}</td><td class="${t.stock_return_pct>=0?'pos':'neg'}">${t.stock_return_pct>=0?'+':''}${t.stock_return_pct}%</td><td>${t.nifty_return_pct>=0?'+':''}${t.nifty_return_pct}%</td><td class="${t.excess_alpha_pct>=0?'pos':'neg'}"><b>${t.excess_alpha_pct>=0?'+':''}${t.excess_alpha_pct}%</b></td><td>${t.status}${t.stale?' (STALE)':''}</td><td class="text"><b>${t.thesis_summary}</b><br><span style="color:var(--muted);font-size:11px;">Invalidate: ${t.invalidation_trigger}</span></td></tr>`).join('') + `</tbody></table>`
    : `<div style="color:var(--muted);margin-top:10px;">No investment theses recorded yet. Run TradingAgents Debate or record one above.</div>`;
}

async function createThesis() {
  const payload = {
    symbol: document.getElementById('f-sym').value.trim(),
    decision: document.getElementById('f-dec').value,
    stop_loss: parseFloat(document.getElementById('f-sl').value) || null,
    target_1: parseFloat(document.getElementById('f-t1').value) || null,
    thesis_summary: document.getElementById('f-sum').value.trim(),
    invalidation_trigger: document.getElementById('f-inv').value.trim(),
    source_agent: 'ManualTerminal'
  };
  await fetch('/api/theses' + keyQS, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)});
  loadTheses();
}

async function evalAll() {
  await fetch('/api/theses/evaluate' + keyQS, {method: 'POST'});
  loadTheses();
}

loadTheses();
</script>
</body>
</html>
"""


def register_vibe_quant_routes(
    app,
    *,
    check_auth: Callable[[Any], bool],
    login_gate_html: str,
    brand: str,
    access_key: str,
) -> None:
    """Attach Vibe-Trading Indian Quant routes to Flask app cleanly."""

    _READONLY_GET_PATHS = {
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

    def _auth_or_401():
        if request.method == "GET" and request.path in _READONLY_GET_PATHS:
            return None
        if check_auth(request):
            return None
        if request.path.startswith("/api/") or request.args.get("format") == "json":
            return jsonify({"error": "Unauthorized", "message": "Provide valid ?key=..."}), 401
        return render_template_string(login_gate_html, brand=brand, next_url=request.full_path)

    @app.route("/risk_xray", methods=["GET"])
    @app.route("/api/risk_xray", methods=["GET", "POST"])
    def risk_xray_route():
        denied = _auth_or_401()
        if denied is not None:
            return denied

        if request.path == "/risk_xray" and request.args.get("format") != "json":
            resp = make_response(render_template_string(
                RISK_XRAY_HTML,
                brand=brand,
                symbols_q=request.args.get("symbols", ""),
                capital_q=request.args.get("capital", "100000"),
            ))
            if request.args.get("key") == access_key:
                resp.set_cookie("quant_access_key", access_key, max_age=30 * 86400, httponly=True)
            return resp

        from portfolio_risk_xray import analyze_live_portfolio_or_basket

        body = request.get_json(silent=True) or {}
        raw_syms = body.get("symbols") or request.args.get("symbols", "").strip()
        raw_weights = body.get("weights")
        days = int(body.get("days") or request.args.get("days") or 365)
        cap_raw = body.get("capital") or request.args.get("capital")
        cap = float(cap_raw) if cap_raw else None

        if isinstance(raw_weights, dict) and raw_weights:
            target = raw_weights
        elif isinstance(raw_syms, list):
            target = raw_syms
        elif isinstance(raw_syms, str) and raw_syms:
            target = [s.strip() for s in raw_syms.split(",") if s.strip()]
        else:
            target = None

        try:
            res = analyze_live_portfolio_or_basket(target, days=max(60, min(1500, days)), total_capital_inr=cap)
            status_code = 200 if res.get("status") == "ok" else 400
            return jsonify(res), status_code
        except Exception as exc:
            logger.error(f"Risk X-Ray endpoint error: {exc}")
            return jsonify({"status": "error", "error": str(exc)}), 500

    @app.route("/api/quant_validation", methods=["GET", "POST"])
    def quant_validation_route():
        denied = _auth_or_401()
        if denied is not None:
            return denied

        from quant_validation import (
            bootstrap_sharpe_ci,
            cost_sensitivity_analysis,
            monte_carlo_test,
            validate_paper_portfolio_edge,
        )

        body = request.get_json(silent=True) or {}
        cap = float(body.get("capital") or request.args.get("capital") or 100000.0)
        trade_pnls = body.get("trade_pnls")
        trades = body.get("trades")

        if isinstance(trade_pnls, list) and len(trade_pnls) >= 3:
            rets = [float(p) / max(cap, 1.0) for p in trade_pnls]
            out = {
                "status": "ok",
                "monte_carlo": monte_carlo_test(trade_pnls, initial_capital=cap, n_simulations=500),
                "bootstrap_sharpe": bootstrap_sharpe_ci(rets, is_equity=False, n_bootstrap=500) if len(rets) >= 5 else {"error": "need >= 5 trades"},
            }
            if isinstance(trades, list) and trades:
                out["cost_sensitivity"] = cost_sensitivity_analysis(trades, initial_capital=cap)
            return jsonify(out)

        return jsonify(validate_paper_portfolio_edge(initial_capital=cap))

    @app.route("/api/quant_factors", methods=["GET", "POST"])
    def quant_factors_route():
        denied = _auth_or_401()
        if denied is not None:
            return denied

        from india_quant_factors import scan_live_nse_quant_factors

        body = request.get_json(silent=True) or {}
        raw_syms = body.get("symbols") or request.args.get("symbols", "").strip()
        if isinstance(raw_syms, str) and raw_syms:
            syms = [s.strip() for s in raw_syms.split(",") if s.strip()]
        elif isinstance(raw_syms, list) and raw_syms:
            syms = raw_syms
        else:
            syms = None

        res = scan_live_nse_quant_factors(symbols=syms)
        return jsonify(res), (200 if res.get("status") == "ok" else 400)

    @app.route("/api/nifty100_roster", methods=["GET"])
    def nifty100_roster_route():
        denied = _auth_or_401()
        if denied is not None:
            return denied

        from india_quant_factors import sync_nifty100_roster
        return jsonify(sync_nifty100_roster())

    @app.route("/theses", methods=["GET"])
    @app.route("/api/theses", methods=["GET", "POST"])
    def theses_route():
        denied = _auth_or_401()
        if denied is not None:
            return denied

        from thesis_tracker import list_theses, record_investment_thesis

        if request.path == "/theses" and request.args.get("format") != "json":
            resp = make_response(render_template_string(THESES_HTML, brand=brand))
            if request.args.get("key") == access_key:
                resp.set_cookie("quant_access_key", access_key, max_age=30 * 86400, httponly=True)
            return resp

        if request.method == "POST":
            body = request.get_json(silent=True) or {}
            try:
                res = record_investment_thesis(
                    symbol=body.get("symbol", ""),
                    thesis_summary=body.get("thesis_summary", ""),
                    invalidation_trigger=body.get("invalidation_trigger", ""),
                    decision=body.get("decision", "BUY"),
                    confidence=int(body.get("confidence") or 8),
                    source_agent=body.get("source_agent", "Terminal"),
                    sector_name=body.get("sector_name", ""),
                    entry_price=body.get("entry_price"),
                    stop_loss=body.get("stop_loss"),
                    target_1=body.get("target_1"),
                    nifty_entry_price=body.get("nifty_entry_price"),
                )
                return jsonify(res), 201
            except Exception as exc:
                return jsonify({"status": "error", "error": str(exc)}), 400

        return jsonify(list_theses())

    @app.route("/api/theses/evaluate", methods=["POST", "GET"])
    def evaluate_theses_route():
        denied = _auth_or_401()
        if denied is not None:
            return denied

        from thesis_tracker import evaluate_all_theses, list_theses
        stats = evaluate_all_theses()
        res = list_theses()
        res["evaluation_stats"] = stats
        return jsonify(res)

    @app.route("/api/theses/close/<int:thesis_id>", methods=["POST"])
    def close_thesis_route(thesis_id: int):
        denied = _auth_or_401()
        if denied is not None:
            return denied

        from thesis_tracker import close_thesis
        body = request.get_json(silent=True) or {}
        ok = close_thesis(thesis_id, reason=body.get("reason", "Closed via API"))
        return jsonify({"ok": ok, "id": thesis_id}), (200 if ok else 404)

    @app.route("/api/ma_backtest", methods=["GET", "POST"])
    def ma_backtest_route():
        denied = _auth_or_401()
        if denied is not None:
            return denied

        try:
            from quant_validation import backtest_ma_crossover_vs_buyhold
            body = request.get_json(silent=True) or {}
            symbol = str(body.get("symbol") or request.args.get("symbol") or "NIFTYBEES.NS").strip()
            fast = int(body.get("fast") or request.args.get("fast") or 20)
            slow = int(body.get("slow") or request.args.get("slow") or 50)
            start_date = str(body.get("start") or request.args.get("start") or "2024-01-01")
            end_date = str(body.get("end") or request.args.get("end") or "2024-12-31")
            cost_bps = float(body.get("cost_bps") or request.args.get("cost_bps") or 20.0)
            res = backtest_ma_crossover_vs_buyhold(symbol, fast=fast, slow=slow, start_date=start_date, end_date=end_date, cost_bps=cost_bps)
            return jsonify(res), (200 if res.get("status") == "ok" else 400)
        except Exception as exc:
            logger.error(f"MA backtest error: {exc}")
            return jsonify({"status": "error", "error": str(exc)}), 500

    @app.route("/api/alpha_bench", methods=["GET", "POST"])
    def alpha_bench_route():
        denied = _auth_or_401()
        if denied is not None:
            return denied

        try:
            from india_quant_factors import bench_indian_alpha_zoo
            body = request.get_json(silent=True) or {}
            start_date = str(body.get("start") or request.args.get("start") or "2022-01-01")
            end_date = str(body.get("end") or request.args.get("end") or "2025-12-31")
            horizon = int(body.get("horizon") or request.args.get("horizon") or 5)
            top_n = int(body.get("top") or request.args.get("top") or 20)
            max_symbols = min(50, max(6, int(body.get("max_symbols") or request.args.get("max_symbols") or 20)))
            res = bench_indian_alpha_zoo(start_date=start_date, end_date=end_date, forward_horizon=horizon, top_n=top_n, max_symbols=max_symbols)
            return jsonify(res), (200 if res.get("status") == "ok" else 400)
        except Exception as exc:
            logger.error(f"Alpha bench error: {exc}")
            return jsonify({"status": "error", "error": str(exc)}), 500

    @app.route("/api/chart_compare", methods=["GET"])
    def chart_compare_route():
        denied = _auth_or_401()
        if denied is not None:
            return denied

        try:
            from openbar_chart_suite import compare_multi_symbols_pct
            raw_syms = request.args.get("symbols", "MCX,RELIANCE,^NSEI").strip()
            days = max(30, min(730, int(request.args.get("days") or 185)))
            syms = [s.strip() for s in raw_syms.split(",") if s.strip()]
            res = compare_multi_symbols_pct(syms, days=days)
            return jsonify(res), (200 if res.get("status") == "ok" else 400)
        except Exception as exc:
            return jsonify({"status": "error", "error": str(exc)}), 500

    @app.route("/api/pine_export", methods=["GET"])
    def pine_export_route():
        denied = _auth_or_401()
        if denied is not None:
            return denied

        from openbar_chart_suite import generate_pine_script
        strategy_key = request.args.get("strategy", "minervini_vcp")
        symbol = request.args.get("symbol", "MCX")
        res = generate_pine_script(strategy_key=strategy_key, symbol=symbol)
        if request.args.get("download") == "1":
            resp = make_response(res["code"])
            resp.headers["Content-Type"] = "text/plain; charset=utf-8"
            resp.headers["Content-Disposition"] = f'attachment; filename="{res["filename"]}"'
            return resp
        return jsonify({"status": "ok", **res})

    @app.route("/api/pine_export/sync_openbar", methods=["POST"])
    def pine_sync_openbar_route():
        denied = _auth_or_401()
        if denied is not None:
            return denied

        from openbar_chart_suite import sync_pine_scripts_to_openbar
        body = request.get_json(silent=True) or {}
        res = sync_pine_scripts_to_openbar(symbols=body.get("symbols"))
        return jsonify(res)

    @app.route("/api/openbar_bridge/status", methods=["GET"])
    def openbar_bridge_status_route():
        denied = _auth_or_401()
        if denied is not None:
            return denied

        from openbar_chart_suite import OpenBarBridgeClient
        return jsonify(OpenBarBridgeClient().get_state())

    @app.route("/api/openbar_bridge/push", methods=["POST"])
    def openbar_bridge_push_route():
        denied = _auth_or_401()
        if denied is not None:
            return denied

        from openbar_chart_suite import OpenBarBridgeClient
        body = request.get_json(silent=True) or {}
        sym = str(body.get("symbol") or "").strip()
        if not sym:
            return jsonify({"status": "error", "error": "symbol is required"}), 400
        res = OpenBarBridgeClient().push_trade_setup(
            sym,
            entry_price=body.get("entry_price"),
            stop_loss=body.get("stop_loss"),
            target_1=body.get("target_1"),
            target_2=body.get("target_2"),
            strategy=str(body.get("strategy") or "Quant Terminal"),
            interval=str(body.get("interval") or "1d"),
            add_alert=bool(body.get("add_alert", False)),
        )
        return jsonify(res)

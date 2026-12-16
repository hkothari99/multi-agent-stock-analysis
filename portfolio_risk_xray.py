"""
Portfolio Risk X-Ray & Quantitative Weight Optimizer for Indian Equities (NSE/BSE).
==================================================================================
Adapted cleanly from HKUDS/Vibe-Trading (`risk_xray.py`, `risk_xray_drawdowns.py`,
`backtest/optimizers/`) for pure NumPy/Pandas execution with zero extra binary dependencies.

Capabilities:
  1. Concentration & Exposure: HHI, Effective N, Top-1 / Top-3 concentration, Net/Gross.
  2. Volatility & Tail Risk: Annualized Vol, Downside Deviation, Non-parametric 95% & 99% VaR
     and Expected Shortfall (CVaR).
  3. Euler Volatility Risk Decomposition: Exact marginal contribution and % share of portfolio
     risk attributable to each NSE holding.
  4. Observed Drawdown Episodes: Depth, Peak Date, Trough Date, Recovery Date, Duration bars.
  5. Correlation & Benchmark Beta: Pairwise correlation matrix, Max Correlated Pair, Beta vs NIFTY 50.
  6. 4-Strategy Portfolio Weight Optimizer (Long-Only Simplex):
       - Equal Weight (1/N)
       - Inverse Volatility
       - Risk Parity / Equal Risk Contribution (ERC via cyclical coordinate descent)
       - Maximum Diversification Ratio (Choueifaty & Coignard projected solver)
       - Minimum Variance & Max-Sharpe Tangency (excess over 7.0% RBI 91-day T-bill rate)
"""

from __future__ import annotations

import logging
import math
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

logger = logging.getLogger("portfolio_risk_xray")

NSE_TRADING_DAYS_PER_YEAR = 250
RBI_RISK_FREE_ANNUAL = 0.07
MIN_HISTORY_DAYS = 30
VAR_LEVELS: Tuple[float, ...] = (0.95, 0.99)
_RECOVERY_RTOL = 1e-12
_EPISODE_LIMIT = 5


def _finite(value: Any) -> Optional[float]:
    """Return strictly finite float or None so JSON never emits NaN/Inf."""
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _bar_label(value: Any) -> str:
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d")
    return str(value)[:10]


def _normalize_weights(
    closes: pd.DataFrame, weights: Mapping[str, float]
) -> Tuple[Dict[str, float], List[str]]:
    """Validate and normalize portfolio weights against columns present in closes."""
    warnings: List[str] = []
    if not weights:
        raise ValueError("weights must name at least one symbol")

    unknown = [sym for sym in weights if sym not in closes.columns]
    if unknown:
        raise ValueError(f"weights reference symbols with no price data: {sorted(unknown)}")

    cleaned: Dict[str, float] = {}
    for sym, raw in weights.items():
        try:
            val = float(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"weight for {sym!r} is not numeric: {raw!r}") from exc
        if not math.isfinite(val):
            raise ValueError(f"weight for {sym!r} is not finite: {raw!r}")
        if abs(val) > 0:
            cleaned[sym] = val

    if not cleaned:
        raise ValueError("at least one holding must have non-zero weight")

    if any(v < 0 for v in cleaned.values()):
        gross = sum(abs(v) for v in cleaned.values())
        if abs(gross - 1.0) > 1e-6:
            warnings.append(f"long/short book preserved at gross exposure {gross:.4f}")
        return cleaned, warnings

    total = sum(cleaned.values())
    if total <= 0:
        raise ValueError("weights must sum to a positive value")
    if abs(total - 1.0) > 1e-6:
        warnings.append(f"weights summed to {total:.4f}; renormalized to 1.0")
        cleaned = {sym: v / total for sym, v in cleaned.items()}
    return cleaned, warnings


def _concentration(w: np.ndarray) -> Dict[str, Any]:
    gross = np.abs(w)
    total = float(gross.sum())
    if total > 0:
        gross = gross / total
    hhi = float(np.sum(gross ** 2))
    order = np.argsort(gross)[::-1]
    return {
        "hhi": _finite(hhi),
        "effective_n": _finite(1.0 / hhi) if hhi > 0 else None,
        "top1_weight": _finite(float(gross[order[0]])) if len(order) else None,
        "top3_weight": _finite(float(gross[order[:3]].sum())) if len(order) else None,
    }


def _exposure(w: np.ndarray) -> Dict[str, Any]:
    return {
        "gross": _finite(float(np.abs(w).sum())),
        "net": _finite(float(w.sum())),
        "long_weight": _finite(float(w[w > 0].sum())),
        "short_weight": _finite(float(w[w < 0].sum())),
        "long_count": int(np.count_nonzero(w > 0)),
        "short_count": int(np.count_nonzero(w < 0)),
    }


def _volatility(port: pd.Series, ppy: int) -> Dict[str, Any]:
    vol = float(port.std(ddof=1)) if len(port) > 1 else None
    downside = float(np.sqrt((port.clip(upper=0.0) ** 2).mean())) if len(port) > 0 else None
    ann = math.sqrt(float(ppy))
    return {
        "daily_vol": _finite(vol),
        "annualized_vol": _finite(vol * ann) if vol is not None else None,
        "downside_deviation_annualized": _finite(downside * ann) if downside is not None else None,
    }


def _risk_contributions(
    returns: pd.DataFrame, weights: np.ndarray, port: pd.Series, ppy: int
) -> Dict[str, Any]:
    """Euler volatility decomposition: sum(RC_i) == portfolio_annualized_vol."""
    assets = [
        {"symbol": str(sym), "weight": round(float(weights[idx]), 6), "risk_contribution": None, "contribution_pct": None}
        for idx, sym in enumerate(returns.columns)
    ]
    result: Dict[str, Any] = {
        "method": "historical covariance (Euler volatility decomposition)",
        "status": "insufficient_observations",
        "annualized_volatility": None,
        "assets": assets,
    }
    if len(port) < 2:
        return result

    values = returns.to_numpy(dtype=float)
    portfolio = port.to_numpy(dtype=float)
    if not np.isfinite(values).all() or not np.isfinite(portfolio).all():
        result["status"] = "non_finite_returns"
        return result

    vol = float(port.std(ddof=1))
    ann = math.sqrt(float(ppy))
    result["annualized_volatility"] = _finite(vol * ann)
    if vol <= 1e-12:
        result["status"] = "zero_variance"
        for row in assets:
            row["risk_contribution"] = 0.0
            row["contribution_pct"] = 0.0
        return result

    cov_rp = (values - values.mean(axis=0)).T @ (portfolio - portfolio.mean()) / (len(port) - 1)
    components = weights * cov_rp / vol
    result["status"] = "ok"
    for row, comp in zip(assets, components):
        row["risk_contribution"] = _finite(comp * ann)
        row["contribution_pct"] = _finite(100.0 * comp / vol)
    return result


def _describe_drawdown_episodes(
    equity: pd.Series, initial_label: str
) -> Dict[str, Any]:
    """Identify deepest historical peak-to-trough drawdown episodes and recovery dates."""
    if equity.empty or not np.isfinite(equity.to_numpy(dtype=float)).all() or (equity <= 0).any():
        return {"available": False, "items": [], "current": None, "total": 0}

    path = pd.concat([pd.Series([1.0], index=[initial_label]), equity])
    values = path.to_numpy(dtype=float)
    labels = list(path.index)

    episodes: List[Dict[str, Any]] = []
    peak_val = values[0]
    peak_idx = 0
    in_dd = False
    trough_val = values[0]
    trough_idx = 0

    for i in range(1, len(values)):
        v = values[i]
        is_peak = math.isclose(v, peak_val, rel_tol=_RECOVERY_RTOL, abs_tol=0.0) or v > peak_val
        if is_peak:
            if in_dd:
                depth = (trough_val - peak_val) / peak_val
                episodes.append({
                    "peak": _bar_label(labels[peak_idx]),
                    "trough": _bar_label(labels[trough_idx]),
                    "recovery": _bar_label(labels[i]),
                    "depth": _finite(depth),
                    "duration_bars": int(i - peak_idx),
                    "recovered": True,
                })
                in_dd = False
            peak_val = v
            peak_idx = i
            trough_val = v
            trough_idx = i
        else:
            in_dd = True
            if v < trough_val:
                trough_val = v
                trough_idx = i

    current_dd = None
    if in_dd:
        depth = (trough_val - peak_val) / peak_val
        current_dd = {
            "peak": _bar_label(labels[peak_idx]),
            "trough": _bar_label(labels[trough_idx]),
            "recovery": None,
            "depth": _finite(depth),
            "duration_bars": int(len(values) - 1 - peak_idx),
            "recovered": False,
        }
        episodes.append(current_dd)

    sorted_eps = sorted(episodes, key=lambda item: item["depth"] or 0.0)[:_EPISODE_LIMIT]
    return {
        "available": True,
        "total": len(episodes),
        "items": sorted_eps,
        "current": current_dd,
    }


def _drawdown(port: pd.Series, initial_label: str) -> Dict[str, Any]:
    if port.empty:
        return {"max_drawdown": None, "max_drawdown_start": None, "max_drawdown_trough": None, "episodes": {"available": False, "items": []}}
    equity = (1.0 + port).cumprod()
    peak = equity.cummax().clip(lower=1.0)
    dd = (equity - peak) / peak
    trough_idx = dd.idxmin()
    pre_trough = equity.loc[:trough_idx]
    start_idx = initial_label if float(pre_trough.max()) < 1.0 else pre_trough.idxmax()
    return {
        "max_drawdown": _finite(float(dd.loc[trough_idx])),
        "max_drawdown_start": _bar_label(start_idx),
        "max_drawdown_trough": _bar_label(trough_idx),
        "episodes": _describe_drawdown_episodes(equity, initial_label),
    }


def _tail_risk(port: pd.Series, levels: Sequence[float]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"method": "historical simulation (non-parametric)"}
    losses = -port.to_numpy(dtype=float)
    for level in levels:
        key = f"{int(round(level * 100))}"
        if len(losses) < 2:
            out[f"var_{key}"] = None
            out[f"expected_shortfall_{key}"] = None
        else:
            var = float(np.quantile(losses, level))
            tail = losses[losses >= var]
            es = float(tail.mean()) if len(tail) else var
            out[f"var_{key}"] = _finite(var)
            out[f"expected_shortfall_{key}"] = _finite(es)
    return out


def _diversification(returns: pd.DataFrame, w: np.ndarray, port: pd.Series) -> Dict[str, Any]:
    if returns.shape[1] < 2:
        return {"diversification_ratio": 1.0, "note": "single-asset basket"}
    asset_vols = returns.std(ddof=1).to_numpy(dtype=float)
    port_vol = float(port.std(ddof=1)) if len(port) > 1 else 0.0
    if port_vol <= 1e-12 or not math.isfinite(port_vol):
        return {"diversification_ratio": None, "note": "portfolio variance is zero"}
    ratio = float(np.dot(np.abs(w), asset_vols) / port_vol)
    return {"diversification_ratio": _finite(ratio)}


def _correlation(
    returns: pd.DataFrame,
    port: pd.Series,
    benchmark_returns: Optional[pd.Series] = None,
) -> Dict[str, Any]:
    cols = [str(c) for c in returns.columns]
    matrix: Dict[str, Dict[str, Optional[float]]] = {}
    if returns.shape[1] >= 1:
        corr_df = returns.corr()
        for r in cols:
            matrix[r] = {c: _finite(corr_df.loc[r, c]) for c in cols}

    # Beta against external NIFTY 50 benchmark if available, else equal-weight basket
    beta_benchmark = None
    if benchmark_returns is not None and len(benchmark_returns) > 5:
        aligned = pd.concat([port.rename("p"), benchmark_returns.rename("b")], axis=1).dropna()
        if len(aligned) > 5:
            b_var = float(aligned["b"].var(ddof=1))
            if b_var > 1e-12:
                beta_benchmark = _finite(float(aligned["p"].cov(aligned["b"]) / b_var))

    if returns.shape[1] < 2:
        return {
            "avg_pairwise_abs": None,
            "max_pair": None,
            "beta_to_equal_weight": 1.0,
            "beta_to_nifty": beta_benchmark,
            "matrix": matrix,
        }

    corr = returns.corr().to_numpy(dtype=float)
    n = corr.shape[0]
    pairs = [(i, j) for i in range(n) for j in range(i + 1, n) if math.isfinite(corr[i, j])]
    avg_abs = float(np.mean([abs(corr[i, j]) for i, j in pairs])) if pairs else None
    max_pair = None
    if pairs:
        i_max, j_max = max(pairs, key=lambda p: abs(corr[p[0], p[1]]))
        max_pair = {
            "symbols": [cols[i_max], cols[j_max]],
            "corr": _finite(float(corr[i_max, j_max])),
        }

    eq_market = returns.mean(axis=1)
    eq_var = float(eq_market.var(ddof=1)) if len(eq_market) > 1 else 0.0
    beta_eq = _finite(float(port.cov(eq_market) / eq_var)) if eq_var > 1e-12 else None

    return {
        "avg_pairwise_abs": _finite(avg_abs),
        "max_pair": max_pair,
        "beta_to_equal_weight": beta_eq,
        "beta_to_nifty": beta_benchmark,
        "matrix": matrix,
    }


# ---------------------------------------------------------------------------
# Pure NumPy Simplex Projection & Portfolio Weight Optimizers (Zero Scipy!)
# ---------------------------------------------------------------------------

def _project_simplex(v: np.ndarray) -> np.ndarray:
    """Euclidean projection onto the unit simplex {w >= 0, sum(w) = 1} (Duchi et al.)."""
    n = len(v)
    if n == 0:
        return v
    u = np.sort(v)[::-1]
    cssv = np.cumsum(u) - 1.0
    ind = np.arange(1, n + 1)
    cond = u - cssv / ind > 0
    if not np.any(cond):
        return np.full(n, 1.0 / n)
    rho = ind[cond][-1]
    theta = cssv[cond][-1] / float(rho)
    w = np.maximum(v - theta, 0.0)
    s = float(w.sum())
    return w / s if s > 0 else np.full(n, 1.0 / n)


def _stabilize_cov(cov: np.ndarray) -> np.ndarray:
    """Shrink tiny ridge onto covariance diagonal for numerical stability."""
    n = cov.shape[0]
    diag_mean = float(np.mean(np.diag(cov))) if n > 0 else 1e-6
    ridge = max(1e-8, diag_mean * 1e-4)
    return 0.5 * (cov + cov.T) + np.eye(n) * ridge


def solve_risk_parity_weights(cov: np.ndarray, max_iter: int = 250) -> np.ndarray:
    """
    Equal Risk Contribution (ERC) weights via Spinu / Griveau-Billion cyclical coordinate
    descent on the log-barrier objective: min 0.5 w'Sigma w - (1/N) sum log(w_i).
    Guaranteed global minimum for positive-definite covariance!
    """
    n = cov.shape[0]
    if n <= 1:
        return np.ones(n, dtype=float)
    s_cov = _stabilize_cov(cov)
    vols = np.sqrt(np.maximum(np.diag(s_cov), 1e-12))
    w = (1.0 / vols)
    w = w / w.sum()
    b = 1.0 / float(n)

    for _ in range(max_iter):
        w_prev = w.copy()
        sigma_w = s_cov @ w
        for i in range(n):
            a_i = float(s_cov[i, i])
            other = float(sigma_w[i] - a_i * w[i])
            disc = other * other + 4.0 * a_i * b
            x_new = (-other + math.sqrt(max(disc, 0.0))) / (2.0 * a_i)
            x_new = max(x_new, 1e-10)
            delta = x_new - w[i]
            w[i] = x_new
            sigma_w = sigma_w + s_cov[:, i] * delta
        w = w / w.sum()
        if np.max(np.abs(w - w_prev)) < 1e-8:
            break
    return w / w.sum()


def solve_max_diversification_weights(cov: np.ndarray, steps: int = 350) -> np.ndarray:
    """Maximize Diversification Ratio (w' sigma) / sqrt(w' Sigma w) over long-only simplex."""
    n = cov.shape[0]
    if n <= 1:
        return np.ones(n, dtype=float)
    s_cov = _stabilize_cov(cov)
    vols = np.sqrt(np.maximum(np.diag(s_cov), 1e-12))
    w = (1.0 / vols)
    w = w / w.sum()

    def obj(x: np.ndarray) -> float:
        pvol = math.sqrt(max(float(x @ s_cov @ x), 1e-14))
        return float(x @ vols) / pvol

    lr = 0.25
    best_w = w.copy()
    best_val = obj(w)
    for step in range(steps):
        pvar = max(float(w @ s_cov @ w), 1e-14)
        pvol = math.sqrt(pvar)
        num = float(w @ vols)
        grad = (vols / pvol) - (num / (pvol ** 3)) * (s_cov @ w)
        norm = float(np.linalg.norm(grad))
        if norm < 1e-10:
            break
        cand = _project_simplex(w + (lr / math.sqrt(1.0 + 0.05 * step)) * (grad / norm))
        val = obj(cand)
        if val > best_val:
            best_val = val
            best_w = cand
        w = cand
    return best_w


def solve_min_variance_weights(cov: np.ndarray, steps: int = 300) -> np.ndarray:
    """Minimize portfolio variance w' Sigma w over long-only simplex."""
    n = cov.shape[0]
    if n <= 1:
        return np.ones(n, dtype=float)
    s_cov = _stabilize_cov(cov)
    vols = np.sqrt(np.maximum(np.diag(s_cov), 1e-12))
    w = (1.0 / (vols ** 2))
    w = w / w.sum()
    lip = max(float(np.linalg.norm(s_cov, ord=2)), 1e-8)
    step_size = 0.5 / lip
    for _ in range(steps):
        grad = 2.0 * (s_cov @ w)
        w_new = _project_simplex(w - step_size * grad)
        if np.max(np.abs(w_new - w)) < 1e-8:
            w = w_new
            break
        w = w_new
    return w


def solve_max_sharpe_weights(
    mu: np.ndarray, cov: np.ndarray, risk_free_daily: float = RBI_RISK_FREE_ANNUAL / NSE_TRADING_DAYS_PER_YEAR, steps: int = 350
) -> np.ndarray:
    """Maximize Sharpe ratio (w' mu - rf) / sqrt(w' Sigma w) over long-only simplex."""
    n = cov.shape[0]
    if n <= 1:
        return np.ones(n, dtype=float)
    s_cov = _stabilize_cov(cov)
    excess_mu = mu - risk_free_daily
    if np.all(excess_mu <= 0):
        return solve_min_variance_weights(cov)

    w = np.full(n, 1.0 / n, dtype=float)

    def sharpe(x: np.ndarray) -> float:
        pvol = math.sqrt(max(float(x @ s_cov @ x), 1e-14))
        return float(x @ excess_mu) / pvol

    best_w = w.copy()
    best_val = sharpe(w)
    for step in range(steps):
        pvar = max(float(w @ s_cov @ w), 1e-14)
        pvol = math.sqrt(pvar)
        ex = float(w @ excess_mu)
        grad = (excess_mu / pvol) - (ex / (pvol ** 3)) * (s_cov @ w)
        norm = float(np.linalg.norm(grad))
        if norm < 1e-10:
            break
        cand = _project_simplex(w + (0.20 / math.sqrt(1.0 + 0.05 * step)) * (grad / norm))
        val = sharpe(cand)
        if val > best_val:
            best_val = val
            best_w = cand
        w = cand
    return best_w


def compute_portfolio_optimizers(
    returns: pd.DataFrame,
    current_weights: Mapping[str, float],
    total_capital_inr: float = 100000.0,
    ppy: int = NSE_TRADING_DAYS_PER_YEAR,
) -> Dict[str, Any]:
    """Compare Equal Weight, Inverse Vol, Risk Parity, Max Diversification, and Min-Variance."""
    cols = list(returns.columns)
    n = len(cols)
    if n == 0 or len(returns) < 5:
        return {"available": False, "reason": "need at least 1 asset and 5 shared return bars"}

    mu = returns.mean(axis=0).to_numpy(dtype=float)
    cov = returns.cov().to_numpy(dtype=float)
    vols = np.sqrt(np.maximum(np.diag(_stabilize_cov(cov)), 1e-12))

    inv_vol = (1.0 / vols)
    inv_vol /= inv_vol.sum()

    cur_vec = np.array([max(0.0, float(current_weights.get(c, 0.0))) for c in cols], dtype=float)
    if cur_vec.sum() > 0:
        cur_vec /= cur_vec.sum()
    else:
        cur_vec = np.full(n, 1.0 / n)

    strategies = {
        "current": cur_vec,
        "equal_weight": np.full(n, 1.0 / n),
        "inverse_volatility": inv_vol,
        "risk_parity": solve_risk_parity_weights(cov),
        "max_diversification": solve_max_diversification_weights(cov),
        "min_variance": solve_min_variance_weights(cov),
        "max_sharpe": solve_max_sharpe_weights(mu, cov),
    }

    rf_daily = RBI_RISK_FREE_ANNUAL / float(ppy)
    ann_vol_scale = math.sqrt(float(ppy))
    profiles: Dict[str, Any] = {}
    for name, w in strategies.items():
        port_ret = float(w @ mu) * float(ppy)
        port_vol = math.sqrt(max(float(w @ cov @ w), 0.0)) * ann_vol_scale
        sharpe = ((float(w @ mu) - rf_daily) / math.sqrt(max(float(w @ cov @ w), 1e-14))) * ann_vol_scale if port_vol > 1e-9 else 0.0
        div_ratio = float(w @ vols) / math.sqrt(max(float(w @ cov @ w), 1e-14)) if port_vol > 1e-9 else 1.0
        profiles[name] = {
            "weights": {sym: round(float(val), 4) for sym, val in zip(cols, w)},
            "allocations_inr": {sym: round(float(val) * total_capital_inr, 2) for sym, val in zip(cols, w)},
            "expected_annual_return_pct": _finite(port_ret * 100.0),
            "annualized_vol_pct": _finite(port_vol * 100.0),
            "sharpe_vs_rbi": _finite(sharpe),
            "diversification_ratio": _finite(div_ratio),
        }

    # INR rebalancing delta from current -> risk_parity
    rp_weights = strategies["risk_parity"]
    rebalance_plan = []
    for sym, w_c, w_rp in zip(cols, cur_vec, rp_weights):
        cur_inr = round(float(w_c) * total_capital_inr, 2)
        tar_inr = round(float(w_rp) * total_capital_inr, 2)
        rebalance_plan.append({
            "symbol": sym,
            "current_weight_pct": round(float(w_c) * 100.0, 2),
            "risk_parity_weight_pct": round(float(w_rp) * 100.0, 2),
            "current_inr": cur_inr,
            "target_inr": tar_inr,
            "delta_inr": round(tar_inr - cur_inr, 2),
        })

    return {
        "available": True,
        "total_capital_inr": round(float(total_capital_inr), 2),
        "risk_free_rate_pct": round(RBI_RISK_FREE_ANNUAL * 100.0, 2),
        "profiles": profiles,
        "rebalance_to_risk_parity": sorted(rebalance_plan, key=lambda r: abs(r["delta_inr"]), reverse=True),
    }


def compute_risk_xray(
    closes: pd.DataFrame,
    weights: Mapping[str, float],
    *,
    periods_per_year: int = NSE_TRADING_DAYS_PER_YEAR,
    var_levels: Sequence[float] = VAR_LEVELS,
    min_history: int = MIN_HISTORY_DAYS,
    benchmark_closes: Optional[pd.Series] = None,
    total_capital_inr: float = 100000.0,
) -> Dict[str, Any]:
    """
    Compute complete Portfolio Risk X-Ray + Optimizers from close-price panel and weights.
    Pure computation — zero external I/O so it runs identically in tests, APIs, and CLI.
    """
    if closes is None or closes.empty:
        raise ValueError("price panel is empty")
    frame = closes.dropna(axis=1, how="all")
    if frame.empty:
        raise ValueError("price panel has no non-NaN closes")

    norm_weights, warnings = _normalize_weights(frame, weights)
    kept: List[str] = []
    skipped: List[Dict[str, str]] = []
    for sym in norm_weights:
        valid = int(frame[sym].count())
        if valid < min_history:
            skipped.append({"symbol": sym, "reason": f"only {valid} valid bars (min {min_history})"})
        else:
            kept.append(sym)

    if not kept:
        raise ValueError(f"no symbol has at least {min_history} valid bars")

    if skipped:
        kept_w = {sym: norm_weights[sym] for sym in kept}
        if any(v < 0 for v in norm_weights.values()):
            warnings.append("history filter preserved long/short exposure")
        else:
            total = sum(kept_w.values())
            if total <= 0:
                raise ValueError("surviving symbols have zero total weight")
            norm_weights = {sym: v / total for sym, v in kept_w.items()}
            warnings.append("weights renormalized over symbols passing history filter")

    aligned = frame[kept].dropna(axis=0, how="any")
    if len(aligned) < 2:
        raise ValueError("fewer than 2 shared trading days across symbols")

    returns = frame[kept].pct_change(fill_method=None).dropna(how="any")
    if returns.empty:
        raise ValueError("no overlapping return observations across symbols")

    w = np.array([norm_weights[sym] for sym in kept], dtype=float)
    port_returns = pd.Series(returns.to_numpy(dtype=float) @ w, index=returns.index)

    first_pos = frame[kept].index.get_loc(returns.index[0])
    entry_label = _bar_label(frame[kept].index[first_pos - 1] if first_pos > 0 else returns.index[0])

    bench_returns = None
    if benchmark_closes is not None and len(benchmark_closes.dropna()) > 5:
        bench_returns = benchmark_closes.dropna().pct_change(fill_method=None).dropna()

    return {
        "inputs": {
            "symbols": kept,
            "weights": {sym: round(float(norm_weights[sym]), 6) for sym in kept},
            "aligned_days": int(len(aligned)),
            "return_observations": int(len(returns)),
            "first_date": _bar_label(aligned.index[0]),
            "last_date": _bar_label(aligned.index[-1]),
            "total_capital_inr": round(float(total_capital_inr), 2),
        },
        "concentration": _concentration(w),
        "exposure": _exposure(w),
        "volatility": _volatility(port_returns, periods_per_year),
        "risk_contributions": _risk_contributions(returns, w, port_returns, periods_per_year),
        "drawdown": _drawdown(port_returns, entry_label),
        "tail_risk": _tail_risk(port_returns, var_levels),
        "diversification": _diversification(returns, w, port_returns),
        "correlation": _correlation(returns, port_returns, benchmark_returns=bench_returns),
        "optimizers": compute_portfolio_optimizers(returns, norm_weights, total_capital_inr=total_capital_inr, ppy=periods_per_year),
        "skipped": skipped,
        "warnings": warnings,
    }


def _fetch_nse_close_series(symbol: str, days: int = 365) -> Optional[pd.Series]:
    """Fetch daily Close series using Angel One primary with NSE .NS fallback."""
    clean = symbol.strip().upper()
    if not clean.endswith((".NS", ".BO")) and not clean.startswith("^"):
        clean = f"{clean}.NS"
    try:
        from angel_data_client import fetch_ohlcv_angel_first
        df = fetch_ohlcv_angel_first(clean, days=days)
    except Exception:
        df = None
    if df is None or df.empty or "Close" not in df:
        return None
    s = df["Close"].squeeze().dropna()
    s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
    return s[~s.index.duplicated(keep="last")].sort_index()


def analyze_live_portfolio_or_basket(
    symbols_or_weights: Optional[Any] = None,
    days: int = 365,
    total_capital_inr: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Runs Portfolio Risk X-Ray against either:
      - User-specified NSE symbol list / weight mapping, OR
      - Currently OPEN Paper Trading portfolio positions from the database.
    """
    source_mode = "custom_basket"
    weights_map: Dict[str, float] = {}
    inferred_cap = 100000.0

    if not symbols_or_weights:
        source_mode = "live_paper_portfolio"
        try:
            from paper_trading_engine import get_db_connection
            conn = get_db_connection()
            rows = conn.execute(
                "SELECT symbol, SUM(COALESCE(position_value, allocated_capital)) AS val "
                "FROM paper_trades WHERE status = 'OPEN' AND COALESCE(trade_type, 'PAPER') != 'TEST' "
                "GROUP BY symbol HAVING val > 0"
            ).fetchall()
            conn.close()
            if rows:
                inferred_cap = sum(float(r[1]) for r in rows)
                for r in rows:
                    sym = str(r[0]).replace(".NS", "").replace(".BO", "").strip().upper()
                    weights_map[sym] = float(r[1]) / max(inferred_cap, 1.0)
        except Exception as e:
            logger.debug(f"Could not read open paper trades for Risk X-Ray: {e}")

        if not weights_map:
            source_mode = "nifty_benchmark_basket"
            for s in ["RELIANCE", "TCS", "INFY", "HDFCBANK", "ICICIBANK", "MCX"]:
                weights_map[s] = 1.0 / 6.0
    elif isinstance(symbols_or_weights, dict):
        for k, v in symbols_or_weights.items():
            sym = str(k).replace(".NS", "").replace(".BO", "").strip().upper()
            weights_map[sym] = float(v)
    else:
        syms = [
            str(s).replace(".NS", "").replace(".BO", "").strip().upper()
            for s in symbols_or_weights
            if str(s).strip()
        ]
        if syms:
            for s in syms:
                weights_map[s] = 1.0 / len(syms)

    cap = float(total_capital_inr) if total_capital_inr and total_capital_inr > 0 else inferred_cap
    series_map: Dict[str, pd.Series] = {}
    fetch_failures: List[str] = []
    for sym in list(weights_map.keys()):
        s = _fetch_nse_close_series(sym, days=days)
        if s is not None and len(s) >= MIN_HISTORY_DAYS:
            series_map[sym] = s
        else:
            fetch_failures.append(sym)
            weights_map.pop(sym, None)

    if not series_map:
        return {
            "status": "error",
            "source_mode": source_mode,
            "error": "No NSE symbols with sufficient historical price data (>=30 trading days).",
            "fetch_failures": fetch_failures,
        }

    closes_df = pd.DataFrame(series_map).sort_index()
    nifty_s = _fetch_nse_close_series("^NSEI", days=days)
    xray = compute_risk_xray(
        closes_df,
        weights_map,
        benchmark_closes=nifty_s,
        total_capital_inr=cap,
    )
    xray["status"] = "ok"
    xray["source_mode"] = source_mode
    xray["fetch_failures"] = fetch_failures
    return xray

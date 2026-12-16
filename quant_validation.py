"""
Quantitative Statistical Validation & Timing Integrity Engine for Indian Equities.
==================================================================================
Adapted cleanly from HKUDS/Vibe-Trading (`backtest/validation.py`, `backtest/signal_timing.py`,
and `research_lab` cost-sensitivity + walk-forward holdout protocols) for NSE/BSE strategies.

Capabilities:
  1. Monte Carlo Trade Permutation Test (`monte_carlo_test`):
       - Tests path significance (`p_value_sharpe`, `p_value_max_dd`, `simulated_sharpe_p5/p95`)
       - Emits compact `equity_paths` fan-chart percentiles (`p5, p25, p50, p75, p95`)
  2. Bootstrap Sharpe Confidence Interval (`bootstrap_sharpe_ci`):
       - Non-parametric return resampling for 95% Sharpe CI & `prob_positive`
  3. Window Consistency & True Walk-Forward Train/OOS/Holdout Validation:
       - Sequential non-overlapping consistency windows preserving boundary returns
       - Strict in-sample train -> freeze -> OOS fold + final untouched holdout evaluation
  4. Indian Cost Sensitivity Stress Matrix (`cost_sensitivity_analysis`):
       - Re-evaluates gross trade P&Ls across 1x/1.5x/2x/3x statutory charges (STT, Stamp,
         Exchange, SEBI, GST, DP, STCG) + 0/5/10/20 bps extra adverse slippage
  5. AST Signal Timing / Double-Shift Lookahead Guard (`audit_signal_timing_source`):
       - Detects undeclared `.shift(k)` output delays or accidental lookahead offsets
"""

from __future__ import annotations

import ast
import math
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

import numpy as np
import pandas as pd

NSE_BARS_PER_YEAR = 250
_DEGENERATE_STD_ATOL = 1e-12
_PRESERVE_CHAIN_METHODS = frozenset({"astype", "fillna", "ffill", "bfill", "copy", "clip", "rename", "reindex"})


def _finite(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        f = float(val)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _sharpe(returns: np.ndarray, bars_per_year: int = NSE_BARS_PER_YEAR) -> float:
    if len(returns) < 2:
        return 0.0
    std = float(returns.std(ddof=1))
    if std <= _DEGENERATE_STD_ATOL or not math.isfinite(std):
        return 0.0
    return float(returns.mean() / std * math.sqrt(float(bars_per_year)))


def _path_metrics(pnls: np.ndarray, initial_capital: float, bars_per_year: int = NSE_BARS_PER_YEAR) -> Optional[Dict[str, float]]:
    if initial_capital <= 0 or not math.isfinite(initial_capital):
        return None
    equity = np.concatenate(([initial_capital], initial_capital + np.cumsum(pnls)))
    if not np.isfinite(equity).all() or (equity <= 0).any():
        return None
    if len(equity) > 1:
        prev = equity[:-1]
        diff = np.diff(equity)
        returns = np.where(prev != 0, diff / np.where(prev != 0, prev, 1.0), 0.0)
    else:
        returns = np.array([0.0])
    sharpe = _sharpe(returns, bars_per_year)
    peak = np.maximum.accumulate(equity)
    dd = (equity - peak) / np.where(peak > 0, peak, 1.0)
    return {"sharpe": sharpe, "max_dd": float(dd.min())}


def monte_carlo_test(
    trade_pnls: Sequence[float],
    initial_capital: float = 100000.0,
    n_simulations: int = 1000,
    seed: int = 42,
    bars_per_year: int = 50,
) -> Dict[str, Any]:
    """
    Shuffle completed trade P&L order to test path significance vs random sequencing.
    Returns p-values for Sharpe & Max Drawdown plus fan-chart percentile bands.
    """
    if len(trade_pnls) < 3:
        return {"error": "need at least 3 completed trades for Monte Carlo validation"}
    if n_simulations < 10:
        return {"error": f"n_simulations must be >= 10, got {n_simulations}"}

    pnls = np.array([float(p) for p in trade_pnls], dtype=float)
    if not np.isfinite(pnls).all():
        return {"error": "trade P&Ls contain non-finite values"}

    actual = _path_metrics(pnls, initial_capital, bars_per_year)
    if actual is None:
        return {"error": "Monte Carlo requires positive finite equity across the observed path"}

    rng = np.random.default_rng(seed)
    sharpe_count = 0
    dd_count = 0
    sim_sharpes: List[float] = []
    keep_paths = n_simulations * len(pnls) <= 500_000
    sim_equities = np.empty((n_simulations, len(pnls)), dtype=float) if keep_paths else None

    valid_sims = 0
    for i in range(n_simulations):
        shuffled = rng.permutation(pnls)
        if sim_equities is not None:
            sim_equities[i] = initial_capital + np.cumsum(shuffled)
        sim = _path_metrics(shuffled, initial_capital, bars_per_year)
        if sim is None:
            continue
        valid_sims += 1
        sim_sharpes.append(sim["sharpe"])
        if sim["sharpe"] >= actual["sharpe"]:
            sharpe_count += 1
        if sim["max_dd"] >= actual["max_dd"]:
            dd_count += 1

    if valid_sims == 0:
        return {"error": "no positive simulated paths succeeded"}

    sim_arr = np.array(sim_sharpes, dtype=float)
    result: Dict[str, Any] = {
        "actual_sharpe": _finite(round(actual["sharpe"], 4)),
        "actual_max_dd_pct": _finite(round(actual["max_dd"] * 100.0, 2)),
        "p_value_sharpe": _finite(round(sharpe_count / valid_sims, 4)),
        "p_value_max_dd": _finite(round(dd_count / valid_sims, 4)),
        "simulated_sharpe_mean": _finite(round(float(sim_arr.mean()), 4)),
        "simulated_sharpe_std": _finite(round(float(sim_arr.std()), 4)),
        "simulated_sharpe_p5": _finite(round(float(np.percentile(sim_arr, 5)), 4)),
        "simulated_sharpe_p95": _finite(round(float(np.percentile(sim_arr, 95)), 4)),
        "n_simulations": int(n_simulations),
        "n_trades": len(pnls),
    }
    if sim_equities is not None:
        idx = np.unique(np.linspace(0, len(pnls) - 1, min(len(pnls), 120)).astype(int))
        result["equity_paths"] = {
            "steps": (idx + 1).tolist(),
            "initial_capital": round(float(initial_capital), 2),
            "actual": np.round((initial_capital + np.cumsum(pnls))[idx], 2).tolist(),
            "band_p5": np.round(np.percentile(sim_equities[:, idx], 5, axis=0), 2).tolist(),
            "band_p25": np.round(np.percentile(sim_equities[:, idx], 25, axis=0), 2).tolist(),
            "band_p50": np.round(np.percentile(sim_equities[:, idx], 50, axis=0), 2).tolist(),
            "band_p75": np.round(np.percentile(sim_equities[:, idx], 75, axis=0), 2).tolist(),
            "band_p95": np.round(np.percentile(sim_equities[:, idx], 95, axis=0), 2).tolist(),
        }
    return result


def bootstrap_sharpe_ci(
    returns_or_equity: pd.Series | Sequence[float],
    *,
    is_equity: bool = False,
    n_bootstrap: int = 1000,
    confidence: float = 0.95,
    bars_per_year: int = NSE_BARS_PER_YEAR,
    seed: int = 42,
) -> Dict[str, Any]:
    """Bootstrap return observations to estimate Sharpe confidence interval."""
    if n_bootstrap < 10:
        return {"error": "n_bootstrap must be >= 10"}
    if not 0.0 < confidence < 1.0:
        return {"error": "confidence must be in (0, 1)"}

    s = pd.Series(list(returns_or_equity) if not isinstance(returns_or_equity, pd.Series) else returns_or_equity)
    if is_equity:
        s = s.dropna()
        if (s <= 0).any():
            return {"error": "Bootstrap Sharpe CI on equity requires positive values"}
        rets = s.pct_change(fill_method=None).replace([np.inf, -np.inf], np.nan).dropna().to_numpy(dtype=float)
    else:
        rets = s.replace([np.inf, -np.inf], np.nan).dropna().to_numpy(dtype=float)

    if len(rets) < 5:
        return {"error": "need at least 5 return observations for Bootstrap Sharpe CI"}

    observed = _sharpe(rets, bars_per_year)
    rng = np.random.default_rng(seed)
    boot_sharpes = [_sharpe(rng.choice(rets, size=len(rets), replace=True), bars_per_year) for _ in range(n_bootstrap)]
    arr = np.array(boot_sharpes, dtype=float)
    alpha = (1.0 - confidence) / 2.0
    return {
        "observed_sharpe": _finite(round(observed, 4)),
        "ci_lower": _finite(round(float(np.percentile(arr, alpha * 100.0)), 4)),
        "ci_upper": _finite(round(float(np.percentile(arr, (1.0 - alpha) * 100.0)), 4)),
        "median_sharpe": _finite(round(float(np.median(arr)), 4)),
        "prob_positive": _finite(round(float(np.mean(arr > 0)), 4)),
        "confidence": float(confidence),
        "n_bootstrap": int(n_bootstrap),
    }


def walk_forward_consistency(
    equity_curve: pd.Series,
    n_windows: int = 4,
    bars_per_year: int = NSE_BARS_PER_YEAR,
    initial_capital: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Split observed equity path into non-overlapping sequential windows preserving
    every boundary return (exact Vibe-Trading fix) to measure regime consistency.
    """
    clean = equity_curve.dropna()
    if len(clean) < max(n_windows * 2, 6):
        return {"error": f"need at least {max(n_windows * 2, 6)} equity points for {n_windows} windows"}
    if (clean <= 0).any() or not np.isfinite(clean.to_numpy(dtype=float)).all():
        return {"error": "walk-forward consistency requires positive finite equity"}

    idx = clean.index
    win_size = len(idx) // n_windows
    windows: List[Dict[str, Any]] = []

    for i in range(n_windows):
        start_i = i * win_size
        end_i = (i + 1) * win_size if i < n_windows - 1 else len(idx)
        slice_eq = clean.iloc[start_i:end_i]
        anchor = float(clean.iloc[start_i - 1]) if start_i > 0 else initial_capital
        measured = slice_eq.reset_index(drop=True)
        if anchor is not None and anchor > 0:
            measured = pd.concat([pd.Series([anchor]), measured], ignore_index=True)

        ret = float(measured.iloc[-1] / measured.iloc[0] - 1.0)
        rets = measured.pct_change(fill_method=None).replace([np.inf, -np.inf], np.nan).dropna().to_numpy(dtype=float)
        sharpe = _sharpe(rets, bars_per_year) if len(rets) > 1 else 0.0
        peak = measured.cummax()
        dd = (measured - peak) / peak.replace(0.0, 1.0)
        max_dd = float(dd.min())

        windows.append({
            "window": i + 1,
            "start": str(idx[start_i])[:10],
            "end": str(idx[end_i - 1])[:10],
            "return_pct": _finite(round(ret * 100.0, 2)),
            "sharpe": _finite(round(sharpe, 4)),
            "max_dd_pct": _finite(round(max_dd * 100.0, 2)),
            "bars": int(end_i - start_i),
        })

    rets_list = [w["return_pct"] or 0.0 for w in windows]
    sharpes_list = [w["sharpe"] or 0.0 for w in windows]
    prof = sum(1 for r in rets_list if r > 0)
    return {
        "analysis_type": "window_consistency",
        "includes_boundary_returns": True,
        "n_windows": n_windows,
        "windows": windows,
        "profitable_windows": prof,
        "consistency_rate": round(prof / float(n_windows), 4),
        "return_mean_pct": _finite(round(float(np.mean(rets_list)), 2)),
        "sharpe_mean": _finite(round(float(np.mean(sharpes_list)), 4)),
        "sharpe_std": _finite(round(float(np.std(sharpes_list)), 4)),
    }


def walk_forward_train_test_holdout(
    candidate_returns: Dict[str, pd.Series],
    *,
    train_bars: int = 120,
    test_bars: int = 40,
    holdout_bars: int = 40,
    objective: str = "sharpe",
    bars_per_year: int = NSE_BARS_PER_YEAR,
) -> Dict[str, Any]:
    """
    Research-Lab style anchored/rolling parameter selection:
      - Evaluates candidates ONLY inside `train_bars`
      - Freezes winner and tests on untouched `test_bars` across multiple folds
      - Reserves the last `holdout_bars` strictly for final untouched validation
    """
    if not candidate_returns:
        return {"error": "candidate_returns map is empty"}
    panel = pd.DataFrame(candidate_returns).dropna(how="any")
    n_total = len(panel)
    if n_total < train_bars + test_bars + holdout_bars:
        return {
            "error": f"insufficient aligned bars ({n_total}) for train={train_bars} + test={test_bars} + holdout={holdout_bars}"
        }

    eval_end = n_total - holdout_bars
    folds: List[Dict[str, Any]] = []
    oos_segments: List[pd.Series] = []
    cursor = train_bars

    while cursor + test_bars <= eval_end:
        train_slice = panel.iloc[cursor - train_bars:cursor]
        test_slice = panel.iloc[cursor:cursor + test_bars]

        scores: Dict[str, float] = {}
        for name in panel.columns:
            arr = train_slice[name].to_numpy(dtype=float)
            if objective == "return":
                scores[name] = float(np.prod(1.0 + arr) - 1.0)
            else:
                scores[name] = _sharpe(arr, bars_per_year)

        winner = max(panel.columns, key=lambda k: scores[k])
        oos_arr = test_slice[winner].to_numpy(dtype=float)
        oos_ret = float(np.prod(1.0 + oos_arr) - 1.0)
        oos_sharpe = _sharpe(oos_arr, bars_per_year)
        oos_segments.append(test_slice[winner])

        folds.append({
            "fold": len(folds) + 1,
            "train_start": str(train_slice.index[0])[:10],
            "train_end": str(train_slice.index[-1])[:10],
            "test_start": str(test_slice.index[0])[:10],
            "test_end": str(test_slice.index[-1])[:10],
            "selected_param": winner,
            "train_score": _finite(round(scores[winner], 4)),
            "oos_return_pct": _finite(round(oos_ret * 100.0, 2)),
            "oos_sharpe": _finite(round(oos_sharpe, 4)),
        })
        cursor += test_bars

    if not folds:
        return {"error": "unable to form at least one walk-forward fold"}

    oos_all = pd.concat(oos_segments).to_numpy(dtype=float)
    oos_cum_ret = float(np.prod(1.0 + oos_all) - 1.0)
    oos_overall_sharpe = _sharpe(oos_all, bars_per_year)

    # Final untouched holdout selected on last train window before holdout
    hold_train = panel.iloc[eval_end - train_bars:eval_end]
    hold_test = panel.iloc[eval_end:]
    hold_scores = {
        name: (float(np.prod(1.0 + hold_train[name].to_numpy(dtype=float)) - 1.0) if objective == "return"
               else _sharpe(hold_train[name].to_numpy(dtype=float), bars_per_year))
        for name in panel.columns
    }
    hold_winner = max(panel.columns, key=lambda k: hold_scores[k])
    hold_arr = hold_test[hold_winner].to_numpy(dtype=float)
    hold_ret = float(np.prod(1.0 + hold_arr) - 1.0)
    hold_sharpe = _sharpe(hold_arr, bars_per_year)

    return {
        "analysis_type": "walk_forward_train_test_holdout",
        "folds_count": len(folds),
        "folds": folds,
        "oos_compounded_return_pct": _finite(round(oos_cum_ret * 100.0, 2)),
        "oos_sharpe": _finite(round(oos_overall_sharpe, 4)),
        "holdout": {
            "start": str(hold_test.index[0])[:10],
            "end": str(hold_test.index[-1])[:10],
            "bars": int(len(hold_test)),
            "selected_param": hold_winner,
            "return_pct": _finite(round(hold_ret * 100.0, 2)),
            "sharpe": _finite(round(hold_sharpe, 4)),
        },
    }


def cost_sensitivity_analysis(
    trades: Sequence[Dict[str, Any]],
    *,
    fee_multipliers: Sequence[float] = (1.0, 1.5, 2.0, 3.0),
    slippage_bps_levels: Sequence[float] = (0.0, 5.0, 10.0, 20.0),
    initial_capital: float = 100000.0,
) -> Dict[str, Any]:
    """
    Stress-test Indian equities trade edge against elevated brokerage/STT/DP multipliers
    and extra adverse slippage bps. Reuses exact Finance Act 2024 statutory rules.
    Each trade dict should contain: entry_price, exit_price, quantity, optional horizon.
    """
    if not trades:
        return {"error": "no completed trades supplied for cost sensitivity stress test"}

    from risk_engine import calculate_statutory_friction_and_tax

    scenarios: List[Dict[str, Any]] = []
    for mult in fee_multipliers:
        for bps in slippage_bps_levels:
            net_pnls: List[float] = []
            ret_pcts: List[float] = []
            for t in trades:
                ep = float(t.get("entry_price") or 0.0)
                xp = float(t.get("exit_price") or 0.0)
                qty = int(t.get("quantity") or 0)
                hz = str(t.get("horizon") or "swing")
                if ep <= 0 or xp <= 0 or qty <= 0:
                    continue
                extra_slip_frac = (float(bps) / 10000.0)
                adj_ep = ep * (1.0 + extra_slip_frac)
                adj_xp = xp * max(0.01, 1.0 - extra_slip_frac)
                gross, friction, tax, dp, _ = calculate_statutory_friction_and_tax(adj_ep, adj_xp, qty, hz)
                scaled_friction = (friction + dp) * float(mult)
                # Re-derive STCG/speculative tax proportionally if net profit decreases under higher fee mult
                tax_rate = 0.30 if hz.lower() in ("intraday", "orb", "0-1 day") else 0.20
                adj_tax = round(max(0.0, gross - scaled_friction) * tax_rate, 2)
                net = round(gross - scaled_friction - adj_tax, 2)
                net_pnls.append(net)
                ret_pcts.append((net / max(ep * qty, 1.0)) * 100.0)

            if not net_pnls:
                continue
            total_net = round(sum(net_pnls), 2)
            wins = sum(1 for x in net_pnls if x > 0)
            scenarios.append({
                "fee_multiplier": float(mult),
                "extra_slippage_bps": float(bps),
                "total_net_pnl_inr": total_net,
                "return_on_capital_pct": _finite(round((total_net / initial_capital) * 100.0, 2)),
                "win_rate_pct": round((wins / len(net_pnls)) * 100.0, 1),
                "expectancy_pct": _finite(round(float(np.mean(ret_pcts)), 2)),
                "profitable": total_net > 0,
            })

    # Find first break-even bracket along baseline slippage (bps == min)
    base_bps = min(slippage_bps_levels)
    base_curve = sorted([s for s in scenarios if s["extra_slippage_bps"] == base_bps], key=lambda x: x["fee_multiplier"])
    breakeven = None
    for a, b in zip(base_curve, base_curve[1:]):
        if a["profitable"] and not b["profitable"]:
            breakeven = f"Between {a['fee_multiplier']}x and {b['fee_multiplier']}x statutory cost"
            break
    if breakeven is None and base_curve:
        breakeven = f"> {base_curve[-1]['fee_multiplier']}x (Robust)" if base_curve[-1]["profitable"] else "< 1.0x (Edge consumed by base costs)"

    return {
        "n_trades_evaluated": len(trades),
        "breakeven_estimate": breakeven,
        "scenarios": scenarios,
    }


# ---------------------------------------------------------------------------
# AST Lookahead / Double-Shift Timing Guard (adapted from Vibe-Trading signal_timing.py)
# ---------------------------------------------------------------------------

def _int_node(node: Optional[ast.AST]) -> Optional[int]:
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        inner = _int_node(node.operand)
        return -inner if inner is not None else None
    return None


def inspect_strategy_timing_delays(source: str, function_names: Iterable[str] = ("generate", "evaluate", "signal")) -> Dict[str, Any]:
    """
    Inspect Python strategy code via AST for:
      1. Negative `.shift(-k)` lookahead leaks (fatal bug!)
      2. Positive `.shift(k)` returned directly on signal outputs (potential double-delay
         when engine already executes at next open).
    """
    tree = ast.parse(source)
    target_names = set(function_names)
    fns: List[ast.FunctionDef] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and (node.name in target_names or node.name.startswith("s_")):
            fns.append(node)

    negative_shifts: List[int] = []
    positive_output_delays: Set[int] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "shift":
            arg_node = next((kw.value for kw in node.keywords if kw.arg == "periods"),
                            node.args[0] if node.args else ast.Constant(1))
            val = _int_node(arg_node)
            if val is not None and val < 0:
                negative_shifts.append(val)

    def _expr_delays(node: Optional[ast.AST], env: Dict[str, Set[int]]) -> Set[int]:
        if node is None:
            return set()
        if isinstance(node, ast.Name):
            return set(env.get(node.id, set()))
        if isinstance(node, ast.Dict):
            out: Set[int] = set()
            for v in node.values:
                out.update(_expr_delays(v, env))
            return out
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            m = node.func.attr
            if m == "shift":
                arg_node = next((kw.value for kw in node.keywords if kw.arg == "periods"),
                                node.args[0] if node.args else ast.Constant(1))
                val = _int_node(arg_node)
                prev = _expr_delays(node.func.value, env)
                if val is not None and val > 0:
                    return {d + val for d in prev} if prev else {val}
                return prev
            if m in _PRESERVE_CHAIN_METHODS:
                return _expr_delays(node.func.value, env)
        return set()

    for fn in fns:
        env: Dict[str, Set[int]] = {}
        for stmt in fn.body:
            if isinstance(stmt, ast.Assign):
                d = _expr_delays(stmt.value, env)
                for t in stmt.targets:
                    if isinstance(t, ast.Name):
                        env[t.id] = d
            elif isinstance(stmt, ast.Return):
                positive_output_delays.update(_expr_delays(stmt.value, env))

    return {
        "clean": len(negative_shifts) == 0,
        "negative_lookahead_shifts": sorted(set(negative_shifts)),
        "positive_output_delays": sorted(positive_output_delays),
        "functions_scanned": [f.name for f in fns],
    }


def validate_paper_portfolio_edge(initial_capital: float = 100000.0) -> Dict[str, Any]:
    """
    Runs Monte Carlo, Bootstrap Sharpe CI, Walk-Forward Consistency, and Cost Sensitivity
    across closed Paper Trades in the database.
    """
    from paper_trading_engine import get_db_connection

    conn = get_db_connection()
    rows = conn.execute(
        "SELECT id, symbol, strategy_name, horizon, entry_price, exit_price, quantity, "
        "COALESCE(net_pnl, 0.0) AS net_pnl, COALESCE(pnl_percent, 0.0) AS pnl_pct, "
        "COALESCE(timestamp, '') AS entry_ts, COALESCE(exit_time, '') AS exit_ts "
        "FROM paper_trades WHERE status != 'OPEN' AND COALESCE(trade_type, 'PAPER') != 'TEST' "
        "ORDER BY COALESCE(exit_time, timestamp) ASC"
    ).fetchall()
    conn.close()

    if not rows:
        return {"status": "empty", "message": "No closed paper trades yet to run statistical validation."}

    pnls = [float(r[7]) for r in rows]
    ret_fracs = [float(r[8]) / 100.0 for r in rows]
    trades_payload = [
        {
            "entry_price": float(r[4] or 0.0),
            "exit_price": float(r[5] or 0.0),
            "quantity": int(r[6] or 0),
            "horizon": str(r[3] or "swing"),
        }
        for r in rows
        if float(r[4] or 0.0) > 0 and float(r[5] or 0.0) > 0 and int(r[6] or 0) > 0
    ]

    eq_vals = [initial_capital]
    for p in pnls:
        eq_vals.append(max(1.0, eq_vals[-1] + p))
    labels = ["start"] + [str(r[10] or r[9] or f"T{i+1}")[:10] for i, r in enumerate(rows)]
    eq_series = pd.Series(eq_vals[1:], index=labels[1:])

    return {
        "status": "ok",
        "closed_trades_count": len(rows),
        "total_net_pnl_inr": round(sum(pnls), 2),
        "monte_carlo": monte_carlo_test(pnls, initial_capital=initial_capital, n_simulations=500, bars_per_year=50),
        "bootstrap_sharpe": bootstrap_sharpe_ci(ret_fracs, is_equity=False, n_bootstrap=500, bars_per_year=50),
        "walk_forward_consistency": walk_forward_consistency(eq_series, n_windows=min(4, max(1, len(rows) // 3)), bars_per_year=50, initial_capital=initial_capital),
        "cost_sensitivity": cost_sensitivity_analysis(trades_payload, initial_capital=initial_capital),
    }


def backtest_ma_crossover_vs_buyhold(
    symbol: str = "NIFTYBEES.NS",
    *,
    fast: int = 20,
    slow: int = 50,
    start_date: str = "2024-01-01",
    end_date: str = "2024-12-31",
    cost_bps: float = 20.0,
    bars_per_year: int = NSE_BARS_PER_YEAR,
    df: Optional[pd.DataFrame] = None,
) -> Dict[str, Any]:
    """
    Causal 20/50 (configurable) SMA crossover backtest vs Buy-and-Hold over [start_date, end_date].
    Includes warmup bars prior to start_date so moving averages are live from bar 1 of the window,
    and executes transitions strictly on the NEXT bar (signal.shift(1)) to eliminate lookahead.
    """
    raw_df = df
    source_used = "supplied"
    if raw_df is None:
        sym = symbol.strip().upper()
        # Support Vibe-Trading style BTC-USDT mapping cleanly to BTC-USD
        if sym == "BTC-USDT":
            sym = "BTC-USD"
            bars_per_year = 365
        elif not sym.endswith((".NS", ".BO", "-USD")) and not sym.startswith("^"):
            sym = f"{sym}.NS"

        start_dt = pd.Timestamp(start_date) - pd.Timedelta(days=slow * 3 + 30)
        end_dt = pd.Timestamp(end_date) + pd.Timedelta(days=3)
        try:
            if sym.endswith("-USD"):
                import yfinance as yf
                raw_df = yf.Ticker(sym).history(start=start_dt.strftime("%Y-%m-%d"), end=end_dt.strftime("%Y-%m-%d"))
                source_used = "yfinance"
            else:
                from angel_data_client import fetch_ohlcv_angel_first
                span_days = max(120, int((pd.Timestamp.now() - start_dt).days) + 30)
                raw_df = fetch_ohlcv_angel_first(sym, days=span_days)
                source_used = "angel_first"
        except Exception as exc:
            return {"status": "error", "symbol": symbol, "error": str(exc)}

    if raw_df is None or raw_df.empty or "Close" not in raw_df:
        return {"status": "error", "symbol": symbol, "error": f"No OHLCV data for {symbol}"}

    close = raw_df["Close"].squeeze().dropna().astype(float)
    close.index = pd.to_datetime(close.index).tz_localize(None).normalize()
    close = close[~close.index.duplicated(keep="last")].sort_index()

    ma_fast = close.rolling(window=fast, min_periods=fast).mean()
    ma_slow = close.rolling(window=slow, min_periods=slow).mean()
    signal = (ma_fast > ma_slow).astype(float)
    # Strict causal next-bar holding weight
    pos = signal.shift(1).fillna(0.0)

    win_mask = (close.index >= pd.Timestamp(start_date)) & (close.index <= pd.Timestamp(end_date))
    c_win = close.loc[win_mask]
    p_win = pos.loc[win_mask]
    if len(c_win) < 10:
        return {"status": "error", "symbol": symbol, "error": f"Fewer than 10 bars in [{start_date}, {end_date}]"}

    asset_ret = c_win.pct_change(fill_method=None).fillna(0.0)
    turnover = p_win.diff().abs().fillna(p_win.iloc[0])
    fee_rate = float(cost_bps) / 10000.0
    strat_ret = (p_win * asset_ret) - (turnover * fee_rate)

    def _stats(r: pd.Series) -> Dict[str, Any]:
        eq = (1.0 + r).cumprod()
        peak = eq.cummax()
        dd = (eq - peak) / peak
        total_ret = float(eq.iloc[-1] - 1.0)
        max_dd = float(dd.min())
        sharpe = _sharpe(r.to_numpy(dtype=float), bars_per_year=bars_per_year)
        trough_dt = str(dd.idxmin())[:10]
        return {
            "total_return_pct": _finite(round(total_ret * 100.0, 2)),
            "max_drawdown_pct": _finite(round(max_dd * 100.0, 2)),
            "max_drawdown_date": trough_dt,
            "sharpe_ratio": _finite(round(sharpe, 3)),
            "final_value_1l_inr": _finite(round(100000.0 * float(eq.iloc[-1]), 2)),
        }

    strat_stats = _stats(strat_ret)
    bh_stats = _stats(asset_ret)

    # Count completed round-trip crossovers
    entries = int(((p_win == 1.0) & (p_win.shift(1).fillna(0.0) == 0.0)).sum())
    exits = int(((p_win == 0.0) & (p_win.shift(1).fillna(0.0) == 1.0)).sum())
    time_in_mkt = float(p_win.mean() * 100.0)

    return {
        "status": "ok",
        "symbol": symbol.upper(),
        "source": source_used,
        "window": {"start": str(c_win.index[0])[:10], "end": str(c_win.index[-1])[:10], "bars": int(len(c_win))},
        "parameters": {"fast_sma": fast, "slow_sma": slow, "cost_bps_per_side": cost_bps, "bars_per_year": bars_per_year},
        "strategy": {
            **strat_stats,
            "entries": entries,
            "exits": exits,
            "time_in_market_pct": round(time_in_mkt, 1),
        },
        "buy_and_hold": bh_stats,
        "comparison": {
            "excess_return_pct": round((strat_stats["total_return_pct"] or 0.0) - (bh_stats["total_return_pct"] or 0.0), 2),
            "drawdown_reduction_pct": round((strat_stats["max_drawdown_pct"] or 0.0) - (bh_stats["max_drawdown_pct"] or 0.0), 2),
        },
    }

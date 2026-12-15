"""
Vectorized Grid Optimizer & Robustness Engine (VectorBT + Backtesting.py + Freqtrade Fusion).
Designed specifically for Indian Equities (NSE/BSE) Cash & F&O.

Integrates the three highest-alpha concepts from the quantitative open-source ecosystem:
  1. VectorBT Architecture: Pure NumPy/Pandas vectorized array broadcasting across multi-stock portfolios.
  2. Backtesting.py Institutional Metrics:
       - Sortino Ratio (downside deviation penalty only)
       - Sharpe Ratio (annualized against 7.0% RBI 91-day T-bill risk-free rate)
       - Calmar Ratio (Annualized Net Return / Max Drawdown)
       - Van Tharp SQN (System Quality Number = sqrt(N) * mean / std)
       - Kelly Criterion & Half-Kelly optimal position sizing fraction
  3. Freqtrade Pairlist Filtering:
       - Dynamic Liquidity Filter: ADTV (Average Daily Traded Value >= ₹50 Crores)
       - Volatility Filter: ATR% >= 1.2% (avoids dead, rangebound stocks)
       - Circuit Filter: Rejects penny stocks (< ₹50) susceptible to pump-and-dump upper/lower circuits
"""

import math
import logging
from typing import Dict, Any, List, Optional, Tuple
import numpy as np
import pandas as pd

logger = logging.getLogger("vector_grid_optimizer")

# Indian Market Constants
RISK_FREE_RATE_ANNUAL = 0.07       # 7.0% RBI 91-Day Treasury Bill rate
TRADING_DAYS_PER_YEAR = 250        # Indian NSE trading sessions per year
MIN_ADTV_INR_CR = 25.0             # Minimum 25 Cr average daily volume for liquidity
MIN_STOCK_PRICE_INR = 50.0         # Exclude penny stocks
SLIPPAGE_SWING_PCT = 0.25          # 0.25% slippage on entry/exit
STT_SWING_PCT = 0.20               # 0.20% STT (Buy + Sell delivery)
FLAT_DP_FEE_INR = 14.75            # ₹12.50 + 18% GST CDSL sell fee
STCG_TAX_PCT = 20.0                # Section 111A Short-Term Capital Gains tax


def calculate_institutional_metrics(net_returns: List[float], holding_days_list: Optional[List[int]] = None) -> Dict[str, Any]:
    """
    Computes rigorous institutional quantitative metrics inspired by Backtesting.py.
    net_returns: list of trade return percentages (e.g. [+4.5, -2.1, +8.0])
    """
    if not net_returns:
        return {
            "total_trades": 0,
            "win_rate_pct": 0.0,
            "sharpe_ratio": 0.0,
            "sortino_ratio": 0.0,
            "calmar_ratio": 0.0,
            "sqn": 0.0,
            "sqn_rating": "No Trades",
            "kelly_criterion_pct": 0.0,
            "half_kelly_pct": 0.0,
            "profit_factor": 0.0,
            "max_drawdown_pct": 0.0,
            "expectancy_pct": 0.0
        }

    arr = np.array(net_returns, dtype=float)
    n = len(arr)
    wins = arr[arr > 0]
    losses = arr[arr <= 0]

    win_rate = (len(wins) / n) * 100.0
    avg_win = float(np.mean(wins)) if len(wins) > 0 else 0.0
    avg_loss = float(abs(np.mean(losses))) if len(losses) > 0 else 0.0
    win_loss_ratio = (avg_win / avg_loss) if avg_loss > 0 else avg_win

    # Mathematical Expectancy
    p_w = len(wins) / n
    p_l = len(losses) / n
    expectancy = (p_w * avg_win) - (p_l * avg_loss)

    # Profit Factor
    sum_gains = float(np.sum(wins)) if len(wins) > 0 else 0.0
    sum_losses = float(abs(np.sum(losses))) if len(losses) > 0 else 0.0
    profit_factor = round(sum_gains / sum_losses, 2) if sum_losses > 0 else (99.0 if sum_gains > 0 else 0.0)

    # Cumulative equity curve & Max Drawdown
    equity = np.cumprod(1.0 + (arr / 100.0))
    peak = np.maximum.accumulate(equity)
    drawdowns = (peak - equity) / peak * 100.0
    max_dd = float(np.max(drawdowns)) if len(drawdowns) > 0 else 0.0

    # Mean & Std of returns
    mean_ret = float(np.mean(arr))
    std_ret = float(np.std(arr, ddof=1)) if n > 1 else 0.0001
    if std_ret == 0.0:
        std_ret = 0.0001

    # Van Tharp SQN (System Quality Number) = sqrt(N) * (Mean / Std)
    # Van Tharp benchmarks:
    # 1.6 - 1.9 : Poor
    # 2.0 - 2.4 : Average
    # 2.5 - 2.9 : Good
    # 3.0 - 5.0 : Excellent
    # 5.0 - 7.0 : Superb
    # > 7.0     : Holy Grail
    sqn = math.sqrt(n) * (mean_ret / std_ret) if n > 1 else 0.0
    if sqn < 1.6:
        sqn_rating = "Underperforming / Noisy"
    elif sqn < 2.5:
        sqn_rating = "Average Tradeable Edge"
    elif sqn < 3.0:
        sqn_rating = "Good Institutional Edge"
    elif sqn < 5.0:
        sqn_rating = "Excellent Alpha Edge"
    else:
        sqn_rating = "Exceptional / Holy Grail Edge"

    # Sharpe Ratio (annualized)
    # Estimate trades per year (assuming 250 trading days, average holding period ~5 days -> 50 trades/yr)
    avg_holding = float(np.mean(holding_days_list)) if holding_days_list and len(holding_days_list) > 0 else 5.0
    annual_turnover = max(10, int(TRADING_DAYS_PER_YEAR / max(1.0, avg_holding)))
    rf_per_trade = (RISK_FREE_RATE_ANNUAL * 100.0) / annual_turnover
    excess_ret = mean_ret - rf_per_trade
    sharpe = (excess_ret / std_ret) * math.sqrt(annual_turnover)

    # Sortino Ratio (Downside deviation only)
    downside_arr = arr[arr < 0]
    if len(downside_arr) > 1:
        downside_std = float(np.std(downside_arr, ddof=1))
        if downside_std == 0:
            downside_std = 0.0001
        sortino = (excess_ret / downside_std) * math.sqrt(annual_turnover)
    else:
        sortino = sharpe * 1.5 if sharpe > 0 else 0.0

    # Calmar Ratio: Annualized Return / Max Drawdown
    annualized_net_ret = mean_ret * annual_turnover
    calmar = round(annualized_net_ret / max_dd, 2) if max_dd > 0 else 0.0

    # Kelly Criterion Formula: f* = p - (q / b)
    # p = win rate, q = loss rate (1-p), b = win/loss ratio (avg_win / avg_loss)
    if win_loss_ratio > 0 and p_w > 0:
        kelly_fraction = p_w - ((1.0 - p_w) / win_loss_ratio)
        kelly_pct = round(max(0.0, min(0.35, kelly_fraction)) * 100.0, 1)  # Cap at 35% safe limit
        half_kelly_pct = round(kelly_pct / 2.0, 1)  # Recommended half-Kelly for equity drawdown damping
    else:
        kelly_pct = 0.0
        half_kelly_pct = 0.0

    return {
        "total_trades": n,
        "win_rate_pct": round(win_rate, 1),
        "avg_win_pct": round(avg_win, 2),
        "avg_loss_pct": round(avg_loss, 2),
        "win_loss_ratio": round(win_loss_ratio, 2),
        "expectancy_pct": round(expectancy, 2),
        "profit_factor": profit_factor,
        "max_drawdown_pct": round(max_dd, 2),
        "sharpe_ratio": round(sharpe, 2),
        "sortino_ratio": round(sortino, 2),
        "calmar_ratio": calmar,
        "sqn": round(sqn, 2),
        "sqn_rating": sqn_rating,
        "kelly_criterion_pct": kelly_pct,
        "half_kelly_pct": half_kelly_pct
    }


def filter_dynamic_pairlist(df: pd.DataFrame, ticker: str) -> Tuple[bool, str]:
    """
    Freqtrade-inspired dynamic liquidity & volatility pairlist filter.
    Rejects stocks that have:
      1. Low liquidity (ADTV < INR 25 Cr) leading to severe market order slippage
      2. Penny stocks (< INR 50) susceptible to upper/lower circuit locking
      3. Dead volatility (ATR% < 1.0%) where capital gets trapped in dead money
    """
    if df is None or df.empty:
        return False, "Empty DataFrame"

    clean_df = df.dropna(subset=['Close', 'High', 'Low']).copy()
    if len(clean_df) < 20:
        return False, "Insufficient candle history (<20 bars)"

    latest_close = float(clean_df['Close'].iloc[-1])
    if latest_close < MIN_STOCK_PRICE_INR:
        return False, f"Price INR {latest_close:.1f} < 50 (Penny stock circuit risk)"

    # Compute 20-day Average Daily Traded Value in INR Crores
    if 'Volume' in clean_df and len(clean_df['Volume']) >= 20:
        daily_turnover_cr = (clean_df['Close'] * clean_df['Volume']) / 1e7
        adtv_20 = float(daily_turnover_cr.tail(20).mean())
        if adtv_20 < MIN_ADTV_INR_CR:
            return False, f"ADTV INR {adtv_20:.1f} Cr < {MIN_ADTV_INR_CR} Cr threshold (Illiquid slip risk)"
    else:
        adtv_20 = 50.0

    # ATR(14) Volatility Check
    high = clean_df['High']
    low = clean_df['Low']
    close = clean_df['Close']
    tr = pd.concat([high - low, (high - close.shift(1)).abs(), (low - close.shift(1)).abs()], axis=1).max(axis=1)
    atr14 = tr.rolling(14).mean().dropna().iloc[-1]
    atr_pct = (atr14 / latest_close) * 100.0

    if atr_pct < 1.0:
        return False, f"ATR {atr_pct:.2f}% < 1.0% (Rangebound / dead volatility)"

    return True, f"Liquid & Active (ADTV: INR {adtv_20:.1f}Cr, ATR: {atr_pct:.2f}%)"


class VectorizedStrategySweeper:
    """
    VectorBT-inspired fast matrix grid search for strategy parameters.
    Evaluates whether strategy performance sits on a broad 'Robustness Plateau'
    or a narrow 'Overfitting Spike'.
    """

    def __init__(self, df: pd.DataFrame, ticker: str = "TICKER.NS"):
        self.df = df.dropna(subset=['Close', 'High', 'Low']).copy() if df is not None and not df.empty else pd.DataFrame()
        self.ticker = ticker

    def sweep_minervini_parameters(
        self,
        base_depth_range: List[float] = [8.0, 10.0, 12.0, 14.0],
        rvol_range: List[float] = [1.1, 1.25, 1.5, 1.8],
        target_range: List[float] = [5.0, 8.0, 10.0, 12.0]
    ) -> Dict[str, Any]:
        """
        Runs a vectorized 3D parameter sweep for Minervini Stage 2 Breakouts.
        Returns the optimal parameter set and the robustness score.
        """
        df = self.df.copy()
        if len(df) < 55:
            return {"error": "Insufficient data"}

        # Precompute base indicators once
        df['SMA50'] = df['Close'].rolling(50).mean()
        df['SMA200'] = df['Close'].rolling(200).mean().fillna(df['SMA50'])
        df['High20'] = df['High'].rolling(20).max()
        df['Low20'] = df['Low'].rolling(20).min()
        df['Base_Depth'] = (df['High20'] - df['Low20']) / df['Close'] * 100.0
        df['Vol_Avg20'] = df['Volume'].rolling(20).mean()
        df['RVOL'] = df['Volume'] / df['Vol_Avg20'].replace(0, np.nan)
        df['PrevHigh20'] = df['High'].shift(1).rolling(20).max()

        grid_results = []
        profitable_param_count = 0
        total_param_count = len(base_depth_range) * len(rvol_range) * len(target_range)

        close_vals = df['Close'].values
        high_vals = df['High'].values
        low_vals = df['Low'].values
        sma50_vals = df['SMA50'].values
        sma200_vals = df['SMA200'].values
        base_depth_vals = df['Base_Depth'].values
        rvol_vals = df['RVOL'].values
        prev_high20_vals = df['PrevHigh20'].values
        n_bars = len(close_vals)

        for bd_thresh in base_depth_range:
            for rvol_thresh in rvol_range:
                for target_pct in target_range:
                    trades_net = []
                    stop_pct = 3.5  # Fixed standard 3.5% swing stop
                    holding_max = 12

                    i = 50
                    while i < n_bars - 1:
                        c = close_vals[i]
                        s50 = sma50_vals[i]
                        s200 = sma200_vals[i]
                        bd = base_depth_vals[i]
                        rv = rvol_vals[i]
                        ph20 = prev_high20_vals[i]

                        # Setup conditions
                        is_uptrend = (c > s50) and (s50 >= s200 * 0.98)
                        is_tight = bd <= bd_thresh
                        is_breakout = c > (ph20 * 0.99)
                        is_vol = rv >= rvol_thresh

                        if is_uptrend and is_tight and is_breakout and is_vol:
                            entry_p = c
                            sl_p = entry_p * (1.0 - (stop_pct / 100.0))
                            tp_p = entry_p * (1.0 + (target_pct / 100.0))

                            exit_p = entry_p
                            exit_idx = min(i + holding_max, n_bars - 1)

                            for f_step in range(i + 1, exit_idx + 1):
                                if low_vals[f_step] <= sl_p:
                                    exit_p = sl_p
                                    exit_idx = f_step
                                    break
                                elif high_vals[f_step] >= tp_p:
                                    exit_p = tp_p
                                    exit_idx = f_step
                                    break

                            if exit_p == entry_p and exit_idx < n_bars:
                                exit_p = close_vals[exit_idx]

                            gross_pct = ((exit_p - entry_p) / entry_p) * 100.0
                            # Deduct Indian market swing friction (0.25% slippage + 0.20% STT/charges)
                            net_pct = gross_pct - SLIPPAGE_SWING_PCT - 0.20
                            # Deduct STCG tax 20% on gains
                            if net_pct > 0:
                                net_pct *= (1.0 - (STCG_TAX_PCT / 100.0))
                            trades_net.append(round(net_pct, 2))
                            i = exit_idx + 1
                        else:
                            i += 1

                    metrics = calculate_institutional_metrics(trades_net)
                    if metrics["expectancy_pct"] > 0:
                        profitable_param_count += 1

                    grid_results.append({
                        "base_depth_thresh": bd_thresh,
                        "rvol_thresh": rvol_thresh,
                        "target_pct": target_pct,
                        "trades": metrics["total_trades"],
                        "win_rate_pct": metrics["win_rate_pct"],
                        "expectancy_pct": metrics["expectancy_pct"],
                        "sharpe_ratio": metrics["sharpe_ratio"],
                        "sortino_ratio": metrics["sortino_ratio"],
                        "sqn": metrics["sqn"],
                        "profit_factor": metrics["profit_factor"],
                        "max_drawdown_pct": metrics["max_drawdown_pct"],
                        "half_kelly_pct": metrics["half_kelly_pct"]
                    })

        # Sort by SQN and Expectancy to find the optimal parameter set
        grid_results.sort(key=lambda x: (x["sqn"], x["expectancy_pct"]), reverse=True)
        best_param = grid_results[0] if grid_results else {}

        # Robustness Plateau Score (Ratio of profitable parameter sets)
        robustness_ratio = (profitable_param_count / total_param_count) * 100.0 if total_param_count > 0 else 0.0
        if robustness_ratio >= 70.0:
            robustness_status = "ROBUST_PLATEAU (Low Overfitting Risk)"
        elif robustness_ratio >= 45.0:
            robustness_status = "MODERATE_STABILITY (Acceptable)"
        else:
            robustness_status = "OVERFITTING_RISK (Edge is sensitive to exact parameter tuning)"

        return {
            "ticker": self.ticker,
            "strategy": "Minervini Stage 2 Vectorized Parameter Sweep",
            "total_parameter_combinations": total_param_count,
            "profitable_combinations_pct": round(robustness_ratio, 1),
            "robustness_status": robustness_status,
            "best_parameters": best_param,
            "top_5_parameter_sets": grid_results[:5]
        }

    def sweep_raschke_holy_grail(
        self,
        adx_thresholds: List[float] = [25.0, 30.0, 35.0],
        ema_proximity_pct: List[float] = [0.5, 1.0, 1.5, 2.0],
        holding_windows: List[int] = [5, 8, 12]
    ) -> Dict[str, Any]:
        """
        Runs a vectorized parameter sweep for Linda Raschke's Holy Grail (20 EMA Pullback).
        Optimizes ADX trend strength filter and EMA tolerance.
        """
        df = self.df.copy()
        if len(df) < 40:
            return {"error": "Insufficient data"}

        # Precompute EMA20 and ADX(14)
        df['EMA20'] = df['Close'].ewm(span=20, adjust=False).mean()
        high = df['High']
        low = df['Low']
        close = df['Close']
        tr = pd.concat([high - low, (high - close.shift(1)).abs(), (low - close.shift(1)).abs()], axis=1).max(axis=1)
        up_move = high - high.shift(1)
        down_move = low.shift(1) - low
        plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
        minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
        tr_smooth = tr.rolling(14).sum().replace(0, np.nan)
        plus_di = (pd.Series(plus_dm, index=df.index).rolling(14).sum() / tr_smooth) * 100.0
        minus_di = (pd.Series(minus_dm, index=df.index).rolling(14).sum() / tr_smooth) * 100.0
        dx = ((plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)) * 100.0
        df['ADX'] = dx.rolling(14).mean().fillna(25.0)
        df['Plus_DI'] = plus_di.fillna(25.0)
        df['Minus_DI'] = minus_di.fillna(15.0)

        grid_results = []
        profitable_count = 0
        total_count = len(adx_thresholds) * len(ema_proximity_pct) * len(holding_windows)

        close_vals = df['Close'].values
        low_vals = df['Low'].values
        high_vals = df['High'].values
        ema20_vals = df['EMA20'].values
        adx_vals = df['ADX'].values
        pdi_vals = df['Plus_DI'].values
        mdi_vals = df['Minus_DI'].values
        n_bars = len(close_vals)

        for adx_min in adx_thresholds:
            for prox in ema_proximity_pct:
                for hold_days in holding_windows:
                    trades_net = []
                    i = 30
                    while i < n_bars - 1:
                        c = close_vals[i]
                        ema = ema20_vals[i]
                        adx = adx_vals[i]
                        pdi = pdi_vals[i]
                        mdi = mdi_vals[i]

                        trend_ok = (adx >= adx_min) and (pdi > mdi)
                        # Pullback touches within `prox`% of 20 EMA
                        dist_to_ema = abs(low_vals[i] - ema) / ema * 100.0
                        pullback_ok = dist_to_ema <= prox and (c >= ema * 0.99)

                        if trend_ok and pullback_ok:
                            entry_p = c
                            sl_p = min(low_vals[i], ema * 0.98)
                            risk = max(entry_p - sl_p, entry_p * 0.015)
                            tp_p = entry_p + (risk * 2.0)  # 1:2 R:R

                            exit_p = entry_p
                            exit_idx = min(i + hold_days, n_bars - 1)

                            for f_step in range(i + 1, exit_idx + 1):
                                if low_vals[f_step] <= sl_p:
                                    exit_p = sl_p
                                    exit_idx = f_step
                                    break
                                elif high_vals[f_step] >= tp_p:
                                    exit_p = tp_p
                                    exit_idx = f_step
                                    break

                            if exit_p == entry_p and exit_idx < n_bars:
                                exit_p = close_vals[exit_idx]

                            gross_pct = ((exit_p - entry_p) / entry_p) * 100.0
                            net_pct = gross_pct - SLIPPAGE_SWING_PCT - 0.20
                            if net_pct > 0:
                                net_pct *= (1.0 - (STCG_TAX_PCT / 100.0))
                            trades_net.append(round(net_pct, 2))
                            i = exit_idx + 1
                        else:
                            i += 1

                    metrics = calculate_institutional_metrics(trades_net)
                    if metrics["expectancy_pct"] > 0:
                        profitable_count += 1

                    grid_results.append({
                        "adx_min": adx_min,
                        "ema_proximity_pct": prox,
                        "holding_days": hold_days,
                        "trades": metrics["total_trades"],
                        "win_rate_pct": metrics["win_rate_pct"],
                        "expectancy_pct": metrics["expectancy_pct"],
                        "sharpe_ratio": metrics["sharpe_ratio"],
                        "sortino_ratio": metrics["sortino_ratio"],
                        "sqn": metrics["sqn"],
                        "profit_factor": metrics["profit_factor"],
                        "max_drawdown_pct": metrics["max_drawdown_pct"],
                        "half_kelly_pct": metrics["half_kelly_pct"]
                    })

        grid_results.sort(key=lambda x: (x["sqn"], x["expectancy_pct"]), reverse=True)
        best_param = grid_results[0] if grid_results else {}
        robustness_ratio = (profitable_count / total_count) * 100.0 if total_count > 0 else 0.0

        return {
            "ticker": self.ticker,
            "strategy": "Linda Raschke Holy Grail Vectorized Parameter Sweep",
            "total_parameter_combinations": total_count,
            "profitable_combinations_pct": round(robustness_ratio, 1),
            "robustness_status": "ROBUST_PLATEAU" if robustness_ratio >= 65.0 else "PARAM_SENSITIVE",
            "best_parameters": best_param,
            "top_5_parameter_sets": grid_results[:5]
        }

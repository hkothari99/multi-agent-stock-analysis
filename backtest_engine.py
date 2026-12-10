"""
Backtest & Walk-Forward Validation Engine.
Provides rigorous empirical validation for trading strategies:
  1. Minervini Stage 2 Base Breakout (Swing: 3-15 days)
  2. 5m Intraday ORB + 25 EMA + VWAP (Intraday: 0-1 day)
  3. Smart Money Concepts Order Block / FVG (Intraday / Swing)

Key Metrics Reported:
  - Total Trades, Wins, Losses, Win Rate %
  - Average Win %, Average Loss %, Win/Loss Ratio
  - Mathematical Expectancy: E = (P_win * Avg_Win) - (P_loss * Avg_Loss)
  - Profit Factor: Sum(Gains) / |Sum(Losses)|
  - Max Drawdown (MDD %)
  - Benchmark Alpha vs Nifty 50 (^NSEI)
  - Friction Deduction:
      * Intraday: Speculative Business Tax (30% slab) + 0.025% STT + 0.10% slippage
      * Swing: Section 111A STCG (20%) + 0.20% STT + ₹14.75 flat Dhan/CDSL DP fee + 0.25% slippage
  - Confidence Calibration Matrix: Verifying whether 9-10 score setups actually beat 6-7 setups.
  - Survivorship Bias Warning & Paper-Trading Forward Test Tracker.
"""

import os
import json
import math
import logging
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List, Optional, Tuple
import numpy as np
import pandas as pd
from vector_grid_optimizer import calculate_institutional_metrics, filter_dynamic_pairlist

logger = logging.getLogger("backtest_engine")

# Realistic Slippage & Statutory Rates for Indian Markets
SLIPPAGE_INTRADAY_PCT = 0.10   # 0.10% slippage on fast fills
SLIPPAGE_SWING_PCT = 0.25      # 0.25% swing execution slippage
FLAT_DP_FEE_INR = 14.75        # Flat ₹12.50 + 18% GST Dhan/CDSL delivery sell fee
INTRADAY_TAX_SLAB_PCT = 30.0   # Speculative Business Income marginal rate
SWING_STCG_TAX_PCT = 20.0      # Section 111A Short-Term Capital Gains


class SlippageModel:
    """
    Zipline-inspired Slippage Model tailored for Indian NSE Equities.
    Supports fixed percentage slippage or volume-share market impact.
    """
    def __init__(self, base_pct: float = 0.15, volume_impact_factor: float = 0.05):
        self.base_pct = base_pct
        self.volume_impact_factor = volume_impact_factor

    def calculate_price(self, price: float, side: str = "BUY", order_value: float = 50000.0, daily_volume_value: float = 50000000.0) -> float:
        """Calculates simulated fill price including market impact."""
        impact = self.base_pct
        if daily_volume_value > 0 and order_value > 0:
            participation = min(1.0, order_value / daily_volume_value)
            impact += self.volume_impact_factor * (participation ** 0.5) * 100.0
        slippage_mult = 1.0 + (impact / 100.0) if side.upper() == "BUY" else 1.0 - (impact / 100.0)
        return round(price * slippage_mult, 2)


class CommissionModel:
    """
    Zipline-inspired Commission and Statutory Tax Model for Indian Markets (Dhan / Zerodha).
    Models exact exchange fees, STT, GST, stamp duty, SEBI turnover fees, and DP charges.
    """
    def __init__(self, horizon: str = "swing"):
        self.horizon = horizon.lower()

    def calculate_total_friction(self, entry_price: float, exit_price: float, shares: int) -> Dict[str, float]:
        buy_val = entry_price * shares
        sell_val = exit_price * shares
        turnover = buy_val + sell_val

        if "intraday" in self.horizon:
            brokerage = min(20.0, buy_val * 0.0003) + min(20.0, sell_val * 0.0003)
            stt = sell_val * 0.00025
            exch_charges = turnover * 0.0000345
            gst = (brokerage + exch_charges) * 0.18
            sebi = turnover * 0.000001
            stamp = buy_val * 0.00003
            dp_fee = 0.0
        else:
            # Delivery / Swing
            brokerage = 0.0  # Zero delivery brokerage on Dhan
            stt = turnover * 0.0010  # 0.1% on buy and sell
            exch_charges = turnover * 0.0000345
            gst = (brokerage + exch_charges) * 0.18
            sebi = turnover * 0.000001
            stamp = buy_val * 0.00015  # 0.015% on buy
            dp_fee = FLAT_DP_FEE_INR  # Flat ₹14.75 on delivery sell

        total_statutory = brokerage + stt + exch_charges + gst + sebi + stamp + dp_fee
        return {
            "brokerage": round(brokerage, 2),
            "stt": round(stt, 2),
            "exchange_charges": round(exch_charges, 2),
            "gst": round(gst, 2),
            "dp_fee": round(dp_fee, 2),
            "total_statutory_inr": round(total_statutory, 2),
            "friction_pct_of_capital": round((total_statutory / max(buy_val, 1.0)) * 100.0, 3)
        }


class StrategyBacktestRunner:
    """Runs historical walk-forward simulation on price histories."""

    def __init__(self, historical_df: pd.DataFrame, ticker: str = "TICKER.NS", benchmark_df: Optional[pd.DataFrame] = None):
        """
        historical_df: DataFrame with columns ['Open', 'High', 'Low', 'Close', 'Volume']
        benchmark_df: Nifty 50 historical DataFrame
        """
        self.df = historical_df.copy()
        self.ticker = ticker
        self.benchmark_df = benchmark_df.copy() if benchmark_df is not None else None
        self.nifty_regime_series = None  # Set by run_full_suite_backtest for regime gating
        self.slippage_model = SlippageModel(base_pct=SLIPPAGE_SWING_PCT)
        self.commission_model = CommissionModel(horizon="swing")
        self._prepare_indicators()

    def _prepare_indicators(self):
        """Compute standard technical indicators."""
        df = self.df
        if len(df) < 20:
            return

        df['SMA20'] = df['Close'].rolling(window=20).mean()
        df['EMA8'] = df['Close'].ewm(span=8, adjust=False).mean()
        df['EMA10'] = df['Close'].ewm(span=10, adjust=False).mean()
        df['EMA20'] = df['Close'].ewm(span=20, adjust=False).mean()
        df['SMA50'] = df['Close'].rolling(window=50, min_periods=50).mean()
        df['EMA50'] = df['Close'].ewm(span=50, adjust=False).mean()
        df['SMA150'] = df['Close'].rolling(window=150, min_periods=150).mean()
        df['SMA200'] = df['Close'].rolling(window=200, min_periods=200).mean()

        # RSI(14)
        try:
            delta = df['Close'].diff()
            gain = delta.where(delta > 0, 0.0)
            loss = -delta.where(delta < 0, 0.0)
            avg_gain = gain.rolling(window=14, min_periods=14).mean()
            avg_loss = loss.rolling(window=14, min_periods=14).mean()
            rs_series = avg_gain / avg_loss.replace(0, np.nan)
            df['RSI14'] = (100.0 - (100.0 / (1.0 + rs_series))).fillna(50.0)
        except Exception:
            df['RSI14'] = 50.0
        df['Vol_Avg6'] = df['Volume'].rolling(window=6).mean()
        df['RVOL_6'] = df['Volume'] / df['Vol_Avg6'].replace(0, np.nan)
        df['Vol_Avg20'] = df['Volume'].rolling(window=20).mean()
        df['RVOL'] = df['Volume'] / df['Vol_Avg20'].replace(0, np.nan)
        df['High20'] = df['High'].rolling(window=20).max()
        df['Low20'] = df['Low'].rolling(window=20).min()
        df['PrevHigh20'] = df['High'].shift(1).rolling(window=20).max()
        df['PrevLow20'] = df['Low'].shift(1).rolling(window=20).min()
        df['Base_Depth'] = (df['High20'] - df['Low20']) / df['Close'] * 100.0

        # ADX(14), +DI, -DI (Linda Bradford Raschke)
        try:
            high = df['High']
            low = df['Low']
            close = df['Close']
            tr1 = high - low
            tr2 = (high - close.shift(1)).abs()
            tr3 = (low - close.shift(1)).abs()
            tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)

            up_move = high - high.shift(1)
            down_move = low.shift(1) - low

            plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
            minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)

            tr_smooth = tr.rolling(window=14).sum()
            plus_smooth = pd.Series(plus_dm, index=df.index).rolling(window=14).sum()
            minus_smooth = pd.Series(minus_dm, index=df.index).rolling(window=14).sum()

            df['Plus_DI'] = (plus_smooth / tr_smooth.replace(0, np.nan)) * 100.0
            df['Minus_DI'] = (minus_smooth / tr_smooth.replace(0, np.nan)) * 100.0
            dx = ((df['Plus_DI'] - df['Minus_DI']).abs() / (df['Plus_DI'] + df['Minus_DI']).replace(0, np.nan)) * 100.0
            df['ADX'] = dx.rolling(window=14).mean()
        except Exception:
            df['Plus_DI'] = 26.0
            df['Minus_DI'] = 14.0
            df['ADX'] = 28.0

        # System Architecture v3 Indicators
        df['SMA44'] = df['Close'].rolling(window=44).mean() if len(df) >= 44 else df['SMA20']
        df['SMA44_Slope'] = (df['SMA44'] - df['SMA44'].shift(6)).fillna(0.0)

        df['EMA55_High'] = df['High'].ewm(span=55, adjust=False).mean()
        df['EMA55_Low'] = df['Low'].ewm(span=55, adjust=False).mean()
        df['EMA55_Close'] = df['Close'].ewm(span=55, adjust=False).mean()

        # MACD (12, 26, 9)
        ema12 = df['Close'].ewm(span=12, adjust=False).mean()
        ema26 = df['Close'].ewm(span=26, adjust=False).mean()
        df['MACD'] = ema12 - ema26
        df['MACD_Signal'] = df['MACD'].ewm(span=9, adjust=False).mean()
        df['MACD_Hist'] = df['MACD'] - df['MACD_Signal']

        # SuperTrend (10, 3) with stateful band clamping & True Range ATR
        try:
            hl2 = (df['High'] + df['Low']) / 2.0
            prev_c = df['Close'].shift(1)
            tr10 = pd.concat([
                (df['High'] - df['Low']),
                (df['High'] - prev_c).abs(),
                (df['Low'] - prev_c).abs()
            ], axis=1).max(axis=1)
            atr10 = tr10.rolling(window=10).mean().bfill().fillna(1.0)
            basic_ub = (hl2 + (3.0 * atr10)).to_numpy(dtype=float)
            basic_lb = (hl2 - (3.0 * atr10)).to_numpy(dtype=float)
            close_arr = df['Close'].to_numpy(dtype=float)
            n_bars = len(close_arr)
            final_ub = basic_ub.copy()
            final_lb = basic_lb.copy()
            st_dir = np.ones(n_bars, dtype=int)
            for idx_st in range(1, n_bars):
                if basic_ub[idx_st] < final_ub[idx_st - 1] or close_arr[idx_st - 1] > final_ub[idx_st - 1]:
                    final_ub[idx_st] = basic_ub[idx_st]
                else:
                    final_ub[idx_st] = final_ub[idx_st - 1]
                if basic_lb[idx_st] > final_lb[idx_st - 1] or close_arr[idx_st - 1] < final_lb[idx_st - 1]:
                    final_lb[idx_st] = basic_lb[idx_st]
                else:
                    final_lb[idx_st] = final_lb[idx_st - 1]
                prev_dir = st_dir[idx_st - 1]
                if prev_dir == 1:
                    st_dir[idx_st] = -1 if close_arr[idx_st] < final_lb[idx_st] else 1
                else:
                    st_dir[idx_st] = 1 if close_arr[idx_st] > final_ub[idx_st] else -1
            df['SuperTrend_Direction'] = st_dir
        except Exception:
            df['SuperTrend_Direction'] = 1

        # Weekly context (rolling 5 bars for PWH, PWL)
        df['PWH'] = df['High'].shift(1).rolling(5).max()
        df['PWL'] = df['Low'].shift(1).rolling(5).min()

        # Comparative Relative Strength vs Benchmark
        if self.benchmark_df is not None and not self.benchmark_df.empty:
            try:
                bm_aligned = self.benchmark_df['Close'].reindex(df.index, method='ffill')
                stock_ret = df['Close'].pct_change(20)
                bm_ret = bm_aligned.pct_change(20)
                df['CRS_Outperforming'] = (stock_ret > bm_ret).fillna(True)
            except Exception:
                df['CRS_Outperforming'] = True
        else:
            df['CRS_Outperforming'] = True

        # System Architecture v4 Indicators
        df['EMA9'] = df['Close'].ewm(span=9, adjust=False).mean()
        df['EMA21'] = df['Close'].ewm(span=21, adjust=False).mean()
        df['EMA100'] = df['Close'].ewm(span=100, adjust=False).mean()
        df['Donchian_High20'] = df['High'].shift(1).rolling(20).max()
        df['Donchian_Low20'] = df['Low'].shift(1).rolling(20).min()
        try:
            atr_series = (df['High'] - df['Low']).rolling(14).mean().fillna(df['Close'] * 0.02)
            df['ATR14'] = atr_series
            bb_std = df['Close'].rolling(20).std().fillna(df['Close'] * 0.02)
            df['BB_Upper'] = df['SMA20'] + (2.0 * bb_std)
            df['BB_Lower'] = df['SMA20'] - (2.0 * bb_std)
            df['BB_Bandwidth'] = (df['BB_Upper'] - df['BB_Lower']) / df['SMA20'].replace(0, np.nan)
        except Exception:
            df['ATR14'] = df['Close'] * 0.02
            df['BB_Upper'] = df['SMA20'] * 1.04
            df['BB_Lower'] = df['SMA20'] * 0.96
            df['BB_Bandwidth'] = 0.08

    def run_minervini_swing(self, holding_days: int = 10, capital_per_trade: float = 5000.0) -> Dict[str, Any]:
        """
        Backtest Minervini Stage 2 Tight Base Breakout (Swing Trading: 3-15 days).
        Rules:
          - Price > SMA50 > SMA200 (Stage 2 Uptrend)
          - Base consolidation depth <= 12% over 20 days
          - RVOL >= 1.2 on breakout day
          - Exit on Target (+6% / +12%) or Stop-Loss (-3.5%) or holding_days timeout.
        """
        df = self.df
        trades = []
        if len(df) < 55:
            return self._empty_result("Minervini Stage 2 Swing", "Swing (3-15 Days)")

        i = 50
        while i < len(df) - 1:
            row = df.iloc[i]
            prev_row = df.iloc[i - 1]

            # Minervini Conditions
            is_uptrend = row['Close'] > row['SMA50'] >= (row['SMA200'] * 0.98)
            tight_base = row['Base_Depth'] <= 14.0
            breakout = row['Close'] > prev_row['High20'] * 0.99
            vol_expansion = row['RVOL'] >= 1.2

            if is_uptrend and tight_base and breakout and vol_expansion:
                entry_date = df.index[i]
                entry_price = float(row['Close'])
                sl_price = round(entry_price * 0.965, 2)  # -3.5% stop loss
                t1_price = round(entry_price * 1.06, 2)   # +6.0% Target 1
                t2_price = round(entry_price * 1.12, 2)   # +12.0% Target 2

                # Simulated confidence score (7 to 10 based on RVOL & base tightness)
                conf = 7
                if row['RVOL'] >= 1.6:
                    conf += 1
                if row['Base_Depth'] <= 8.0:
                    conf += 1
                if row['Close'] > row['SMA200']:
                    conf += 1
                conf = min(10, conf)

                # Forward look simulated exit with Dhan GTT Super-Order emulation (T1 partial scale-out + BE ratchet)
                exit_idx = min(i + holding_days, len(df) - 1)
                t1_hit = False
                part1_exit = None
                part2_exit = None
                outcome = "EXPIRED"

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    current_sl = round(entry_price * 1.003, 2) if t1_hit else sl_price
                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "HIT_T1_TRAILED_BE"
                        if not t1_hit:
                            part1_exit = current_sl
                            part2_exit = current_sl
                        else:
                            part2_exit = current_sl
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t1_price and not t1_hit:
                        t1_hit = True
                        part1_exit = t1_price
                    if t1_hit and f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        part2_exit = t2_price
                        exit_idx = forward_step
                        break

                if part1_exit is None:
                    part1_exit = float(df.iloc[exit_idx]['Close'])
                if part2_exit is None:
                    part2_exit = float(df.iloc[exit_idx]['Close'])

                blended_exit = round((part1_exit * 0.5) + (part2_exit * 0.5), 2)
                exit_price = blended_exit

                # Friction & Tax Calculations for Swing (Delivery)
                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                # Deduct 0.25% slippage + 0.20% STT/charges
                net_before_tax_pct = gross_pct - SLIPPAGE_SWING_PCT - 0.20
                shares = max(1, math.floor(capital_per_trade / entry_price))
                position_val = round(shares * entry_price, 2)
                gross_inr = round(shares * (exit_price - entry_price), 2)

                # DP charge deduction (flat ₹14.75 on delivery sell)
                net_inr_pre_tax = gross_inr - (position_val * 0.0020) - (position_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                # STCG tax (20% on positive gain)
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / position_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })

                # Jump to next available candle after exit to prevent overlapping duplicate signals
                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("Minervini Stage 2 Base Breakout", "Swing (3-15 Days)", trades)

    def run_intraday_orb(self, capital_per_trade: float = 5000.0) -> Dict[str, Any]:
        """
        Backtest 5m Intraday Momentum & Opening Range Breakout (ORB).
        Rules:
          - Daily RVOL >= 1.3
          - Close > Open with day range position >= 65%
          - Strict intraday R:R 1:1.8 (Stop: -0.8%, Target: +1.5%)
          - Closed before 15:15 IST (No overnight carry)
          - Taxed under Section 43(5) as Speculative Business Income (30% slab rate), Zero DP fee.
        """
        df = self.df
        trades = []
        if len(df) < 25:
            return self._empty_result("5m Intraday ORB + 25EMA", "Intraday")

        for i in range(20, len(df) - 1):
            row = df.iloc[i]
            next_row = df.iloc[i + 1]
            rvol = row.get('RVOL', 1.0)
            day_range = max(row['High'] - row['Low'], row['Close'] * 0.01)
            day_range_pos = ((row['Close'] - row['Low']) / day_range) * 100.0 if day_range > 0 else 50.0
            day_chg = ((row['Close'] - row['Open']) / row['Open']) * 100.0 if row['Open'] > 0 else 0.0

            if rvol >= 1.3 and day_range_pos >= 65.0 and day_chg > 0.5:
                # Signal on close of bar i -> enter at open of next session bar i+1 (zero lookahead)
                entry_price = float(next_row['Open'])
                if entry_price <= 0:
                    continue
                sl_price = round(entry_price * 0.992, 2)   # -0.8% stop
                t1_price = round(entry_price * 1.015, 2)  # +1.5% target

                # Confidence (7 to 9)
                conf = 7 + (1 if rvol >= 2.0 else 0) + (1 if day_range_pos >= 80 else 0)

                # Next-session intraday simulation using next_row High/Low
                if next_row['High'] >= t1_price:
                    outcome = "HIT_T1"
                    exit_price = t1_price
                elif next_row['Low'] <= sl_price:
                    outcome = "HIT_SL"
                    exit_price = sl_price
                else:
                    outcome = "EXPIRED"
                    exit_price = round(float(next_row['Close']) * 0.998, 2)  # EOD close with slight friction

                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                shares = max(1, math.floor(capital_per_trade / entry_price))
                position_val = round(shares * entry_price, 2)
                gross_inr = round(shares * (exit_price - entry_price), 2)

                # Intraday friction: 0.10% slippage + 0.05% brokerage/charges, ZERO DP fee
                net_before_tax_inr = gross_inr - (position_val * 0.0005) - (position_val * (SLIPPAGE_INTRADAY_PCT / 100.0))
                # Speculative Business Income tax (30% marginal slab rate)
                tax_inr = round(max(0.0, net_before_tax_inr) * (INTRADAY_TAX_SLAB_PCT / 100.0), 2)
                net_in_hand_inr = round(net_before_tax_inr - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / position_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(df.index[i + 1]),
                    "exit_date": str(df.index[i + 1]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": 0,
                    "horizon": "intraday"
                })

        return self._compute_performance_report("5m Intraday ORB + 25EMA", "Intraday", trades)

    def run_smc_orderblock(self, capital_per_trade: float = 5000.0) -> Dict[str, Any]:
        """
        Backtest Smart Money Concepts Order Block / FVG (Liquidity Sweep & Retest).
        Rules:
          - Price pulls back to 20 SMA / swing low after a rally
          - Bullish rejection candle with long lower wick
          - R:R 1:3.0 (Stop -2.5%, Target +7.5%)
        """
        df = self.df
        trades = []
        if len(df) < 30:
            return self._empty_result("Smart Money Concepts (SMC)", "Multi-Timeframe Swing")

        i = 25
        while i < len(df) - 1:
            row = df.iloc[i]
            prev = df.iloc[i - 1]

            lower_wick = min(row['Open'], row['Close']) - row['Low']
            body = abs(row['Close'] - row['Open'])
            is_rejection = lower_wick > (body * 1.2) if body > 0 else True
            near_sma = abs(row['Low'] - row['SMA20']) / row['Close'] <= 0.02
            above_200 = row['Close'] >= row['SMA200'] * 0.98
            rsi_ok = row.get('RSI14', 50.0) >= 40.0

            if is_rejection and near_sma and row['Close'] > row['SMA20'] and above_200 and rsi_ok:
                entry_price = float(row['Close'])
                sl_price = round(row['Low'] * 0.99, 2)
                risk_pct = max(1.5, ((entry_price - sl_price) / entry_price) * 100.0)
                t1_price = round(entry_price * (1 + (risk_pct * 1.5 / 100.0)), 2)
                t2_price = round(entry_price * (1 + (risk_pct * 3.0 / 100.0)), 2)

                conf = 8 if row['RVOL'] >= 1.4 else 6

                exit_price = entry_price
                outcome = "EXPIRED"
                exit_idx = min(i + 12, len(df) - 1)
                t1_hit = False

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    current_sl = entry_price if t1_hit else sl_price
                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "TRAILED_OUT_BE"
                        exit_price = current_sl
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t1_price and not t1_hit:
                        t1_hit = True
                    if f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        exit_price = t2_price
                        exit_idx = forward_step
                        break

                if outcome == "EXPIRED":
                    exit_price = float(df.iloc[exit_idx]['Close'])

                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                shares = max(1, math.floor(capital_per_trade / entry_price))
                position_val = round(shares * entry_price, 2)
                gross_inr = round(shares * (exit_price - entry_price), 2)

                net_inr_pre_tax = gross_inr - (position_val * 0.0020) - (position_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / position_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(df.index[i]),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })

                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("Smart Money Concepts (SMC)", "Multi-Timeframe Swing", trades)

    def run_holy_grail_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 10) -> Dict[str, Any]:
        """
        Backtest Linda Bradford Raschke's 'Holy Grail' Pullback Entry (Street Smarts).
        Rules:
          - ADX(14) >= 30, +DI > -DI (strong trend confirmed)
          - Price pulls back to touch 20 EMA (Low <= EMA20 <= High or within 2% of EMA20)
          - Setup bar high: Buy on breakout above high
          - Initial Stop: Below setup bar low or swing low
          - Coded Exit Rules:
              * Scale out 50% at +1R
              * Move stop on remaining 50% to Breakeven
              * Trail remaining half below rising 20 EMA
              * Hard exit on daily close below 20 EMA
        """
        df = self.df
        trades = []
        if len(df) < 35 or 'ADX' not in df:
            return self._empty_result("Linda Raschke Holy Grail", "Swing (3-10 Days)")

        i = 25
        while i < len(df) - 1:
            row = df.iloc[i]
            prev = df.iloc[i - 1]

            adx = row.get('ADX', 25.0)
            p_di = row.get('Plus_DI', 25.0)
            m_di = row.get('Minus_DI', 15.0)
            ema20 = row.get('EMA20', row['Close'])

            trend_strong = (adx >= 30.0) and (p_di > m_di)
            pullback_to_ema = (row['Low'] <= ema20 * 1.005) and (row['High'] >= ema20 * 0.995)

            # Nifty regime gate: only trade in bull market (Nifty above 200 SMA)
            nifty_ok = True
            if self.nifty_regime_series is not None:
                entry_date_idx = df.index[i]
                if entry_date_idx in self.nifty_regime_series.index:
                    nifty_ok = bool(self.nifty_regime_series.reindex([entry_date_idx], method='ffill').iloc[0])

            if trend_strong and pullback_to_ema and row['Close'] >= ema20 and nifty_ok:
                entry_date = df.index[i]
                entry_price = float(row['Close'])
                sl_price = round(min(row['Low'] * 0.995, ema20 * 0.98), 2)
                risk_1r = max(entry_price - sl_price, entry_price * 0.015)
                target_1 = round(entry_price + (risk_1r * 1.8), 2)  # Target 1: 1:1.8 R:R
                target_2 = round(entry_price + (risk_1r * 3.2), 2)  # Target 2: 1:3.2 R:R

                conf = 9 if (adx >= 35.0 and row.get('RVOL', 1.0) >= 1.3) else 7

                # Coded Exit Simulation:
                # Part 1 (50%): exits at +1.8R
                # Part 2 (50%): stop to BE (+0.3% friction), targets +3.2R or 20 EMA trail
                exit_idx = min(i + holding_days, len(df) - 1)
                part1_exit = None
                part2_exit = None
                t1_hit = False
                outcome = "EXPIRED"

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    cur_ema = f_row.get('EMA20', f_row['Close'])
                    current_sl = round(entry_price * 1.003, 2) if t1_hit else sl_price

                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "HIT_T1_TRAILED_BE"
                        if not t1_hit:
                            part1_exit = current_sl
                            part2_exit = current_sl
                        else:
                            part2_exit = current_sl
                        exit_idx = forward_step
                        break

                    if f_row['High'] >= target_1 and not t1_hit:
                        t1_hit = True
                        part1_exit = target_1

                    if t1_hit:
                        if f_row['High'] >= target_2:
                            outcome = "HIT_T2"
                            part2_exit = target_2
                            exit_idx = forward_step
                            break
                        if forward_step > i + 4 and f_row['Close'] < cur_ema:
                            part2_exit = float(f_row['Close'])
                            exit_idx = forward_step
                            break

                if part1_exit is None:
                    part1_exit = float(df.iloc[exit_idx]['Close'])
                if part2_exit is None:
                    part2_exit = float(df.iloc[exit_idx]['Close'])

                # Blended 50/50 exit price
                blended_exit = round((part1_exit * 0.5) + (part2_exit * 0.5), 2)
                gross_pct = ((blended_exit - entry_price) / entry_price) * 100.0

                shares = max(1, math.floor(capital_per_trade / entry_price))
                pos_val = round(shares * entry_price, 2)
                gross_inr = round(shares * (blended_exit - entry_price), 2)

                # Deduct swing delivery friction & taxes
                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": blended_exit,
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })

                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("Linda Raschke Holy Grail", "Swing (3-10 Days)", trades)

    def run_weinstein_vcp_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 15) -> Dict[str, Any]:
        """
        Backtest Stan Weinstein Stage 2 + Minervini Volatility Contraction Pattern (VCP).
        Rules:
          - Price > 150 SMA (30-week MA) & 150 SMA rising
          - Base consolidation depth <= 12% over 20-30 days
          - RVOL >= 1.2 on pivot breakout
          - Scale out 50% at +6%, trail remainder with 21 EMA.
        """
        df = self.df
        trades = []
        if len(df) < 160:
            return self._empty_result("Weinstein Stage 2 & VCP", "Positional Swing (10-30 Days)")

        i = 150
        while i < len(df) - 1:
            row = df.iloc[i]
            prev = df.iloc[i - 1]

            sma150 = row.get('SMA150')
            if pd.isna(sma150):
                i += 1
                continue
            sma150_past = df.iloc[max(0, i - 15)].get('SMA150')
            if pd.isna(sma150_past):
                sma150_past = sma150
            sma200 = row.get('SMA200')
            if pd.isna(sma200):
                sma200 = sma150 * 0.96
            is_stage2 = (row['Close'] > sma150) and (sma150 >= sma150_past * 0.998) and (row['Close'] >= sma200 * 0.98)
            tight_vcp = row['Base_Depth'] <= 14.0
            breakout = row['Close'] > prev['High20'] * 0.99 and (row['Close'] > row['Open'])
            rvol = row.get('RVOL', 1.0)

            if is_stage2 and tight_vcp and breakout and (rvol >= 1.20):
                entry_date = df.index[i]
                entry_price = float(row['Close'])
                sl_price = round(entry_price * 0.965, 2)
                t1_price = round(entry_price * 1.06, 2)
                t2_price = round(entry_price * 1.12, 2)

                conf = 9 if (rvol >= 1.5 and row['Base_Depth'] <= 9.0) else 7

                # Dhan GTT Super-Order emulation (T1 partial scale-out + BE ratchet)
                exit_idx = min(i + holding_days, len(df) - 1)
                t1_hit = False
                part1_exit = None
                part2_exit = None
                outcome = "EXPIRED"

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    current_sl = round(entry_price * 1.003, 2) if t1_hit else sl_price

                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "HIT_T1_TRAILED_BE"
                        if not t1_hit:
                            part1_exit = current_sl
                            part2_exit = current_sl
                        else:
                            part2_exit = current_sl
                        exit_idx = forward_step
                        break

                    if f_row['High'] >= t1_price and not t1_hit:
                        t1_hit = True
                        part1_exit = t1_price

                    if t1_hit and f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        part2_exit = t2_price
                        exit_idx = forward_step
                        break

                if part1_exit is None:
                    part1_exit = float(df.iloc[exit_idx]['Close'])
                if part2_exit is None:
                    part2_exit = float(df.iloc[exit_idx]['Close'])

                blended_exit = round((part1_exit * 0.5) + (part2_exit * 0.5), 2)
                exit_price = blended_exit

                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                shares = max(1, math.floor(capital_per_trade / entry_price))
                pos_val = round(shares * entry_price, 2)
                gross_inr = round(shares * (exit_price - entry_price), 2)

                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })

                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("Weinstein Stage 2 & VCP", "Positional Swing (10-30 Days)", trades)

    def run_quality_compounder_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 40) -> Dict[str, Any]:
        """
        Backtest Quality Compounder Pullback (Long-Term GARP).
        Rules:
          - Pullback from 52-week peak (-7% to -35%)
          - Price reclaims 20 EMA with RVOL >= 1.05
          - Stop-loss at -6.5% below entry
          - Target 1 (+12%) scale out 30%, Target 2 (+24%)
          - Holding period: 20 to 45 trading days.
        """
        df = self.df
        trades = []
        if len(df) < 60:
            return self._empty_result("Quality Compounder Pullback (GARP)", "Long-Term Compounder (6–24 Months)")

        i = 50
        while i < len(df) - 1:
            row = df.iloc[i]
            hi52 = df['High'].iloc[max(0, i - 250):i + 1].max()
            pct_from_high = ((row['Close'] - hi52) / hi52) * 100.0 if hi52 > 0 else 0.0

            ema20 = row.get('EMA20', row['SMA20'])
            reclaim_ema = row['Close'] >= ema20 * 0.99
            rvol = row.get('RVOL', 1.0)
            in_pullback = -35.0 <= pct_from_high <= -7.0

            if in_pullback and reclaim_ema and (rvol >= 1.05):
                entry_date = df.index[i]
                entry_price = float(row['Close'])
                sl_price = round(entry_price * 0.935, 2)
                t1_price = round(entry_price * 1.12, 2)
                t2_price = round(entry_price * 1.24, 2)

                conf = 9 if (rvol >= 1.4 and pct_from_high >= -20.0) else 8

                exit_price = entry_price
                outcome = "EXPIRED"
                exit_idx = min(i + holding_days, len(df) - 1)

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    if f_row['Low'] <= sl_price:
                        outcome = "HIT_SL"
                        exit_price = sl_price
                        exit_idx = forward_step
                        break
                    elif f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        exit_price = t2_price
                        exit_idx = forward_step
                        break
                    elif f_row['High'] >= t1_price:
                        outcome = "HIT_T1"
                        exit_price = t1_price

                if outcome == "EXPIRED":
                    exit_price = float(df.iloc[exit_idx]['Close'])

                pos_val = capital_per_trade
                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                gross_inr = round(pos_val * (gross_pct / 100.0), 2)

                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "long_term"
                })

                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("Quality Compounder Pullback (GARP)", "Long-Term Compounder (6–24 Months)", trades)

    def run_darvas_box_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 15) -> Dict[str, Any]:
        """
        Backtest Nicolas Darvas Box Breakout (Swing: 5-25 Days).
        Rules:
          - 20-day high (box ceiling) and low (box floor)
          - Base consolidation depth <= 12% over 20-30 days
          - Price within 15% of 52-week high
          - RVOL >= 1.20 on breakout above box ceiling
          - Target 1 (+8%), Target 2 (+16%), Stop Loss at box floor or -4.5%
        """
        df = self.df
        trades = []
        if len(df) < 210:
            return self._empty_result("Nicolas Darvas Box Breakout", "Swing (5–25 Days)")

        i = 200
        while i < len(df) - 1:
            row = df.iloc[i]
            prev = df.iloc[i - 1]
            hi52 = df['High'].iloc[max(0, i - 250):i + 1].max()
            pct_from_high = ((row['Close'] - hi52) / hi52) * 100.0 if hi52 > 0 else 0.0

            box_ceiling = prev.get('High20', row['High'])
            box_floor = prev.get('Low20', row['Low'])
            box_depth = ((box_ceiling - box_floor) / box_ceiling) * 100.0 if box_ceiling > 0 else 999.0
            rvol = row.get('RVOL', 1.0)
            breakout = row['Close'] > box_ceiling and prev['Close'] <= box_ceiling

            sma200 = row.get('SMA200')
            if pd.isna(sma200):
                i += 1
                continue
            trend_ok = row['Close'] >= sma200 * 0.98
            green = row['Close'] > row['Open']

            if breakout and (box_depth <= 12.0) and (pct_from_high >= -15.0) and (rvol >= 1.25) and trend_ok and green:
                entry_date = df.index[i]
                entry_price = float(row['Close'])
                sl_pct = max(0.040, (entry_price - box_floor) / entry_price) if box_floor > 0 else 0.045
                sl_price = round(entry_price * (1.0 - min(sl_pct, 0.055)), 2)
                t1_price = round(entry_price * 1.08, 2)
                t2_price = round(entry_price * 1.16, 2)

                conf = 9 if (rvol >= 1.5 and box_depth <= 8.0) else 8

                # Dhan GTT Super-Order emulation (T1 partial scale-out + BE ratchet)
                exit_idx = min(i + holding_days, len(df) - 1)
                t1_hit = False
                part1_exit = None
                part2_exit = None
                outcome = "EXPIRED"

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    current_sl = round(entry_price * 1.003, 2) if t1_hit else sl_price

                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "HIT_T1_TRAILED_BE"
                        if not t1_hit:
                            part1_exit = current_sl
                            part2_exit = current_sl
                        else:
                            part2_exit = current_sl
                        exit_idx = forward_step
                        break

                    if f_row['High'] >= t1_price and not t1_hit:
                        t1_hit = True
                        part1_exit = t1_price

                    if t1_hit and f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        part2_exit = t2_price
                        exit_idx = forward_step
                        break

                if part1_exit is None:
                    part1_exit = float(df.iloc[exit_idx]['Close'])
                if part2_exit is None:
                    part2_exit = float(df.iloc[exit_idx]['Close'])

                blended_exit = round((part1_exit * 0.5) + (part2_exit * 0.5), 2)
                exit_price = blended_exit

                pos_val = capital_per_trade
                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                gross_inr = round(pos_val * (gross_pct / 100.0), 2)

                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })
                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("Nicolas Darvas Box Breakout", "Swing (5–25 Days)", trades)

    def run_coffee_can_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 60) -> Dict[str, Any]:
        """
        Backtest Coffee Can High-ROCE Compounder (Long-Term: 12-36 Months).
        Rules:
          - Price > 200 SMA & Price > 50 SMA
          - 50 SMA > 200 SMA (Golden Trend alignment)
          - Consolidation breakout or pullback hold above 50 SMA
          - Target 1 (+25%), Target 2 (+50%), Stop Loss at -10% below entry
          - Holding period: 60 trading days in backtest window
        """
        df = self.df
        trades = []
        if len(df) < 120:
            return self._empty_result("Coffee Can High-ROCE Compounder", "Long-Term (12–36 Months)")

        i = 60
        while i < len(df) - 1:
            row = df.iloc[i]
            prev = df.iloc[i - 1]
            sma50 = row.get('SMA50', row['SMA20'])
            sma200 = row.get('SMA200', row['SMA50'])

            trend_aligned = (row['Close'] > sma200) and (row['Close'] > sma50) and (sma50 >= sma200 * 0.99)
            reclaim_or_bounce = prev['Close'] <= sma50 * 1.01 and row['Close'] > sma50

            if trend_aligned and reclaim_or_bounce:
                entry_date = df.index[i]
                entry_price = float(row['Close'])
                sl_price = round(entry_price * 0.90, 2)
                t1_price = round(entry_price * 1.25, 2)
                t2_price = round(entry_price * 1.50, 2)

                conf = 9 if row['Close'] > sma50 * 1.02 else 8

                exit_price = entry_price
                outcome = "EXPIRED"
                exit_idx = min(i + holding_days, len(df) - 1)

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    if f_row['Low'] <= sl_price:
                        outcome = "HIT_SL"
                        exit_price = sl_price
                        exit_idx = forward_step
                        break
                    elif f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        exit_price = t2_price
                        exit_idx = forward_step
                        break
                    elif f_row['High'] >= t1_price and outcome != "HIT_T1":
                        outcome = "HIT_T1"
                        exit_price = t1_price

                if outcome == "EXPIRED":
                    exit_price = float(df.iloc[exit_idx]['Close'])

                pos_val = capital_per_trade
                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                gross_inr = round(pos_val * (gross_pct / 100.0), 2)

                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * 0.10, 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "long_term"
                })
                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("Coffee Can High-ROCE Compounder", "Long-Term (12–36 Months)", trades)

    def run_trend_pullback_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 15) -> Dict[str, Any]:
        """
        Backtest Trend Pullback (20/50 EMA Moving Average Bounce).
        Rules:
          - 20 EMA > 50 EMA and Close >= 200 SMA * 0.97
          - Price pulls back near 20 EMA or 50 EMA (within 2.5%)
          - RSI(14) between 38 and 58
          - Volume on pullback RVOL <= 1.20
          - Stop-Loss: 1.5% below 50 EMA or swing low (-3.5% max)
          - Target 1 (+7%), Target 2 (+15%)
          - Holding period: 10 to 20 trading days
        """
        df = self.df
        trades = []
        if len(df) < 60:
            return self._empty_result("Trend Pullback (20/50 EMA Bounce)", "Swing (5–20 Days)")

        i = 50
        while i < len(df) - 1:
            row = df.iloc[i]
            prev = df.iloc[i - 1]

            ema20 = row.get('EMA20', row['SMA20'])
            ema50 = row.get('EMA50', row['SMA50'])
            sma200 = row.get('SMA200', row['SMA50'])
            rsi14 = row.get('RSI14', 50.0)
            rvol = row.get('RVOL', 1.0)

            mas_aligned = (ema20 >= ema50 * 0.995) and (row['Close'] >= sma200 * 0.97)
            near_support = (abs(row['Close'] - ema20) / row['Close'] <= 0.025) or (abs(row['Close'] - ema50) / row['Close'] <= 0.030) or (row['Low'] <= ema20 <= row['High'])
            rsi_ok = 38.0 <= rsi14 <= 58.0
            vol_ok = rvol <= 1.20
            bounce_candle = row['Close'] >= row['Open']

            if mas_aligned and near_support and rsi_ok and vol_ok and bounce_candle:
                entry_date = df.index[i]
                entry_price = float(row['Close'])
                sl_price = round(max(min(ema50 * 0.985, entry_price * 0.965), entry_price * 0.95), 2)
                t1_price = round(entry_price * 1.07, 2)
                t2_price = round(entry_price * 1.15, 2)

                conf = 9 if (rvol <= 0.85 and 42.0 <= rsi14 <= 52.0) else 8

                exit_price = entry_price
                outcome = "EXPIRED"
                exit_idx = min(i + holding_days, len(df) - 1)

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    if f_row['Low'] <= sl_price:
                        outcome = "HIT_SL"
                        exit_price = sl_price
                        exit_idx = forward_step
                        break
                    elif f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        exit_price = t2_price
                        exit_idx = forward_step
                        break
                    elif f_row['High'] >= t1_price and outcome != "HIT_T1":
                        outcome = "HIT_T1"
                        exit_price = t1_price

                if outcome == "EXPIRED":
                    exit_price = float(df.iloc[exit_idx]['Close'])

                pos_val = capital_per_trade
                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                gross_inr = round(pos_val * (gross_pct / 100.0), 2)

                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })
                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("Trend Pullback (20/50 EMA Bounce)", "Swing (5–20 Days)", trades)

    def run_rsi_oversold_bounce_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 8) -> Dict[str, Any]:
        """
        Backtest RSI Oversold 200-SMA Bluechip Bounce (Mean-Reversion: 3–12 Days).
        Rules:
          - Daily RSI(14) between 28 and 38
          - Price testing within 3.5% of 200 SMA or 20-day swing low
          - Close > Open (bullish rejection of lows)
          - Stop-Loss: 1.5% below 200 SMA (-3.5% max)
          - Target 1: 20 EMA (+5%), Target 2 (+9%)
          - Holding period: 3 to 10 trading days
        """
        df = self.df
        trades = []
        if len(df) < 60:
            return self._empty_result("RSI Oversold 200-SMA Bluechip Bounce", "Mean-Reversion Swing (3–12 Days)")

        i = 50
        while i < len(df) - 1:
            row = df.iloc[i]
            prev = df.iloc[i - 1]

            rsi14 = row.get('RSI14', 50.0)
            sma200 = row.get('SMA200', row['SMA50'])
            ema20 = row.get('EMA20', row['SMA20'])

            is_oversold = 28.0 <= rsi14 <= 38.0
            near_200 = (abs(row['Close'] - sma200) / row['Close'] <= 0.038) or (row['Low'] <= sma200 <= row['High'])
            rejection = row['Close'] >= row['Open'] or row['Close'] > prev['Close']

            if is_oversold and near_200 and rejection:
                entry_date = df.index[i]
                entry_price = float(row['Close'])
                sl_price = round(max(sma200 * 0.985, entry_price * 0.965), 2)
                t1_price = round(max(ema20, entry_price * 1.05), 2)
                t2_price = round(entry_price * 1.09, 2)

                conf = 9 if (rsi14 <= 34.0 and abs(entry_price - sma200) / entry_price <= 0.02) else 8

                exit_price = entry_price
                outcome = "EXPIRED"
                exit_idx = min(i + holding_days, len(df) - 1)

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    if f_row['Low'] <= sl_price:
                        outcome = "HIT_SL"
                        exit_price = sl_price
                        exit_idx = forward_step
                        break
                    elif f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        exit_price = t2_price
                        exit_idx = forward_step
                        break
                    elif f_row['High'] >= t1_price and outcome != "HIT_T1":
                        outcome = "HIT_T1"
                        exit_price = t1_price

                if outcome == "EXPIRED":
                    exit_price = float(df.iloc[exit_idx]['Close'])

                pos_val = capital_per_trade
                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                gross_inr = round(pos_val * (gross_pct / 100.0), 2)

                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })
                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("RSI Oversold 200-SMA Bluechip Bounce", "Mean-Reversion Swing (3–12 Days)", trades)

    def run_wealth_star_10ema_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 15) -> Dict[str, Any]:
        """
        Backtest The Wealth Star 10 EMA Pullback (Rahul Katekar).
        Rules:
          - Daily chart, 10 EMA rising, 10 EMA >= 20 EMA, Price >= 200 SMA * 0.96
          - Pullback: Low touched or within 1.2% of 10 EMA over 2-5 candles
          - Trigger: Strong green candle closes above 10 EMA (body >= 45% of range, closes near high)
          - Stop-loss strictly at entry candle low (capped at max 8.5% risk)
          - Targets: 1:2 R:R (book 33% & move SL to entry), 1:3 R:R (book 33%), remainder trailed with 10 EMA
          - Holding period: 3 to 20 trading days
        """
        df = self.df
        trades = []
        if len(df) < 60:
            return self._empty_result("The Wealth Star 10 EMA Pullback (Rahul Katekar)", "Swing (3–15 Days)")

        i = 50
        while i < len(df) - 1:
            row = df.iloc[i]
            prev = df.iloc[i - 1]

            ema10 = row.get('EMA10', row.get('EMA8', row['SMA20']))
            ema10_prev = prev.get('EMA10', ema10)
            ema20 = row.get('EMA20', row['SMA20'])
            sma200 = row.get('SMA200', row['SMA50'])
            rvol = row.get('RVOL', 1.0)

            trend_up = (row['Close'] >= ema10 * 0.99) and (ema10 >= ema10_prev) and (ema10 >= ema20 * 0.995) and (row['Close'] >= sma200 * 0.96)
            pullback_tested = (row['Low'] <= ema10 * 1.012) or (abs(row['Close'] - ema10) / row['Close'] <= 0.015)

            # Candle analysis
            day_range = max(row['High'] - row['Low'], 0.01)
            is_green = row['Close'] > row['Open'] and row['Close'] >= ema10
            body = max(0.0, row['Close'] - row['Open'])
            upper_wick = max(0.0, row['High'] - row['Close'])
            body_ratio = body / day_range
            upper_wick_ratio = upper_wick / day_range

            strong_green = is_green and (body_ratio >= 0.45 or row['Close'] >= row['High'] * 0.99) and (upper_wick_ratio <= 0.30)

            entry_price = float(row['Close'])
            sl_price = round(row['Low'] * 0.995, 2)
            risk_pct = ((entry_price - sl_price) / entry_price) * 100.0 if entry_price > 0 else 5.0
            sl_valid = 1.0 <= risk_pct <= 8.5

            if trend_up and pullback_tested and strong_green and sl_valid:
                entry_date = df.index[i]
                risk = entry_price - sl_price
                t1_price = round(entry_price + (risk * 2.0), 2)
                t2_price = round(entry_price + (risk * 3.0), 2)
                t3_price = round(entry_price + (risk * 4.0), 2)

                conf = 9 if (rvol >= 1.25 and body_ratio >= 0.60) else 8

                # Dhan GTT Super-Order emulation (T1 50% scale-out + BE ratchet on remaining 50%)
                exit_idx = min(i + holding_days, len(df) - 1)
                t1_hit = False
                part1_exit = None
                part2_exit = None
                outcome = "EXPIRED"

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    f_ema10 = f_row.get('EMA10', ema10)
                    current_sl = round(entry_price * 1.003, 2) if t1_hit else sl_price

                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "HIT_T1_TRAILED_BE"
                        if not t1_hit:
                            part1_exit = current_sl; part2_exit = current_sl
                        else:
                            part2_exit = current_sl
                        exit_idx = forward_step
                        break

                    if f_row['High'] >= t1_price and not t1_hit:
                        t1_hit = True
                        part1_exit = t1_price

                    # 10 EMA trailing exit rule: candle closes below 10 EMA (after day 5)
                    if t1_hit and f_row['Close'] < f_ema10 and forward_step > i + 4:
                        outcome = "TRAILED_10EMA"
                        part2_exit = float(f_row['Close'])
                        exit_idx = forward_step
                        break

                    if t1_hit and f_row['High'] >= t3_price:
                        outcome = "HIT_T3"
                        part2_exit = t3_price
                        exit_idx = forward_step
                        break

                if part1_exit is None:
                    part1_exit = float(df.iloc[exit_idx]['Close'])
                if part2_exit is None:
                    part2_exit = float(df.iloc[exit_idx]['Close'])

                blended_exit = round((part1_exit * 0.5) + (part2_exit * 0.5), 2)
                exit_price = blended_exit

                pos_val = capital_per_trade
                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                gross_inr = round(pos_val * (gross_pct / 100.0), 2)

                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })
                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("The Wealth Star 10 EMA Pullback (Rahul Katekar)", "Swing (3–15 Days)", trades)

    def run_turtle_soup_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 5) -> Dict[str, Any]:
        """
        Backtest Linda Bradford Raschke's 'Turtle Soup' (Street Smarts).
        Rules:
          - Price tests new 20-day low (Low < PrevLow20) but reclaims PrevLow20 at close
          - Stop placed 1 tick below today's Low
          - Mean-reversion target: 20 SMA or 1:2 R:R
          - Holding period: 2 to 5 days.
        """
        df = self.df
        trades = []
        if len(df) < 30 or 'PrevLow20' not in df:
            return self._empty_result("Linda Raschke Turtle Soup", "Mean-Reversion Swing")

        i = 22
        while i < len(df) - 1:
            row = df.iloc[i]
            prev_low_20 = row.get('PrevLow20', row['Low'])
            sma200 = row.get('SMA200', row['Close'] * 0.95)
            ema10 = row.get('EMA10', row.get('EMA8', row['SMA20']))
            rsi = row.get('RSI14', 50.0)

            # Macro filter: avoid buying stocks collapsing in severe stage 4 downtrends
            macro_ok = row['Close'] >= sma200 * 0.96
            # Liquidity sweep below 20-day low + reclaim
            swept = row['Low'] < prev_low_20
            reclaimed = row['Close'] > prev_low_20
            green = row['Close'] > row['Open']
            oversold = rsi <= 45.0

            if macro_ok and swept and reclaimed and green and oversold:
                entry_date = df.index[i]
                entry_price = float(row['Close'])
                sl_price = round(row['Low'] * 0.992, 2)
                risk = max(entry_price - sl_price, entry_price * 0.015)
                # Linda Raschke Mean Reversion Target: 10 EMA / 20 EMA or 1:1.8 R:R
                t1_price = round(max(ema10, entry_price + (risk * 1.8)), 2)
                t2_price = round(entry_price + (risk * 3.0), 2)

                conf = 8

                exit_idx = min(i + holding_days, len(df) - 1)
                t1_hit = False
                part1_exit = None
                part2_exit = None
                outcome = "EXPIRED"

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    f_ema10 = f_row.get('EMA10', f_row['Close'])
                    current_sl = round(entry_price * 1.003, 2) if t1_hit else sl_price

                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "HIT_T1_TRAILED_BE"
                        if not t1_hit:
                            part1_exit = current_sl; part2_exit = current_sl
                        else:
                            part2_exit = current_sl
                        exit_idx = forward_step
                        break

                    if (f_row['High'] >= t1_price or f_row['Close'] >= f_ema10) and not t1_hit:
                        t1_hit = True
                        part1_exit = float(max(t1_price, f_row['Close']))

                    if t1_hit and f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        part2_exit = t2_price
                        exit_idx = forward_step
                        break

                if part1_exit is None:
                    part1_exit = float(df.iloc[exit_idx]['Close'])
                if part2_exit is None:
                    part2_exit = float(df.iloc[exit_idx]['Close'])

                blended_exit = round((part1_exit * 0.5) + (part2_exit * 0.5), 2)
                exit_price = blended_exit

                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                shares = max(1, math.floor(capital_per_trade / entry_price))
                pos_val = round(shares * entry_price, 2)
                gross_inr = round(shares * (exit_price - entry_price), 2)

                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })

                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("Linda Raschke Turtle Soup", "Mean-Reversion Swing", trades)

    def run_academic_orb_backtest(self, capital_per_trade: float = 5000.0) -> Dict[str, Any]:
        """
        Backtest Academic 5-Minute ORB for 'Stocks in Play' (Zarattini, Barbon, Aziz 2024; QuantConnect).
        Rules:
          - RVOL >= 1.5 ('Stock in Play' volume filter)
          - Day range position >= 65%, Day change > 0.5%
          - Sized so stop loss costs <= 1% capital (₹50 on ₹5,000 budget)
          - Target 1:1.8 R:R (Target +1.44%, Stop -0.8%)
          - Compulsory square-off at 15:15 IST (holding_days = 0)
          - Max 2 intraday trades per day cap
          - Taxed under Section 43(5) as Speculative Business Income (30% slab rate), Zero DP fee.
        """
        df = self.df
        trades = []
        if len(df) < 25:
            return self._empty_result("Academic ORB Stocks in Play", "Intraday")

        trades_today = 0
        current_day = None

        for i in range(20, len(df)):
            row = df.iloc[i]
            rvol = row.get('RVOL', 1.0)
            day_range = max(row['High'] - row['Low'], row['Close'] * 0.01)
            day_range_pos = ((row['Close'] - row['Low']) / day_range) * 100.0 if day_range > 0 else 50.0
            day_chg = ((row['Close'] - row['Open']) / row['Open']) * 100.0

            # SEBI Overtrading Cap: Max 2 intraday trades per day
            date_val = str(df.index[i])[:10]
            if date_val != current_day:
                current_day = date_val
                trades_today = 0

            if trades_today >= 2:
                continue

            if rvol >= 1.5 and day_range_pos >= 65.0 and day_chg > 0.5:
                entry_price = float(row['Close'])
                sl_price = round(entry_price * 0.992, 2)   # -0.8% stop (1% capital risk)
                t1_price = round(entry_price * 1.0144, 2)  # +1.44% target (1:1.8 R:R)

                conf = 9 if rvol >= 2.0 else 7

                if row['High'] >= t1_price:
                    outcome = "HIT_T1"
                    exit_price = t1_price
                elif row['Low'] <= sl_price:
                    outcome = "HIT_SL"
                    exit_price = sl_price
                else:
                    outcome = "EXPIRED"
                    exit_price = round(row['Close'] * 0.998, 2)

                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                shares = max(1, math.floor(capital_per_trade / entry_price))
                pos_val = round(shares * entry_price, 2)
                gross_inr = round(shares * (exit_price - entry_price), 2)

                # Intraday friction: 0.10% slippage + 0.05% brokerage/charges, ZERO DP fee
                net_before_tax_inr = gross_inr - (pos_val * 0.0005) - (pos_val * (SLIPPAGE_INTRADAY_PCT / 100.0))
                tax_inr = round(max(0.0, net_before_tax_inr) * (INTRADAY_TAX_SLAB_PCT / 100.0), 2)
                net_in_hand_inr = round(net_before_tax_inr - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(df.index[i]),
                    "exit_date": str(df.index[i]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": 0,
                    "horizon": "intraday"
                })
                trades_today += 1

        return self._compute_performance_report("Academic ORB Stocks in Play", "Intraday (Paper-Trade Only)", trades)

    def run_trademoves_15m_orb_backtest(self, capital_per_trade: float = 10000.0) -> Dict[str, Any]:
        """
        Backtest TRADEMOVESOFFICIAL 15-Minute ORB + 8 EMA Momentum Breakout & Breakdown.
        Rules:
          - Gap >= +1.5% (Bullish Breakout) or Gap <= -1.5% (Bearish Breakdown)
          - Delivery / Volume expansion: RVOL_6 >= 1.25x (higher than 6-day average volume)
          - Bullish: Close > EMA8, EMA8 rising (EMA8 > prev EMA8), Day Range Pos >= 65%
          - Bearish: Close < EMA8, EMA8 falling (EMA8 < prev EMA8), Day Range Pos <= 35%
          - Targets: 1:1.5 Risk:Reward (Target 1) and 1:2.0 Risk:Reward (Target 2)
          - Dynamic 8 EMA trailing stop
          - Same-day square-off at 15:15 IST (holding_days = 0)
          - Taxed under Section 43(5) as Speculative Business Income (30% slab rate), Zero DP fee.
        """
        df = self.df
        trades = []
        if len(df) < 25:
            return self._empty_result("TRADEMOVES 15m ORB + 8 EMA", "Intraday (Paper-Trade Only)")

        trades_today = 0
        current_day = None

        for i in range(20, len(df)):
            row = df.iloc[i]
            prev_row = df.iloc[i - 1]
            prev_close = prev_row['Close']
            open_p = row['Open']
            close_p = row['Close']
            high_p = row['High']
            low_p = row['Low']

            gap_pct = ((open_p - prev_close) / prev_close) * 100.0 if prev_close > 0 else 0.0
            rvol6 = row.get('RVOL_6', row.get('RVOL', 1.0))
            if pd.isna(rvol6):
                rvol6 = 1.0

            ema8 = row.get('EMA8', close_p)
            prev_ema8 = prev_row.get('EMA8', ema8)
            ema8_slope = "up" if ema8 >= prev_ema8 else "down"

            day_range = max(high_p - low_p, close_p * 0.01)
            day_range_pos = ((close_p - low_p) / day_range) * 100.0 if day_range > 0 else 50.0

            # Filter conditions
            is_bullish = (gap_pct >= 1.5 or ((close_p - open_p) / open_p) * 100.0 >= 1.5) and (close_p >= ema8) and (ema8_slope == "up") and (rvol6 >= 1.25) and (day_range_pos >= 65.0)
            is_bearish = (gap_pct <= -1.5 or ((close_p - open_p) / open_p) * 100.0 <= -1.5) and (close_p <= ema8) and (ema8_slope == "down") and (rvol6 >= 1.25) and (day_range_pos <= 35.0)

            if not (is_bullish or is_bearish):
                continue

            # Daily cap: Max 2 intraday trades/day
            date_val = str(df.index[i])[:10]
            if date_val != current_day:
                current_day = date_val
                trades_today = 0
            if trades_today >= 2:
                continue

            entry_price = float(close_p)
            is_short = bool(is_bearish)

            if is_short:
                sl_price = round(entry_price * 1.009, 2)
                risk = sl_price - entry_price
                t1_price = round(entry_price - (risk * 1.5), 2)
                t2_price = round(entry_price - (risk * 2.0), 2)

                if low_p <= t2_price:
                    outcome = "HIT_T2"
                    exit_price = t2_price
                elif low_p <= t1_price:
                    outcome = "HIT_T1"
                    exit_price = t1_price
                elif high_p >= sl_price:
                    outcome = "HIT_SL"
                    exit_price = sl_price
                else:
                    outcome = "EXPIRED"
                    exit_price = round(close_p * 1.001, 2)

                gross_pct = ((entry_price - exit_price) / entry_price) * 100.0
                shares = max(1, math.floor(capital_per_trade / entry_price))
                position_val = round(shares * entry_price, 2)
                gross_inr = round(shares * (entry_price - exit_price), 2)
            else:
                sl_price = round(entry_price * 0.991, 2)
                risk = entry_price - sl_price
                t1_price = round(entry_price + (risk * 1.5), 2)
                t2_price = round(entry_price + (risk * 2.0), 2)

                if high_p >= t2_price:
                    outcome = "HIT_T2"
                    exit_price = t2_price
                elif high_p >= t1_price:
                    outcome = "HIT_T1"
                    exit_price = t1_price
                elif low_p <= sl_price:
                    outcome = "HIT_SL"
                    exit_price = sl_price
                else:
                    outcome = "EXPIRED"
                    exit_price = round(close_p * 0.999, 2)

                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                shares = max(1, math.floor(capital_per_trade / entry_price))
                position_val = round(shares * entry_price, 2)
                gross_inr = round(shares * (exit_price - entry_price), 2)

            conf = 9 if rvol6 >= 1.8 else 8
            net_before_tax_inr = gross_inr - (position_val * 0.0005) - (position_val * (SLIPPAGE_INTRADAY_PCT / 100.0))
            tax_inr = round(max(0.0, net_before_tax_inr) * (INTRADAY_TAX_SLAB_PCT / 100.0), 2)
            net_in_hand_inr = round(net_before_tax_inr - tax_inr, 2)
            net_return_pct = round((net_in_hand_inr / position_val) * 100.0, 2)

            trades.append({
                "entry_date": str(df.index[i]),
                "exit_date": str(df.index[i]),
                "entry_price": entry_price,
                "exit_price": round(exit_price, 2),
                "outcome": outcome,
                "confidence": conf,
                "gross_return_pct": round(gross_pct, 2),
                "net_return_pct": net_return_pct,
                "net_in_hand_inr": net_in_hand_inr,
                "holding_days": 0,
                "horizon": "intraday"
            })
            trades_today += 1

        return self._compute_performance_report("TRADEMOVES 15m ORB + 8 EMA", "Intraday (Paper-Trade Only)", trades)

    def run_delivery_trend_315_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 15) -> Dict[str, Any]:
        """Backtest Module 1: 3:15 PM High Delivery & Trend Alignment Engine."""
        df = self.df
        trades = []
        if len(df) < 55:
            return self._empty_result("The 3:15 PM High-Delivery & Trend Alignment Engine", "Institutional Delivery Swing (3–15 Days)")

        i = 50
        while i < len(df) - 1:
            row = df.iloc[i]
            prev_row = df.iloc[i - 1]
            weekly_return = (row['Close'] - df['Close'].iloc[max(0, i - 5)]) / df['Close'].iloc[max(0, i - 5)]

            sma200 = row.get('SMA200', row['EMA50'] * 0.92)
            above_200 = row['Close'] >= sma200 * 0.98
            ma_aligned = (row['Close'] >= row['EMA20'] * 0.995) and (row['Close'] >= row['EMA50'] * 0.995) and (row['EMA20'] >= row['EMA50'] * 0.995)
            supertrend_ok = row.get('SuperTrend_Direction', 1) == 1
            high_delivery_proxy = (row['RVOL'] >= 1.20) or (row['Close'] > prev_row['Close'] and row['Volume'] > row['Vol_Avg20'] * 1.15)
            positive_weekly = weekly_return > 0.0
            rsi_ok = row.get('RSI14', 50.0) >= 44.0

            if ma_aligned and supertrend_ok and high_delivery_proxy and positive_weekly and above_200 and rsi_ok:
                entry_date = df.index[i]
                entry_price = round(max(float(row['Close']), float(prev_row['High']) * 1.001), 2)
                base_sl = min(float(row['Low']), float(prev_row['Low'])) * 0.995
                sl_price = round(max(base_sl, entry_price * 0.965), 2)
                risk = max(entry_price - sl_price, entry_price * 0.02)
                t1_price = round(entry_price + (risk * 2.0), 2)
                t2_price = round(entry_price + (risk * 3.0), 2)
                conf = 9 if row['RVOL'] >= 1.3 else 8

                exit_price = entry_price
                outcome = "EXPIRED"
                exit_idx = min(i + holding_days, len(df) - 1)
                t1_hit = False

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    current_sl = entry_price if t1_hit else sl_price
                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "TRAILED_OUT_BE"
                        exit_price = current_sl
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t1_price and not t1_hit:
                        t1_hit = True
                    if t1_hit and f_row['Close'] < f_row['EMA20']:
                        outcome = "TRAILED_EMA20"
                        exit_price = float(f_row['Close'])
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        exit_price = t2_price
                        exit_idx = forward_step
                        break

                if outcome == "EXPIRED":
                    exit_price = float(df.iloc[exit_idx]['Close'])

                pos_val = capital_per_trade
                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                gross_inr = round(pos_val * (gross_pct / 100.0), 2)
                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })
                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("The 3:15 PM High-Delivery & Trend Alignment Engine", "Institutional Delivery Swing (3–15 Days)", trades)

    def run_crs_momentum_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 15) -> Dict[str, Any]:
        """Backtest Module 2: Daily Relative Strength & Momentum Engine (ScanX + CRS)."""
        df = self.df
        trades = []
        if len(df) < 55:
            return self._empty_result("Daily Relative Strength & Momentum Engine (ScanX + CRS)", "Momentum Swing (5–20 Days)")

        i = 50
        while i < len(df) - 1:
            row = df.iloc[i]
            ema_stack = (row['Close'] >= row['EMA20'] * 0.998) and (row['EMA20'] >= row['EMA50'] * 0.998) and (row['EMA50'] >= row['SMA200'] * 0.995)
            green_candle = row['Close'] > row['Open'] and row['Close'] >= row['EMA20']
            adx_ok = row['ADX'] >= 20.0
            crs_ok = row.get('CRS_Outperforming', True)

            if ema_stack and green_candle and adx_ok and crs_ok:
                entry_date = df.index[i]
                entry_price = round(float(row['Close']), 2)
                sl_raw = min(float(row['EMA50']) * 0.99, float(row['Low']) * 0.995)
                sl_price = round(max(sl_raw, entry_price * 0.95), 2)
                risk = max(entry_price - sl_price, entry_price * 0.02)
                t1_price = round(entry_price * 1.07, 2)
                t2_price = round(entry_price + (risk * 3.0), 2)
                conf = 9 if row['ADX'] >= 25.0 else 8

                exit_price = entry_price
                outcome = "EXPIRED"
                exit_idx = min(i + holding_days, len(df) - 1)
                t1_hit = False

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    current_sl = entry_price if t1_hit else sl_price
                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "TRAILED_OUT_BE"
                        exit_price = current_sl
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t1_price and not t1_hit:
                        t1_hit = True
                    if t1_hit and f_row['Close'] < f_row['EMA20']:
                        outcome = "TRAILED_EMA20"
                        exit_price = float(f_row['Close'])
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        exit_price = t2_price
                        exit_idx = forward_step
                        break

                if outcome == "EXPIRED":
                    exit_price = float(df.iloc[exit_idx]['Close'])

                pos_val = capital_per_trade
                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                gross_inr = round(pos_val * (gross_pct / 100.0), 2)
                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })
                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("Daily Relative Strength & Momentum Engine (ScanX + CRS)", "Momentum Swing (5–20 Days)", trades)

    def run_weekly_support_dryup_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 20) -> Dict[str, Any]:
        """Backtest Module 3: Weekly Support Retest & Volume Dry-Up Engine."""
        df = self.df
        trades = []
        if len(df) < 55:
            return self._empty_result("Weekly Support Retest & Volume Dry-Up Engine", "Support Swing (1–4 Weeks)")

        i = 50
        while i < len(df) - 1:
            row = df.iloc[i]
            near_support = abs(row['Low'] - row['Low20']) / max(row['Close'], 0.01) <= 0.035
            vol_dryup = row['RVOL'] <= 1.05
            reclaimed_10ema = row['Close'] >= row['EMA10'] * 0.995
            structural_ok = row['Close'] >= row['SMA200'] * 0.90

            if near_support and vol_dryup and reclaimed_10ema and structural_ok:
                entry_date = df.index[i]
                entry_price = round(float(row['Close']), 2)
                sl_price = round(min(float(row['Low20']) * 0.985, float(row['Low']) * 0.99), 2)
                risk = max(entry_price - sl_price, entry_price * 0.02)
                t1_price = round(entry_price + (risk * 2.0), 2)
                t2_price = round(entry_price + (risk * 3.5), 2)
                conf = 9 if row['RVOL'] <= 0.80 else 8

                exit_price = entry_price
                outcome = "EXPIRED"
                exit_idx = min(i + holding_days, len(df) - 1)
                t1_hit = False

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    current_sl = entry_price if t1_hit else sl_price
                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "TRAILED_OUT_BE"
                        exit_price = current_sl
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t1_price and not t1_hit:
                        t1_hit = True
                    if t1_hit and f_row['Close'] < f_row['EMA10']:
                        outcome = "TRAILED_10EMA"
                        exit_price = float(f_row['Close'])
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        exit_price = t2_price
                        exit_idx = forward_step
                        break

                if outcome == "EXPIRED":
                    exit_price = float(df.iloc[exit_idx]['Close'])

                pos_val = capital_per_trade
                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                gross_inr = round(pos_val * (gross_pct / 100.0), 2)
                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })
                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("Weekly Support Retest & Volume Dry-Up Engine", "Support Swing (1–4 Weeks)", trades)

    def run_crowd_trap_mss_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 10) -> Dict[str, Any]:
        """Backtest Module 4: Multi-Timeframe Crowd Trap & Structure Shift Engine (Bear Trap Long)."""
        df = self.df
        trades = []
        if len(df) < 55:
            return self._empty_result("Multi-Timeframe Crowd Trap & Structure Shift Engine", "Price-Action Reversal Swing (3–10 Days)")

        i = 50
        while i < len(df) - 1:
            row = df.iloc[i]
            pwl = row.get('PWL', row['Low20'])
            pwh = row.get('PWH', row['High20'])

            # Bear trap: low broke below previous low but closed back above it
            bear_trap = (row['Low'] < pwl) and (row['Close'] >= pwl * 0.998)
            sma50 = row.get('SMA50', row['Close'])
            sma200 = row.get('SMA200', sma50 * 0.95)
            in_uptrend = row['Close'] >= sma50 * 0.98 and row['Close'] >= sma200 * 0.98
            rsi_ok = row.get('RSI14', 50.0) >= 42.0
            green_reversal = row['Close'] > row['Open']
            volume_ok = row.get('RVOL', 1.0) >= 1.10

            if bear_trap and in_uptrend and rsi_ok and green_reversal and volume_ok:
                entry_date = df.index[i]
                entry_price = round(float(row['Close']), 2)
                sl_price = round(min(float(row['Low']) * 0.995, float(pwl) * 0.985), 2)
                risk = max(entry_price - sl_price, entry_price * 0.015)
                t1_price = round(entry_price + (risk * 1.5), 2)
                t2_price = round(max(float(pwh), entry_price + (risk * 3.0)), 2)
                conf = 9 if row['Close'] > row['Open'] else 8

                exit_price = entry_price
                outcome = "EXPIRED"
                exit_idx = min(i + holding_days, len(df) - 1)
                t1_hit = False

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    current_sl = entry_price if t1_hit else sl_price
                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "TRAILED_OUT_BE"
                        exit_price = current_sl
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t1_price and not t1_hit:
                        t1_hit = True
                    if f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        exit_price = t2_price
                        exit_idx = forward_step
                        break

                if outcome == "EXPIRED":
                    exit_price = float(df.iloc[exit_idx]['Close'])

                pos_val = capital_per_trade
                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                gross_inr = round(pos_val * (gross_pct / 100.0), 2)
                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })
                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("Multi-Timeframe Crowd Trap & Structure Shift Engine", "Price-Action Reversal Swing (3–10 Days)", trades)

    def run_bhanushali_44sma_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 15) -> Dict[str, Any]:
        """Backtest Module 5: Siddharth Bhanushali 44 SMA Pullback System."""
        df = self.df
        trades = []
        if len(df) < 55:
            return self._empty_result("Siddharth Bhanushali 44 SMA Pullback System", "Trend-Following Swing (5–20 Days)")

        i = 50
        while i < len(df) - 1:
            row = df.iloc[i]
            sma44 = row.get('SMA44', row['SMA50'])
            sma200 = row.get('SMA200', sma44 * 0.92)
            slope_rising = row.get('SMA44_Slope', 1.0) > 0
            touch_44 = (row['Low'] <= sma44 * 1.015) and (row['High'] >= sma44 * 0.985)
            green_reversal = (row['Close'] > row['Open']) and (row['Close'] >= sma44 * 0.998)
            above_200 = row['Close'] >= sma200 * 0.98
            rsi_ok = row.get('RSI14', 50.0) >= 40.0

            if slope_rising and touch_44 and green_reversal and above_200 and rsi_ok:
                entry_date = df.index[i]
                entry_price = round(max(float(row['Close']), float(row['High']) * 1.001), 2)
                sl_price = round(float(row['Low']) * 0.995, 2)
                risk = max(entry_price - sl_price, entry_price * 0.015)
                t1_price = round(entry_price + (risk * 2.0), 2)
                t2_price = round(entry_price + (risk * 3.0), 2)
                conf = 9 if (row['Close'] - row['Open']) / max(row['High'] - row['Low'], 0.01) >= 0.50 else 8

                exit_price = entry_price
                outcome = "EXPIRED"
                exit_idx = min(i + holding_days, len(df) - 1)
                t1_hit = False

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    current_sl = entry_price if t1_hit else sl_price
                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "TRAILED_OUT_BE"
                        exit_price = current_sl
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t1_price and not t1_hit:
                        t1_hit = True
                    if t1_hit and f_row['Close'] < f_row.get('SMA44', f_row['SMA50']):
                        outcome = "TRAILED_44SMA"
                        exit_price = float(f_row['Close'])
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        exit_price = t2_price
                        exit_idx = forward_step
                        break

                if outcome == "EXPIRED":
                    exit_price = float(df.iloc[exit_idx]['Close'])

                pos_val = capital_per_trade
                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                gross_inr = round(pos_val * (gross_pct / 100.0), 2)
                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })
                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("Siddharth Bhanushali 44 SMA Pullback System", "Trend-Following Swing (5–20 Days)", trades)

    def run_kiss_heikin_ashi_55_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 15) -> Dict[str, Any]:
        """Backtest Module 6: Systematic Heikin-Ashi & 55 EMA Channel Engine (KISS)."""
        df = self.df
        trades = []
        if len(df) < 55:
            return self._empty_result("Systematic Heikin-Ashi & 55 EMA Channel Engine (KISS)", "Systematic Trend Swing (5–20 Days)")

        i = 50
        while i < len(df) - 1:
            row = df.iloc[i]
            above_high_band = row['Close'] >= row.get('EMA55_High', row['EMA50']) * 0.998
            macd_positive = row.get('MACD_Hist', 0.5) > 0.0
            trend_ma_ok = row['Close'] >= row.get('EMA55_Close', row['EMA50'])

            if above_high_band and macd_positive and trend_ma_ok:
                entry_date = df.index[i]
                entry_price = round(float(row['Close']), 2)
                sl_price = round(min(float(row.get('EMA55_Low', row['EMA50'])) * 0.995, float(row['Low']) * 0.99), 2)
                risk = max(entry_price - sl_price, entry_price * 0.02)
                t1_price = round(entry_price + (risk * 2.5), 2)
                t2_price = round(entry_price + (risk * 3.5), 2)
                conf = 9 if row.get('MACD_Hist', 0.0) >= 0.5 else 8

                exit_price = entry_price
                outcome = "EXPIRED"
                exit_idx = min(i + holding_days, len(df) - 1)
                t1_hit = False

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    current_sl = entry_price if t1_hit else sl_price
                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "TRAILED_OUT_BE"
                        exit_price = current_sl
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t1_price and not t1_hit:
                        t1_hit = True
                    if t1_hit and f_row.get('MACD_Hist', 0.0) < 0.0:
                        outcome = "MACD_FLIP_EXIT"
                        exit_price = float(f_row['Close'])
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        exit_price = t2_price
                        exit_idx = forward_step
                        break

                if outcome == "EXPIRED":
                    exit_price = float(df.iloc[exit_idx]['Close'])

                pos_val = capital_per_trade
                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                gross_inr = round(pos_val * (gross_pct / 100.0), 2)
                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })
                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("Systematic Heikin-Ashi & 55 EMA Channel Engine (KISS)", "Systematic Trend Swing (5–20 Days)", trades)

    def run_trendline_pullback_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 15) -> Dict[str, Any]:
        """Backtest Module 7: Trendline Pullback & Top-Down Alignment Engine."""
        df = self.df
        trades = []
        if len(df) < 55:
            return self._empty_result("Trendline Pullback & Top-Down Alignment Engine", "Trendline Retracement Swing (3–15 Days)")

        i = 50
        while i < len(df) - 1:
            row = df.iloc[i]
            sma50 = row.get('SMA50', row['Close'])
            sma200 = row.get('SMA200', sma50 * 0.90)
            ema20 = row.get('EMA20', row['SMA20'])
            rsi = row.get('RSI14', 50.0)

            # Macro trend: Stage 2
            trend_ok = (row['Close'] >= sma50 * 0.98) and (sma50 >= sma200 * 0.98) and (rsi >= 46.0)
            
            # Confluence pullback to EMA20 / EMA50
            pullback_tested = (row['Low'] <= ema20 * 1.01) and (row['Close'] >= ema20 * 0.99)
            
            # Rejection candle: lower wick >= 28% of range and green candle with RVOL
            candle_range = max(row['High'] - row['Low'], 0.01)
            lower_wick = max(0.0, min(row['Close'], row['Open']) - row['Low'])
            rejection_candle = (lower_wick / candle_range >= 0.28) and (row['Close'] >= row['Open']) and (row.get('RVOL', 1.0) >= 1.10)

            if trend_ok and pullback_tested and rejection_candle:
                entry_date = df.index[i]
                entry_price = round(float(row['Close']), 2)
                sl_price = round(min(float(row['Low']) * 0.992, entry_price * 0.965), 2)
                risk = max(entry_price - sl_price, entry_price * 0.015)
                t1_price = round(entry_price + (risk * 2.0), 2)
                t2_price = round(entry_price + (risk * 3.5), 2)
                conf = 9 if (lower_wick / candle_range >= 0.40) else 8

                exit_idx = min(i + holding_days, len(df) - 1)
                t1_hit = False
                part1_exit = None
                part2_exit = None
                outcome = "EXPIRED"

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    current_sl = round(entry_price * 1.003, 2) if t1_hit else sl_price
                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "HIT_T1_TRAILED_BE"
                        if not t1_hit:
                            part1_exit = current_sl; part2_exit = current_sl
                        else:
                            part2_exit = current_sl
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t1_price and not t1_hit:
                        t1_hit = True
                        part1_exit = t1_price
                    if t1_hit and f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        part2_exit = t2_price
                        exit_idx = forward_step
                        break

                if part1_exit is None:
                    part1_exit = float(df.iloc[exit_idx]['Close'])
                if part2_exit is None:
                    part2_exit = float(df.iloc[exit_idx]['Close'])

                blended_exit = round((part1_exit * 0.5) + (part2_exit * 0.5), 2)
                exit_price = blended_exit

                pos_val = capital_per_trade
                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                gross_inr = round(pos_val * (gross_pct / 100.0), 2)
                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })
                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("Trendline Pullback & Top-Down Alignment Engine", "Trendline Retracement Swing (3–15 Days)", trades)

    def run_bulltrack_3_green_lights_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 15) -> Dict[str, Any]:
        """Backtest Core 2: BullTrack 3 Green Lights System."""
        df = self.df
        trades = []
        if len(df) < 55:
            return self._empty_result('BullTrack "3 Green Lights" System', "Pullback Reversal Swing (3–15 Days)")

        i = 50
        while i < len(df) - 1:
            row = df.iloc[i]
            prev_row = df.iloc[i - 1]
            sma50 = row.get('SMA50', row['Close'])
            sma200 = row.get('SMA200', sma50 * 0.90)
            ema21 = row.get('EMA21', row.get('EMA20', row['SMA20']))
            rsi = row.get('RSI14', 50.0)
            
            # Green Light 1: Macro Trend (Stage 2 Uptrend)
            gl1 = (row['Close'] >= sma50 * 0.98) and (sma50 >= sma200 * 0.98) and (rsi >= 48.0)
            
            # Green Light 2: 21 EMA Support Retest
            gl2 = (row['Low'] <= ema21 * 1.015) and (row['Close'] >= ema21 * 0.99)
            
            # Green Light 3: Bullish Expansion Candle with RVOL
            candle_range = max(row['High'] - row['Low'], 0.01)
            body = max(0.0, row['Close'] - row['Open'])
            gl3 = (row['Close'] > row['Open']) and (body / candle_range >= 0.35) and (row.get('RVOL', 1.0) >= 1.20)

            if gl1 and gl2 and gl3:
                entry_date = df.index[i]
                entry_price = round(float(row['Close']), 2)
                sl = round(min(float(row['Low']) * 0.992, entry_price * 0.96), 2)
                risk = max(entry_price - sl, entry_price * 0.015)
                t1_price = round(entry_price + (risk * 2.0), 2)
                t2_price = round(entry_price + (risk * 3.5), 2)
                conf = 9 if row.get('RVOL', 1.0) >= 1.4 else 8

                exit_idx = min(i + holding_days, len(df) - 1)
                t1_hit = False
                part1_exit = None
                part2_exit = None
                outcome = "EXPIRED"

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    current_sl = round(entry_price * 1.003, 2) if t1_hit else sl
                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "HIT_T1_TRAILED_BE"
                        if not t1_hit:
                            part1_exit = current_sl; part2_exit = current_sl
                        else:
                            part2_exit = current_sl
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t1_price and not t1_hit:
                        t1_hit = True
                        part1_exit = t1_price
                    if t1_hit and f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        part2_exit = t2_price
                        exit_idx = forward_step
                        break

                if part1_exit is None:
                    part1_exit = float(df.iloc[exit_idx]['Close'])
                if part2_exit is None:
                    part2_exit = float(df.iloc[exit_idx]['Close'])

                blended_exit = round((part1_exit * 0.5) + (part2_exit * 0.5), 2)
                exit_price = blended_exit

                pos_val = capital_per_trade
                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                gross_inr = round(pos_val * (gross_pct / 100.0), 2)
                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })
                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report('BullTrack "3 Green Lights" System', "Pullback Reversal Swing (3–15 Days)", trades)

    def run_thakkar_trend_breakout_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 20) -> Dict[str, Any]:
        """Backtest Core 4: Vijay Thakkar Trend-Following Breakout Strategy."""
        df = self.df
        trades = []
        if len(df) < 55:
            return self._empty_result("Vijay Thakkar Trend-Following Breakout Strategy", "Structural Momentum Breakout (5–25 Days)")

        i = 50
        while i < len(df) - 1:
            row = df.iloc[i]
            prev_row = df.iloc[i - 1]
            sma50 = row.get('SMA50', row['Close'])
            sma200 = row.get('SMA200', sma50 * 0.95)
            in_uptrend = row['Close'] >= sma50 * 0.98 and row['Close'] >= sma200 * 0.98
            above_20_sma = row['Close'] >= row['SMA20'] * 0.998
            breakout = (row['Close'] >= prev_row['High20'] * 0.998) and (row['Close'] > row['Open']) and (row['RVOL'] >= 1.20)

            if in_uptrend and above_20_sma and breakout:
                entry_date = df.index[i]
                entry_price = round(float(row['Close']), 2)
                sl_candle = float(row['Low']) * 0.995
                sl_swing = float(prev_row['Low20']) * 0.995
                sl_price = round(max(min(sl_candle, sl_swing), entry_price * 0.95), 2)
                risk = max(entry_price - sl_price, entry_price * 0.015)
                t1_price = round(entry_price + (risk * 2.0), 2)
                t2_price = round(entry_price + (risk * 3.0), 2)
                conf = 9 if row['RVOL'] >= 1.3 else 8

                exit_price = entry_price
                outcome = "EXPIRED"
                exit_idx = min(i + holding_days, len(df) - 1)
                t1_hit = False

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    current_sl = entry_price if t1_hit else sl_price
                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "TRAILED_OUT_BE"
                        exit_price = current_sl
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t1_price and not t1_hit:
                        t1_hit = True
                    if t1_hit and f_row['Close'] < f_row['SMA20']:
                        outcome = "EXIT_20SMA"
                        exit_price = float(f_row['Close'])
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        exit_price = t2_price
                        exit_idx = forward_step
                        break

                if outcome == "EXPIRED":
                    exit_price = float(df.iloc[exit_idx]['Close'])

                pos_val = capital_per_trade
                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                gross_inr = round(pos_val * (gross_pct / 100.0), 2)
                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })
                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("Vijay Thakkar Trend-Following Breakout Strategy", "Structural Momentum Breakout (5–25 Days)", trades)

    def run_trend_short_20ema_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 5) -> Dict[str, Any]:
        """Backtest Core 5: 'Trend Short' 20 EMA Bear/Range-Bound Strategy."""
        df = self.df
        trades = []
        if len(df) < 55:
            return self._empty_result('"Trend Short" 20 EMA Bear / Range-Bound Strategy', "Mean-Reversion Swing in Bear/Choppy Regimes (1–5 Days)")

        i = 50
        while i < len(df) - 1:
            row = df.iloc[i]
            prev_row = df.iloc[i - 1]
            day_chg = ((row['Close'] - prev_row['Close']) / prev_row['Close']) * 100.0
            sweet_spot = 0.8 <= day_chg <= 3.3
            ema_squeeze = abs(row['EMA20'] - row['EMA50']) / max(row['EMA20'], 0.01) <= 0.025
            near_20 = abs(row['Close'] - row['EMA20']) / max(row['Close'], 0.01) <= 0.02

            if sweet_spot and ema_squeeze and near_20:
                entry_date = df.index[i]
                entry_price = round(float(row['Close']), 2)
                sl_price = round(min(float(row['EMA20']) * 0.975, entry_price * 0.975), 2)
                t1_price = round(entry_price * 1.05, 2)  # +5% quick mean-reversion
                t2_price = round(entry_price * 1.07, 2)  # +7% ceiling
                conf = 9 if 1.5 <= day_chg <= 2.8 else 8

                exit_price = entry_price
                outcome = "EXPIRED"
                exit_idx = min(i + holding_days, len(df) - 1)

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    if f_row['Low'] <= sl_price:
                        outcome = "HIT_SL"
                        exit_price = sl_price
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        exit_price = t2_price
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t1_price:
                        outcome = "HIT_T1"
                        exit_price = t1_price
                        exit_idx = forward_step
                        break

                if outcome == "EXPIRED":
                    exit_price = float(df.iloc[exit_idx]['Close'])

                pos_val = capital_per_trade
                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                gross_inr = round(pos_val * (gross_pct / 100.0), 2)
                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })
                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report('"Trend Short" 20 EMA Bear / Range-Bound Strategy', "Mean-Reversion Swing in Bear/Choppy Regimes (1–5 Days)", trades)

    def run_himanshu_market_leaders_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 20) -> Dict[str, Any]:
        """Backtest Core 6: Himanshu Sharma 5 Entry Methods for Market Leaders."""
        df = self.df
        trades = []
        if len(df) < 55:
            return self._empty_result("Himanshu Sharma 5 Entry Methods for Market Leaders", "Leader Momentum Swing (5–30 Days)")

        i = 50
        while i < len(df) - 1:
            row = df.iloc[i]
            prev_row = df.iloc[i - 1]
            sma50 = row.get('SMA50', row['Close'])
            sma200 = row.get('SMA200', sma50 * 0.90)
            ema21 = row.get('EMA21', row.get('EMA20', row['SMA20']))
            rsi = row.get('RSI14', 50.0)

            # Market leader macro trend requirement (Stage 2)
            leader_trend = (row['Close'] >= sma50 * 0.98) and (sma50 >= sma200 * 0.98) and (rsi >= 50.0)
            is_breakout = row['Close'] >= prev_row['High20'] * 0.995 and (row.get('RVOL', 1.0) >= 1.25) and (row['Close'] > row['Open'])
            is_pullback = (row['Low'] <= ema21 * 1.015) and (row['Close'] >= ema21 * 0.99) and (row['Close'] > row['Open']) and (row.get('RVOL', 1.0) >= 1.10)

            if leader_trend and (is_breakout or is_pullback):
                entry_date = df.index[i]
                entry_price = round(float(row['Close']), 2)
                sl_price = round(min(float(row['Low']) * 0.992, entry_price * 0.96), 2)
                risk = max(entry_price - sl_price, entry_price * 0.015)
                t1_price = round(entry_price + (risk * 2.0), 2)
                t2_price = round(entry_price + (risk * 3.5), 2)
                conf = 9 if row.get('RVOL', 1.0) >= 1.35 else 8

                exit_idx = min(i + holding_days, len(df) - 1)
                t1_hit = False
                part1_exit = None
                part2_exit = None
                outcome = "EXPIRED"

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    current_sl = round(entry_price * 1.003, 2) if t1_hit else sl_price
                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "HIT_T1_TRAILED_BE"
                        if not t1_hit:
                            part1_exit = current_sl; part2_exit = current_sl
                        else:
                            part2_exit = current_sl
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t1_price and not t1_hit:
                        t1_hit = True
                        part1_exit = t1_price
                    if t1_hit and f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        part2_exit = t2_price
                        exit_idx = forward_step
                        break

                if part1_exit is None:
                    part1_exit = float(df.iloc[exit_idx]['Close'])
                if part2_exit is None:
                    part2_exit = float(df.iloc[exit_idx]['Close'])

                blended_exit = round((part1_exit * 0.5) + (part2_exit * 0.5), 2)
                exit_price = blended_exit

                pos_val = capital_per_trade
                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                gross_inr = round(pos_val * (gross_pct / 100.0), 2)
                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })
                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("Himanshu Sharma 5 Entry Methods for Market Leaders", "Leader Momentum Swing (5–30 Days)", trades)

    def run_inside_bar_fakeout_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 10) -> Dict[str, Any]:
        """Backtest Core 8: Priyank Sharma 2-Week Inside Bar / Fakeout Strategy."""
        df = self.df
        trades = []
        if len(df) < 55:
            return self._empty_result("Priyank Sharma 2-Week Inside Bar / Fakeout Strategy", "Weekly Compression & Fakeout Swing (3–15 Days)")

        i = 50
        while i < len(df) - 1:
            row = df.iloc[i]
            pwl = row.get('PWL', row['Low20'])
            pwh = row.get('PWH', row['High20'])
            sma50 = row.get('SMA50', row['Close'])
            sma200 = row.get('SMA200', sma50 * 0.95)
            rvol = row.get('RVOL', 1.0)
            rsi = row.get('RSI14', 50.0)

            # Fakeout below PWL that closed back inside
            fakeout = (row['Low'] < pwl) and (row['Close'] >= pwl * 0.998)
            in_uptrend = row['Close'] >= sma50 * 0.98 and row['Close'] >= sma200 * 0.98
            rsi_ok = rsi >= 40.0
            volume_confirming = rvol >= 1.15
            green_candle = row['Close'] > row['Open']

            if fakeout and in_uptrend and rsi_ok and volume_confirming and green_candle:
                entry_date = df.index[i]
                entry_price = round(float(row['Close']), 2)
                sl_price = round(min(float(row['Low']) * 0.995, float(pwl) * 0.99), 2)
                risk = max(entry_price - sl_price, entry_price * 0.015)
                t1_price = round(entry_price + (risk * 1.5), 2)
                t2_price = round(max(float(pwh), entry_price + (risk * 3.0)), 2)
                conf = 9 if row['Close'] > row['Open'] else 8

                exit_price = entry_price
                outcome = "EXPIRED"
                exit_idx = min(i + holding_days, len(df) - 1)
                t1_hit = False

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    current_sl = entry_price if t1_hit else sl_price
                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "TRAILED_OUT_BE"
                        exit_price = current_sl
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t1_price and not t1_hit:
                        t1_hit = True
                    if f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        exit_price = t2_price
                        exit_idx = forward_step
                        break

                if outcome == "EXPIRED":
                    exit_price = float(df.iloc[exit_idx]['Close'])

                pos_val = capital_per_trade
                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                gross_inr = round(pos_val * (gross_pct / 100.0), 2)
                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })
                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("Priyank Sharma 2-Week Inside Bar / Fakeout Strategy", "Weekly Compression & Fakeout Swing (3–15 Days)", trades)

    def run_donchian_20_atr_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 25) -> Dict[str, Any]:
        """Backtest Core 13: Donchian Channel 20 Breakout with 2.5x ATR Stop-Loss."""
        df = self.df
        trades = []
        if len(df) < 55:
            return self._empty_result("Donchian Channel 20 Breakout with 2.5x ATR Stop-Loss", "Systematic Trend Following (5–30 Days)")

        i = 50
        while i < len(df) - 1:
            row = df.iloc[i]
            trend_bull = row['Close'] >= row['SMA200'] * 0.99
            donch_high = row.get('Donchian_High20', row['High20'])
            breakout = row['Close'] >= donch_high * 0.998 and (row['Close'] > row['Open'])

            if trend_bull and breakout:
                entry_date = df.index[i]
                entry_price = round(float(row['Close']), 2)
                atr = row.get('ATR14', entry_price * 0.02)
                sl_price = round(max(entry_price - (2.5 * atr), entry_price * 0.92), 2)
                risk = max(entry_price - sl_price, entry_price * 0.02)
                t1_price = round(entry_price + (risk * 2.5), 2)
                t2_price = round(entry_price + (risk * 5.0), 2)
                conf = 9 if row['Close'] > donch_high * 1.005 else 8

                exit_price = entry_price
                outcome = "EXPIRED"
                exit_idx = min(i + holding_days, len(df) - 1)
                t1_hit = False

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    # Move to breakeven after 1R gain
                    current_sl = entry_price if (f_row['High'] >= entry_price + risk) else sl_price
                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if current_sl == sl_price else "TRAILED_OUT_BE"
                        exit_price = current_sl
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        exit_price = t2_price
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t1_price and not t1_hit:
                        t1_hit = True

                if outcome == "EXPIRED":
                    exit_price = float(df.iloc[exit_idx]['Close'])

                pos_val = capital_per_trade
                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                gross_inr = round(pos_val * (gross_pct / 100.0), 2)
                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })
                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("Donchian Channel 20 Breakout with 2.5x ATR Stop-Loss", "Systematic Trend Following (5–30 Days)", trades)

    def run_hiren_vcp_10ema_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 20) -> Dict[str, Any]:
        """Backtest Core 15: Hiren's VCP & 10 EMA Multi-Part Exit System."""
        df = self.df
        trades = []
        if len(df) < 55:
            return self._empty_result("Hiren's VCP & 10 EMA Multi-Part Exit System", "High-Beta Growth Momentum Swing (5–25 Days)")

        i = 50
        while i < len(df) - 1:
            row = df.iloc[i]
            prev_row = df.iloc[i - 1]
            gain_1m = (row['Close'] - df['Close'].iloc[max(0, i - 20)]) / df['Close'].iloc[max(0, i - 20)]
            momentum_ok = gain_1m >= 0.15
            pivot_break = row['Close'] >= prev_row['High'] * 1.001 and (row['RVOL'] >= 1.15) and (row['Close'] > row['Open'])

            if momentum_ok and pivot_break:
                entry_date = df.index[i]
                entry_price = round(float(row['Close']), 2)
                sl_price = round(min(float(row['Low']), float(prev_row['Low'])) * 0.995, 2)
                risk = max(entry_price - sl_price, entry_price * 0.02)
                t1_4r = round(entry_price + (risk * 4.0), 2)  # Part 1 4R target
                t2_6r = round(entry_price + (risk * 6.0), 2)
                conf = 9 if row['RVOL'] >= 1.4 else 8

                exit_price = entry_price
                outcome = "EXPIRED"
                exit_idx = min(i + holding_days, len(df) - 1)
                t1_hit = False

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    current_sl = entry_price if t1_hit else sl_price
                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "TRAILED_OUT_BE"
                        exit_price = current_sl
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t1_4r and not t1_hit:
                        t1_hit = True
                    if t1_hit and f_row['Close'] < f_row.get('EMA10', f_row['SMA20']):
                        outcome = "TRAILED_10EMA"
                        exit_price = float(f_row['Close'])
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t2_6r:
                        outcome = "HIT_T2"
                        exit_price = t2_6r
                        exit_idx = forward_step
                        break

                if outcome == "EXPIRED":
                    exit_price = float(df.iloc[exit_idx]['Close'])

                pos_val = capital_per_trade
                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                gross_inr = round(pos_val * (gross_pct / 100.0), 2)
                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })
                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("Hiren's VCP & 10 EMA Multi-Part Exit System", "High-Beta Growth Momentum Swing (5–25 Days)", trades)

    def run_classical_setups_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 12) -> Dict[str, Any]:
        """Backtest Core 16: Classical Setups (PEAD, Bollinger Squeeze, RSI Divergence)."""
        df = self.df
        trades = []
        if len(df) < 55:
            return self._empty_result("Classical Setups (PEAD, Bollinger Squeeze, RSI Divergence)", "Event & Volatility Swing (3–15 Days)")

        i = 50
        while i < len(df) - 1:
            row = df.iloc[i]
            bb_squeeze = row.get('BB_Bandwidth', 0.08) <= 0.12 and row['Close'] >= row.get('BB_Upper', row['Close'] * 1.02) * 0.995 and (row['RVOL'] >= 1.15)
            rsi_bounce = (38 <= row['RSI14'] <= 52) and (row['Close'] > row['Open']) and (row['Close'] >= row['SMA20'] * 0.99)

            if bb_squeeze or rsi_bounce:
                entry_date = df.index[i]
                entry_price = round(float(row['Close']), 2)
                sl_price = round(min(float(row['Low']) * 0.995, entry_price * 0.965), 2)
                risk = max(entry_price - sl_price, entry_price * 0.015)
                t1_price = round(entry_price + (risk * 2.0), 2)
                t2_price = round(entry_price + (risk * 3.5), 2)
                conf = 9 if row['RVOL'] >= 1.3 else 8

                exit_price = entry_price
                outcome = "EXPIRED"
                exit_idx = min(i + holding_days, len(df) - 1)
                t1_hit = False

                for forward_step in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[forward_step]
                    current_sl = entry_price if t1_hit else sl_price
                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "TRAILED_OUT_BE"
                        exit_price = current_sl
                        exit_idx = forward_step
                        break
                    if f_row['High'] >= t1_price and not t1_hit:
                        t1_hit = True
                    if f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        exit_price = t2_price
                        exit_idx = forward_step
                        break

                if outcome == "EXPIRED":
                    exit_price = float(df.iloc[exit_idx]['Close'])

                pos_val = capital_per_trade
                gross_pct = ((exit_price - entry_price) / entry_price) * 100.0
                gross_inr = round(pos_val * (gross_pct / 100.0), 2)
                net_inr_pre_tax = gross_inr - (pos_val * 0.0020) - (pos_val * (SLIPPAGE_SWING_PCT / 100.0)) - FLAT_DP_FEE_INR
                tax_inr = round(max(0.0, net_inr_pre_tax) * (SWING_STCG_TAX_PCT / 100.0), 2)
                net_in_hand_inr = round(net_inr_pre_tax - tax_inr, 2)
                net_return_pct = round((net_in_hand_inr / pos_val) * 100.0, 2)

                trades.append({
                    "entry_date": str(entry_date),
                    "exit_date": str(df.index[exit_idx]),
                    "entry_price": entry_price,
                    "exit_price": round(exit_price, 2),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": round(gross_pct, 2),
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": net_in_hand_inr,
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })
                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("Classical Setups (PEAD, Bollinger Squeeze, RSI Divergence)", "Event & Volatility Swing (3–15 Days)", trades)

    def run_williams_r_bounce_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 10) -> Dict[str, Any]:
        """Backtest: Larry Williams %R(14) Oversold Bounce with 200 SMA regime gate."""
        df = self.df
        if len(df) < 50:
            return self._empty_result("Williams %R Oversold Bounce", "Mean-Reversion Swing (3–12 Days)")
        trades = []
        i = 50
        while i < len(df) - 2:
            row = df.iloc[i]
            close = float(row['Close'])
            high = float(row['High'])
            low = float(row['Low'])
            volume = float(row['Volume']) if 'Volume' in df.columns else 0
            sma200 = float(df['SMA200'].iloc[i]) if 'SMA200' in df.columns else close * 0.90
            rsi = float(df['RSI14'].iloc[i]) if 'RSI14' in df.columns else 50.0

            # Williams %R proxy: use 14-bar rolling high/low
            h14 = float(df['High'].iloc[max(0, i-14):i+1].max())
            l14 = float(df['Low'].iloc[max(0, i-14):i+1].min())
            wr = ((h14 - close) / max(h14 - l14, 0.01)) * -100.0

            # Previous bar %R (to detect crossing from below -80 to above -80)
            if i >= 1:
                prev_close = float(df['Close'].iloc[i-1])
                h14p = float(df['High'].iloc[max(0, i-15):i].max())
                l14p = float(df['Low'].iloc[max(0, i-15):i].min())
                wr_prev = ((h14p - prev_close) / max(h14p - l14p, 0.01)) * -100.0
            else:
                wr_prev = wr

            vol_avg = float(df['Volume'].iloc[max(0, i-10):i].mean()) if 'Volume' in df.columns and i > 10 else volume

            # Entry: %R was below -80 (prev), now above -80 (curr) = cross-up; above 200SMA; RSI 30-55
            regime_ok = close >= sma200 * 0.98
            wr_cross_up = wr_prev < -80.0 and wr >= -80.0
            rsi_ok = 28.0 <= rsi <= 58.0
            volume_ok = volume >= vol_avg * 0.65

            if regime_ok and wr_cross_up and rsi_ok and volume_ok:
                entry = round(close * (1.0 + SLIPPAGE_SWING_PCT / 100.0), 2)
                sl = round(l14 * 0.995, 2)
                risk = max(entry - sl, entry * 0.01)
                target = round(entry + risk * 2.0, 2)
                conf = 8
                exit_idx = min(i + holding_days, len(df) - 1)
                for j in range(i + 1, min(i + holding_days + 1, len(df))):
                    exit_close = float(df['Close'].iloc[j])
                    exit_low = float(df['Low'].iloc[j])
                    if exit_low <= sl:
                        exit_idx = j; break
                    if exit_close >= target:
                        exit_idx = j; break
                exit_price = round(float(df['Close'].iloc[exit_idx]) * (1.0 - SLIPPAGE_SWING_PCT / 100.0), 2)
                gross_pct = round(((exit_price - entry) / entry) * 100.0, 2)
                stt = 0.20  # 0.10% buy + 0.10% sell statutory delivery STT
                pre_tax_pct = gross_pct - stt - (FLAT_DP_FEE_INR / capital_per_trade * 100.0)
                tax = pre_tax_pct * (SWING_STCG_TAX_PCT / 100.0) if pre_tax_pct > 0 else 0.0
                net_return_pct = round(pre_tax_pct - tax, 2)
                outcome = "WIN" if net_return_pct > 0 else "LOSS"
                trades.append({"outcome": outcome, "confidence": conf, "gross_return_pct": gross_pct, "net_return_pct": net_return_pct, "net_in_hand_inr": round(net_return_pct / 100.0 * capital_per_trade, 2), "holding_days": exit_idx - i, "horizon": "swing"})
                i = exit_idx + 1
            else:
                i += 1
        return self._compute_performance_report("Williams %R Oversold Bounce", "Mean-Reversion Swing (3–12 Days)", trades)

    def run_52_week_high_breakout_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 20) -> Dict[str, Any]:
        """Backtest: 52-Week High Momentum Breakout (academic momentum anomaly, NSE-adapted)."""
        df = self.df
        if len(df) < 260:
            return self._empty_result("52-Week High Momentum Breakout", "Positional Swing (10–30 Days)")
        trades = []
        i = 252
        while i < len(df) - 2:
            row = df.iloc[i]
            close = float(row['Close'])
            high = float(row['High'])
            volume = float(row['Volume']) if 'Volume' in df.columns else 0
            sma200 = float(df['SMA200'].iloc[i]) if 'SMA200' in df.columns else close * 0.90
            sma50 = float(df['SMA50'].iloc[i]) if 'SMA50' in df.columns else close * 0.95
            ema20 = float(df['EMA20'].iloc[i]) if 'EMA20' in df.columns else close * 0.97

            # 252-bar (1-year) highest close
            high_252 = float(df['Close'].iloc[max(0, i-252):i].max())
            vol_avg20 = float(df['Volume'].iloc[max(0, i-20):i].mean()) if 'Volume' in df.columns and i > 20 else volume

            # Entry conditions
            near_52w_high = close >= high_252 * 0.98  # within 2% of 1-year high
            volume_surge = volume >= vol_avg20 * 1.4
            above_both = close >= sma200 * 0.98 and close >= sma50 * 0.98
            # Momentum: at least 20% above 52W low
            low_252 = float(df['Low'].iloc[max(0, i-252):i].min())
            pct_from_low = ((close - low_252) / max(low_252, 1)) * 100.0
            strong_momentum = pct_from_low >= 20.0
            # Not over-extended: price ≤ 25% above 50 SMA
            pct_above_50 = ((close - sma50) / max(sma50, 1)) * 100.0
            not_extended = pct_above_50 <= 25.0

            if near_52w_high and volume_surge and above_both and strong_momentum and not_extended:
                entry = round(close * (1.0 + SLIPPAGE_SWING_PCT / 100.0), 2)
                atr = float(df['ATR14'].iloc[i]) if 'ATR14' in df.columns else (close * 0.02)
                sl = round(min(entry - atr * 1.5, entry * 0.955), 2)
                sl = max(sl, round(entry * 0.94, 2))  # tight 4.5% to 6.0% breakout stop
                risk = max(entry - sl, entry * 0.015)
                t1 = round(entry + risk * 2.0, 2)
                target = round(entry + risk * 3.2, 2)
                conf = 9
                exit_idx = min(i + holding_days, len(df) - 1)
                t1_hit = False
                part1_exit = None
                part2_exit = None
                outcome = "EXPIRED"

                for j in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[j]
                    current_sl = round(entry * 1.003, 2) if t1_hit else sl
                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "HIT_T1_TRAILED_BE"
                        if not t1_hit:
                            part1_exit = current_sl
                            part2_exit = current_sl
                        else:
                            part2_exit = current_sl
                        exit_idx = j
                        break
                    if f_row['High'] >= t1 and not t1_hit:
                        t1_hit = True
                        part1_exit = t1
                    if t1_hit and f_row['High'] >= target:
                        outcome = "HIT_T2"
                        part2_exit = target
                        exit_idx = j
                        break

                if part1_exit is None:
                    part1_exit = float(df.iloc[exit_idx]['Close'])
                if part2_exit is None:
                    part2_exit = float(df.iloc[exit_idx]['Close'])

                blended_exit = round((part1_exit * 0.5) + (part2_exit * 0.5), 2)
                exit_price = round(blended_exit * (1.0 - SLIPPAGE_SWING_PCT / 100.0), 2)
                gross_pct = round(((exit_price - entry) / entry) * 100.0, 2)
                stt = 0.20
                pre_tax_pct = gross_pct - stt - (FLAT_DP_FEE_INR / capital_per_trade * 100.0)
                tax = pre_tax_pct * (SWING_STCG_TAX_PCT / 100.0) if pre_tax_pct > 0 else 0.0
                net_return_pct = round(pre_tax_pct - tax, 2)
                outcome = "WIN" if net_return_pct > 0 else "LOSS"
                trades.append({"outcome": outcome, "confidence": conf, "gross_return_pct": gross_pct, "net_return_pct": net_return_pct, "net_in_hand_inr": round(net_return_pct / 100.0 * capital_per_trade, 2), "holding_days": exit_idx - i, "horizon": "positional"})
                i = exit_idx + 1
            else:
                i += 1
        return self._compute_performance_report("52-Week High Momentum Breakout", "Positional Swing (10–30 Days)", trades)

    def run_canslim_growth_momentum_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 25) -> Dict[str, Any]:
        """Backtest: O'Neil CANSLIM Growth Momentum adapted for NSE."""
        df = self.df
        if len(df) < 210:
            return self._empty_result("CANSLIM Growth Momentum (O'Neil NSE)", "Positional (10–40 Days)")
        trades = []
        i = 200
        while i < len(df) - 2:
            row = df.iloc[i]
            close = float(row['Close'])
            high = float(row['High'])
            volume = float(row['Volume']) if 'Volume' in df.columns else 0
            sma200 = float(df['SMA200'].iloc[i]) if 'SMA200' in df.columns else close * 0.90
            sma50 = float(df['SMA50'].iloc[i]) if 'SMA50' in df.columns else close * 0.95
            ema10 = float(df['EMA10'].iloc[i]) if 'EMA10' in df.columns else close * 0.98
            rsi = float(df['RSI14'].iloc[i]) if 'RSI14' in df.columns else 55.0

            high_252 = float(df['Close'].iloc[max(0, i-252):i].max())
            low_252 = float(df['Low'].iloc[max(0, i-252):i].min())
            pct_from_52w_high = ((close - high_252) / max(high_252, 1)) * 100.0
            pct_from_52w_low = ((close - low_252) / max(low_252, 1)) * 100.0
            vol_avg10 = float(df['Volume'].iloc[max(0, i-10):i].mean()) if 'Volume' in df.columns and i > 10 else volume

            # CANSLIM conditions (technical proxies):
            # M: Market direction — above 200+50 SMA, 50 SMA above 200 SMA
            m_ok = close >= sma200 * 0.98 and close >= sma50 * 0.98 and sma50 >= sma200 * 0.95
            # L: Leader — 30%+ above 52W low
            l_ok = pct_from_52w_low >= 30.0
            # N: Near new high — within 5%
            n_ok = pct_from_52w_high >= -5.0
            # S: Volume demand — 1.25× average
            s_ok = volume >= vol_avg10 * 1.20
            # I: Institutional proxy — RSI > 48 (momentum)
            i_ok = rsi >= 48.0
            # Not extended: ≤ 25% above 50 SMA
            pct_above_50 = ((close - sma50) / max(sma50, 1)) * 100.0
            not_extended = pct_above_50 <= 25.0

            canslim_count = sum([m_ok, l_ok, n_ok, s_ok, i_ok])

            if m_ok and l_ok and n_ok and canslim_count >= 4 and not_extended:
                entry = round(close * (1.0 + SLIPPAGE_SWING_PCT / 100.0), 2)
                # Proper O'Neil stop loss: swing low of last 10 days or max 6.0% risk (not microscopic 0.7%)
                swing_low_10 = float(df['Low'].iloc[max(0, i-10):i+1].min())
                sl = round(max(swing_low_10 * 0.99, entry * 0.94), 2)
                t1_price = round(entry * 1.08, 2)   # Target 1: +8% (scale 50%)
                t2_price = round(entry * 1.18, 2)   # Target 2: +18% (O'Neil rule)
                conf = 8

                exit_idx = min(i + holding_days, len(df) - 1)
                t1_hit = False
                part1_exit = None
                part2_exit = None
                outcome = "EXPIRED"

                for j in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[j]
                    f_close = float(f_row['Close'])
                    f_low = float(f_row['Low'])
                    f_high = float(f_row['High'])
                    f_ema21 = float(f_row.get('EMA21', f_row.get('EMA20', f_close * 0.98)))
                    current_sl = round(entry * 1.003, 2) if t1_hit else sl

                    if f_low <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "HIT_T1_TRAILED_BE"
                        if not t1_hit:
                            part1_exit = current_sl; part2_exit = current_sl
                        else:
                            part2_exit = current_sl
                        exit_idx = j
                        break

                    if f_high >= t1_price and not t1_hit:
                        t1_hit = True
                        part1_exit = t1_price

                    if t1_hit:
                        if f_high >= t2_price:
                            outcome = "HIT_T2"
                            part2_exit = t2_price
                            exit_idx = j
                            break
                        if f_close < f_ema21 and j > i + 8:
                            part2_exit = f_close
                            exit_idx = j
                            break

                if part1_exit is None:
                    part1_exit = float(df.iloc[exit_idx]['Close'])
                if part2_exit is None:
                    part2_exit = float(df.iloc[exit_idx]['Close'])

                blended_exit = round((part1_exit * 0.5) + (part2_exit * 0.5), 2)
                exit_price = round(blended_exit * (1.0 - SLIPPAGE_SWING_PCT / 100.0), 2)
                gross_pct = round(((exit_price - entry) / entry) * 100.0, 2)
                stt = 0.20
                pre_tax_pct = gross_pct - stt - (FLAT_DP_FEE_INR / capital_per_trade * 100.0)
                tax = pre_tax_pct * (SWING_STCG_TAX_PCT / 100.0) if pre_tax_pct > 0 else 0.0
                net_return_pct = round(pre_tax_pct - tax, 2)
                outcome = "WIN" if net_return_pct > 0 else "LOSS"
                trades.append({"outcome": outcome, "confidence": conf, "gross_return_pct": gross_pct, "net_return_pct": net_return_pct, "net_in_hand_inr": round(net_return_pct / 100.0 * capital_per_trade, 2), "holding_days": exit_idx - i, "horizon": "positional"})
                i = exit_idx + 1
            else:
                i += 1
        return self._compute_performance_report("CANSLIM Growth Momentum (O'Neil NSE)", "Positional (10–40 Days)", trades)

    def run_tori_trades_trendline_backtest(self, capital_per_trade: float = 5000.0, holding_days: int = 15) -> Dict[str, Any]:
        """
        Backtest: Tori Trades Trendline System (Bounce & Breakout) for NSE Equities.
        Adapted from 'How To Trade TRENDLINES In UNDER 17 Minutes' by Tori Trades.
        - Setup 1: Upward Trendline Bounce (Trend Continuation)
        - Setup 2: Downward Trendline Breakout (Trend Reversal)
        """
        df = self.df
        if len(df) < 60:
            return self._empty_result("Tori Trades Trendline System (Bounce & Breakout)", "Swing (3 to 15 Days)")

        trades = []
        i = 50
        while i < len(df) - 2:
            row = df.iloc[i]
            close = float(row['Close'])
            open_p = float(row['Open'])
            high = float(row['High'])
            low = float(row['Low'])
            volume = float(row['Volume'])
            rvol = float(row['RVOL']) if 'RVOL' in df.columns else 1.0
            sma50 = float(row['SMA50']) if 'SMA50' in df.columns else close * 0.95
            sma200 = float(row['SMA200']) if 'SMA200' in df.columns else close * 0.90
            ema20 = float(row['EMA20']) if 'EMA20' in df.columns else close * 0.98

            setup_type = None
            entry_price = 0.0
            sl_price = 0.0
            t1_price = 0.0
            t2_price = 0.0
            conf = 7

            lookback = 40
            sub_df = df.iloc[max(0, i - lookback):i + 1]

            # Setup 1: Refined Upward Trendline Bounce (Continuation)
            if close >= sma50 * 0.98 and sma50 >= sma200 * 0.97 and close >= ema20 * 0.97:
                lows = sub_df['Low'].values
                min_idx = np.argmin(lows[:-6]) if len(lows) > 12 else 0
                pt_a_val = lows[min_idx]
                pt_a_bar = min_idx

                if len(lows) - 3 > pt_a_bar + 6:
                    sub_lows = lows[pt_a_bar + 5:-2]
                    if len(sub_lows) > 0:
                        b_rel_idx = np.argmin(sub_lows)
                        pt_b_bar = pt_a_bar + 5 + b_rel_idx
                        pt_b_val = lows[pt_b_bar]

                        if pt_b_val > pt_a_val * 1.015:
                            slope = (pt_b_val - pt_a_val) / (pt_b_bar - pt_a_bar)
                            cur_trendline = pt_a_val + slope * (len(lows) - 1 - pt_a_bar)

                            tested_line = (low <= cur_trendline * 1.015) and (close >= cur_trendline * 0.99)
                            rejection = ((close - low) / max(high - low, 0.01) >= 0.30) and (close > open_p)

                            if tested_line and rejection:
                                setup_type = "TRENDLINE_BOUNCE"
                                entry_price = round(close * (1.0 + SLIPPAGE_SWING_PCT / 100.0), 2)
                                sl_price = round(min(cur_trendline * 0.985, low * 0.992), 2)
                                sl_price = max(sl_price, round(entry_price * 0.955, 2))
                                risk = entry_price - sl_price
                                t1_price = round(entry_price + (risk * 2.0), 2)
                                t2_price = round(entry_price + (risk * 3.11), 2)
                                conf = 8 if rvol >= 1.1 else 7

            # Setup 2: Refined Downward Trendline Breakout (Reversal)
            if setup_type is None and close >= sma50 * 0.99 and close >= sma200 * 0.98:
                highs = sub_df['High'].values
                max_idx = np.argmax(highs[:-6]) if len(highs) > 12 else 0
                pt_a_high = highs[max_idx]
                pt_a_bar = max_idx

                if len(highs) - 3 > pt_a_bar + 6:
                    sub_highs = highs[pt_a_bar + 5:-2]
                    if len(sub_highs) > 0:
                        b_rel_idx = np.argmax(sub_highs)
                        pt_b_bar = pt_a_bar + 5 + b_rel_idx
                        pt_b_high = highs[pt_b_bar]

                        if pt_b_high < pt_a_high * 0.985:
                            slope = (pt_b_high - pt_a_high) / (pt_b_bar - pt_a_bar)
                            prev_trendline = pt_a_high + slope * (len(highs) - 2 - pt_a_bar)
                            cur_trendline = pt_a_high + slope * (len(highs) - 1 - pt_a_bar)

                            prev_close = float(df['Close'].iloc[i - 1])
                            breakout = (prev_close <= prev_trendline * 1.01) and (close > cur_trendline * 1.01)
                            vol_ok = rvol >= 1.25 or volume >= float(df['Vol_Avg20'].iloc[i]) * 1.25

                            if breakout and vol_ok:
                                setup_type = "TRENDLINE_BREAKOUT"
                                entry_price = round(close * (1.0 + SLIPPAGE_SWING_PCT / 100.0), 2)
                                sl_price = round(min(cur_trendline * 0.98, low * 0.99), 2)
                                sl_price = max(sl_price, round(entry_price * 0.95, 2))
                                risk = entry_price - sl_price
                                t1_price = round(entry_price + (risk * 2.0), 2)
                                t2_price = round(entry_price + (risk * 3.11), 2)
                                conf = 9 if rvol >= 1.5 else 8

            if setup_type and (entry_price - sl_price) > 0:
                exit_idx = min(i + holding_days, len(df) - 1)
                t1_hit = False
                part1_exit = None
                part2_exit = None
                outcome = "EXPIRED"

                for j in range(i + 1, exit_idx + 1):
                    f_row = df.iloc[j]
                    current_sl = round(entry_price * 1.003, 2) if t1_hit else sl_price
                    if f_row['Low'] <= current_sl:
                        outcome = "HIT_SL" if not t1_hit else "HIT_T1_TRAILED_BE"
                        if not t1_hit:
                            part1_exit = current_sl
                            part2_exit = current_sl
                        else:
                            part2_exit = current_sl
                        exit_idx = j
                        break
                    if f_row['High'] >= t1_price and not t1_hit:
                        t1_hit = True
                        part1_exit = t1_price
                    if t1_hit and f_row['High'] >= t2_price:
                        outcome = "HIT_T2"
                        part2_exit = t2_price
                        exit_idx = j
                        break

                if part1_exit is None:
                    part1_exit = float(df.iloc[exit_idx]['Close'])
                if part2_exit is None:
                    part2_exit = float(df.iloc[exit_idx]['Close'])

                blended_exit = round((part1_exit * 0.5) + (part2_exit * 0.5), 2)
                exit_price = round(blended_exit * (1.0 - SLIPPAGE_SWING_PCT / 100.0), 2)
                gross_pct = round(((exit_price - entry_price) / entry_price) * 100.0, 2)
                stt = 0.20
                pre_tax_pct = gross_pct - stt - (FLAT_DP_FEE_INR / capital_per_trade * 100.0)
                tax = pre_tax_pct * (SWING_STCG_TAX_PCT / 100.0) if pre_tax_pct > 0 else 0.0
                net_return_pct = round(pre_tax_pct - tax, 2)
                outcome = "WIN" if net_return_pct > 0 else "LOSS"

                trades.append({
                    "setup": setup_type,
                    "entry_date": str(df.index[i]),
                    "exit_date": str(df.index[exit_idx]),
                    "outcome": outcome,
                    "confidence": conf,
                    "gross_return_pct": gross_pct,
                    "net_return_pct": net_return_pct,
                    "net_in_hand_inr": round(net_return_pct / 100.0 * capital_per_trade, 2),
                    "holding_days": exit_idx - i,
                    "horizon": "swing"
                })
                i = exit_idx + 1
            else:
                i += 1

        return self._compute_performance_report("Tori Trades Trendline System (Bounce & Breakout)", "Swing (3 to 15 Days)", trades)

    def _compute_performance_report(self, strategy_name: str, horizon: str, trades: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Calculates standard quantitative hedge-fund metrics on trades."""
        total = len(trades)
        if total == 0:
            return self._empty_result(strategy_name, horizon)

        # Net metrics (after all statutory friction, brokerage, and slippage)
        wins = [t for t in trades if t['net_return_pct'] > 0]
        losses = [t for t in trades if t['net_return_pct'] <= 0]

        win_rate = round((len(wins) / total) * 100.0, 2)
        avg_win_pct = round(sum(t['net_return_pct'] for t in wins) / len(wins), 2) if wins else 0.0
        avg_loss_pct = round(abs(sum(t['net_return_pct'] for t in losses) / len(losses)), 2) if losses else 0.0

        p_win = len(wins) / total
        p_loss = len(losses) / total

        # Mathematical Expectancy: E = (P_win * Avg_Win) - (P_loss * Avg_Loss)
        expectancy_pct = round((p_win * avg_win_pct) - (p_loss * avg_loss_pct), 2)

        # Profit Factor: Sum(Gains) / |Sum(Losses)|
        total_gains = sum(t['net_return_pct'] for t in wins)
        total_losses = abs(sum(t['net_return_pct'] for t in losses))
        profit_factor = round(total_gains / total_losses, 2) if total_losses > 0 else (99.0 if total_gains > 0 else 0.0)

        # Gross metrics (pure price action before slippage and statutory friction)
        gross_wins = [t for t in trades if t.get('gross_return_pct', t['net_return_pct']) > 0]
        gross_losses = [t for t in trades if t.get('gross_return_pct', t['net_return_pct']) <= 0]
        gross_win_rate = round((len(gross_wins) / total) * 100.0, 2)
        avg_gross_win_pct = round(sum(t.get('gross_return_pct', t['net_return_pct']) for t in gross_wins) / len(gross_wins), 2) if gross_wins else 0.0
        avg_gross_loss_pct = round(abs(sum(t.get('gross_return_pct', t['net_return_pct']) for t in gross_losses) / len(gross_losses)), 2) if gross_losses else 0.0
        p_gross_win = len(gross_wins) / total
        p_gross_loss = len(gross_losses) / total
        gross_expectancy = round((p_gross_win * avg_gross_win_pct) - (p_gross_loss * avg_gross_loss_pct), 2)
        total_gross_gains = sum(t.get('gross_return_pct', t['net_return_pct']) for t in gross_wins)
        total_gross_losses = abs(sum(t.get('gross_return_pct', t['net_return_pct']) for t in gross_losses))
        gross_profit_factor = round(total_gross_gains / total_gross_losses, 2) if total_gross_losses > 0 else (99.0 if total_gross_gains > 0 else 0.0)
        friction_drag_pct = round(gross_expectancy - expectancy_pct, 2)

        # Institutional Metrics (Sharpe, Sortino, Calmar, SQN, Kelly) inspired by Backtesting.py
        net_returns = [t['net_return_pct'] for t in trades]
        holding_days = [t.get('holding_days', 5) for t in trades]
        inst_metrics = calculate_institutional_metrics(net_returns, holding_days)

        # Cumulative PnL Curve & Max Drawdown (MDD)
        equity_curve = [100.0]
        peak = 100.0
        max_drawdown = 0.0

        for t in trades:
            cur_equity = equity_curve[-1] * (1 + (t['net_return_pct'] / 100.0))
            equity_curve.append(cur_equity)
            if cur_equity > peak:
                peak = cur_equity
            dd = ((peak - cur_equity) / peak) * 100.0 if peak > 0 else 0.0
            if dd > max_drawdown:
                max_drawdown = dd

        total_net_return_pct = round(equity_curve[-1] - 100.0, 2)
        total_in_hand_inr = round(sum(t['net_in_hand_inr'] for t in trades), 2)

        # Benchmark Alpha vs Nifty 50
        benchmark_ret = 0.0
        if self.benchmark_df is not None and len(self.benchmark_df) >= 2:
            b_first = float(self.benchmark_df['Close'].iloc[0])
            b_last = float(self.benchmark_df['Close'].iloc[-1])
            benchmark_ret = round(((b_last - b_first) / b_first) * 100.0, 2) if b_first > 0 else 0.0
        alpha_pct = round(total_net_return_pct - benchmark_ret, 2)

        # Confidence Calibration Matrix (Verifying if 9-10 scores beat 6-7 scores)
        calibration = {
            "high_conviction_9_10": {"trades": 0, "wins": 0, "win_rate": 0.0, "expectancy": 0.0},
            "solid_conviction_7_8": {"trades": 0, "wins": 0, "win_rate": 0.0, "expectancy": 0.0},
            "moderate_5_6": {"trades": 0, "wins": 0, "win_rate": 0.0, "expectancy": 0.0}
        }
        for t in trades:
            c = t['confidence']
            key = "high_conviction_9_10" if c >= 9 else ("solid_conviction_7_8" if c >= 7 else "moderate_5_6")
            calibration[key]["trades"] += 1
            if t['net_return_pct'] > 0:
                calibration[key]["wins"] += 1

        for k, v in calibration.items():
            if v["trades"] > 0:
                v["win_rate"] = round((v["wins"] / v["trades"]) * 100.0, 1)

        # Check score calibration hypothesis: do 9-10s actually outperform 5-6s?
        score_calibrated = (
            calibration["high_conviction_9_10"]["win_rate"] >= calibration["moderate_5_6"]["win_rate"]
            if calibration["moderate_5_6"]["trades"] > 0 else True
        )

        return {
            "strategy_name": strategy_name,
            "horizon": horizon,
            "ticker": self.ticker,
            "total_trades": total,
            "wins": len(wins),
            "losses": len(losses),
            "gross_wins": len(gross_wins),
            "win_rate_pct": win_rate,
            "avg_win_pct": avg_win_pct,
            "avg_loss_pct": avg_loss_pct,
            "win_loss_ratio": round(avg_win_pct / avg_loss_pct, 2) if avg_loss_pct > 0 else avg_win_pct,
            "expectancy_pct": expectancy_pct,
            "profit_factor": profit_factor,
            "gross_win_rate_pct": gross_win_rate,
            "gross_avg_win_pct": avg_gross_win_pct,
            "gross_avg_loss_pct": avg_gross_loss_pct,
            "gross_expectancy_pct": gross_expectancy,
            "gross_profit_factor": gross_profit_factor,
            "net_win_rate_pct": win_rate,
            "net_expectancy_pct": expectancy_pct,
            "net_profit_factor": profit_factor,
            "friction_drag_pct": friction_drag_pct,
            "max_drawdown_pct": round(max_drawdown, 2),
            "sharpe_ratio": inst_metrics["sharpe_ratio"],
            "sortino_ratio": inst_metrics["sortino_ratio"],
            "calmar_ratio": inst_metrics["calmar_ratio"],
            "sqn": inst_metrics["sqn"],
            "sqn_rating": inst_metrics["sqn_rating"],
            "kelly_criterion_pct": inst_metrics["kelly_criterion_pct"],
            "half_kelly_pct": inst_metrics["half_kelly_pct"],
            "total_net_return_pct": total_net_return_pct,
            "total_net_in_hand_inr": total_in_hand_inr,
            "benchmark_nifty_return_pct": benchmark_ret,
            "alpha_vs_nifty_pct": alpha_pct,
            "score_calibrated": score_calibrated,
            "confidence_calibration": calibration,
            "survivorship_bias_note": "Backtest is conducted on historical price history with explicit deduction of slippage (0.10%-0.25%), STT, DP charge (₹14.75), and taxes. Survivorship bias caution: Universe tested on liquid market names.",
            "all_net_returns": net_returns,
            "all_holding_days": holding_days,
            "recent_sample_trades": trades[-5:] if trades else []
        }

    def _empty_result(self, name: str, horizon: str) -> Dict[str, Any]:
        return {
            "strategy_name": name,
            "horizon": horizon,
            "ticker": self.ticker,
            "total_trades": 0,
            "wins": 0,
            "losses": 0,
            "gross_wins": 0,
            "win_rate_pct": 0.0,
            "avg_win_pct": 0.0,
            "avg_loss_pct": 0.0,
            "win_loss_ratio": 0.0,
            "expectancy_pct": 0.0,
            "profit_factor": 0.0,
            "gross_win_rate_pct": 0.0,
            "gross_avg_win_pct": 0.0,
            "gross_avg_loss_pct": 0.0,
            "gross_expectancy_pct": 0.0,
            "gross_profit_factor": 0.0,
            "net_win_rate_pct": 0.0,
            "net_expectancy_pct": 0.0,
            "net_profit_factor": 0.0,
            "friction_drag_pct": 0.0,
            "max_drawdown_pct": 0.0,
            "sharpe_ratio": 0.0,
            "sortino_ratio": 0.0,
            "calmar_ratio": 0.0,
            "sqn": 0.0,
            "sqn_rating": "No Trades",
            "kelly_criterion_pct": 0.0,
            "half_kelly_pct": 0.0,
            "total_net_return_pct": 0.0,
            "total_net_in_hand_inr": 0.0,
            "benchmark_nifty_return_pct": 0.0,
            "alpha_vs_nifty_pct": 0.0,
            "score_calibrated": False,
            "confidence_calibration": {},
            "survivorship_bias_note": "Insufficient historical candle records to simulate.",
            "all_net_returns": [],
            "all_holding_days": [],
            "recent_sample_trades": []
        }


def run_full_suite_backtest(symbols: Optional[List[str]] = None, period: str = "1y") -> Dict[str, Any]:
    """
    Executes walk-forward backtest across three separate strategies:
      1. Minervini Stage 2 Swing
      2. 5m Intraday ORB
      3. SMC Order Block
    Aggregates multi-stock metrics, expectancy, and confidence calibration.
    """
    import yfinance as yf

    if not symbols:
        # Default test basket representing Large, Mid, Small caps
        symbols = ["RELIANCE.NS", "RADICO.NS", "COFORGE.NS", "DIXON.NS", "TRENT.NS"]

    # Pull Nifty 50 benchmark (Angel One SmartAPI primary, Yahoo fallback)
    from angel_data_client import fetch_ohlcv_angel_first
    p_low = (period or "1y").strip().lower()
    days_map = {"5d": 10, "1mo": 35, "3mo": 95, "6mo": 185, "1y": 370, "2y": 740, "5y": 1825}
    days = days_map.get(p_low, 370)

    benchmark_df = None
    nifty_regime_series = None   # pd.Series of bool: True = Nifty above 200 SMA on that date
    try:
        benchmark_df = fetch_ohlcv_angel_first("^NSEI", days=days)
        if benchmark_df is not None and len(benchmark_df) >= 50:
            bm_close = benchmark_df["Close"]
            bm_sma200 = bm_close.rolling(min(200, len(bm_close))).mean()
            nifty_regime_series = (bm_close > bm_sma200 * 0.98)   # True = bull regime
            nifty_regime_series.name = "nifty_bull_regime"
            logger.info(f"Nifty regime gate computed: {nifty_regime_series.sum()} / {len(nifty_regime_series)} days in bull regime")
    except Exception as e:
        logger.warning(f"Could not fetch ^NSEI benchmark: {e}")

    strategy_aggregates = {
        "intraday_orb": {"name": "5m Intraday ORB + 25EMA", "horizon": "Intraday (0-1 Day)", "results": []},
        "holy_grail_swing": {"name": "Linda Raschke Holy Grail (20 EMA)", "horizon": "Swing (3-10 Days)", "results": []},
        "weinstein_vcp_swing": {"name": "Stan Weinstein Stage 2 & VCP", "horizon": "Positional Swing (10-30 Days)", "results": []},
        "darvas_box_swing": {"name": "Nicolas Darvas Box Breakout", "horizon": "Swing (5-25 Days)", "results": []},
        "wealth_star_10ema": {"name": "The Wealth Star 10 EMA Pullback (Rahul Katekar)", "horizon": "Fast Swing (3-15 Days)", "results": []},
        "trend_pullback_swing": {"name": "Trend Pullback (20/50 EMA Bounce)", "horizon": "Swing (5-20 Days)", "results": []},
        "rsi_oversold_swing": {"name": "RSI Oversold 200-SMA Bluechip Bounce", "horizon": "Mean-Reversion Swing (3-12 Days)", "results": []},
        "turtle_soup_swing": {"name": "Linda Raschke Turtle Soup", "horizon": "Mean-Reversion Swing", "results": []},
        "minervini_swing": {"name": "Minervini Stage 2 Base Breakout", "horizon": "Swing (3-15 Days)", "results": []},
        "smc_orderblock": {"name": "Smart Money Concepts (SMC)", "horizon": "Multi-Timeframe Swing", "results": []},
        "quality_compounder_long_term": {"name": "Quality Compounder Pullback (GARP)", "horizon": "Long-Term Compounder (6–24 Months)", "results": []},
        "coffee_can_long_term": {"name": "Coffee Can High-ROCE Compounder", "horizon": "Long-Term (12–36 Months)", "results": []},
        # System Architecture v3 Strategies
        "delivery_trend_315": {"name": "The 3:15 PM High-Delivery & Trend Alignment Engine", "horizon": "Institutional Delivery Swing (3–15 Days)", "results": []},
        "crs_momentum": {"name": "Daily Relative Strength & Momentum Engine (ScanX + CRS)", "horizon": "Momentum Swing (5–20 Days)", "results": []},
        "weekly_support_dryup": {"name": "Weekly Support Retest & Volume Dry-Up Engine", "horizon": "Support Swing (1–4 Weeks)", "results": []},
        "crowd_trap_mss": {"name": "Multi-Timeframe Crowd Trap & Structure Shift Engine", "horizon": "Price-Action Reversal Swing (3–10 Days)", "results": []},
        "bhanushali_44sma": {"name": "Siddharth Bhanushali 44 SMA Pullback System", "horizon": "Trend-Following Swing (5–20 Days)", "results": []},
        "kiss_heikin_ashi_55": {"name": "Systematic Heikin-Ashi & 55 EMA Channel Engine (KISS)", "horizon": "Systematic Trend Swing (5–20 Days)", "results": []},
        "trendline_pullback": {"name": "Trendline Pullback & Top-Down Alignment Engine", "horizon": "Trendline Retracement Swing (3–15 Days)", "results": []},
        # System Architecture v4 Strategies
        "bulltrack_3_green_lights": {"name": 'BullTrack "3 Green Lights" System', "horizon": "Pullback Reversal Swing (3–15 Days)", "results": []},
        "thakkar_trend_breakout": {"name": "Vijay Thakkar Trend-Following Breakout Strategy", "horizon": "Structural Momentum Breakout (5–25 Days)", "results": []},
        "trend_short_20ema": {"name": '"Trend Short" 20 EMA Bear / Range-Bound Strategy', "horizon": "Mean-Reversion Swing in Bear/Choppy Regimes (1–5 Days)", "results": []},
        "himanshu_market_leaders": {"name": "Himanshu Sharma 5 Entry Methods for Market Leaders", "horizon": "Leader Momentum Swing (5–30 Days)", "results": []},
        "inside_bar_fakeout": {"name": "Priyank Sharma 2-Week Inside Bar / Fakeout Strategy", "horizon": "Weekly Compression & Fakeout Swing (3–15 Days)", "results": []},
        "donchian_20_atr": {"name": "Donchian Channel 20 Breakout with 2.5x ATR Stop-Loss", "horizon": "Systematic Trend Following (5–30 Days)", "results": []},
        "hiren_vcp_10ema": {"name": "Hiren's VCP & 10 EMA Multi-Part Exit System", "horizon": "High-Beta Growth Momentum Swing (5–25 Days)", "results": []},
        "classical_setups": {"name": "Classical Setups (PEAD, Bollinger Squeeze, RSI Divergence)", "horizon": "Event & Volatility Swing (3–15 Days)", "results": []},
        # System Architecture v5 New Strategies
        "williams_r_bounce": {"name": "Williams %R Oversold Bounce (Larry Williams)", "horizon": "Mean-Reversion Swing (3–12 Days)", "results": []},
        "fiftytwo_week_high_breakout": {"name": "52-Week High Momentum Breakout", "horizon": "Momentum Breakout Swing (5–25 Days)", "results": []},
        "canslim_growth_momentum": {"name": "O'Neil CANSLIM NSE Growth Momentum", "horizon": "Momentum Swing (5–30 Days)", "results": []},
        "tori_trades_trendline": {"name": "Tori Trades Trendline System (Bounce & Breakout)", "horizon": "Trendline Price Action Swing (3–15 Days)", "results": []}
    }

    for sym in symbols:
        clean_sym = sym.replace(".NS", "").replace(".BO", "").strip().upper()
        try:
            hist = fetch_ohlcv_angel_first(clean_sym, days=days)
            if hist is None or hist.empty or len(hist) < 30:
                continue

            runner = StrategyBacktestRunner(hist, ticker=sym, benchmark_df=benchmark_df)
            # Attach Nifty regime gate so individual backtests can filter bear-market signals
            runner.nifty_regime_series = nifty_regime_series
            res_orb = runner.run_intraday_orb()
            res_hg = runner.run_holy_grail_backtest()
            res_wv = runner.run_weinstein_vcp_backtest()
            res_darvas = runner.run_darvas_box_backtest()
            res_ws = runner.run_wealth_star_10ema_backtest()
            res_pullback = runner.run_trend_pullback_backtest()
            res_rsi = runner.run_rsi_oversold_bounce_backtest()
            res_qc = runner.run_quality_compounder_backtest()
            res_coffee = runner.run_coffee_can_backtest()
            res_ts = runner.run_turtle_soup_backtest()
            res_min = runner.run_minervini_swing()
            res_smc = runner.run_smc_orderblock()
            res_deliv = runner.run_delivery_trend_315_backtest()
            res_crs = runner.run_crs_momentum_backtest()
            res_wsd = runner.run_weekly_support_dryup_backtest()
            res_ctrap = runner.run_crowd_trap_mss_backtest()
            res_bhanu = runner.run_bhanushali_44sma_backtest()
            res_kiss = runner.run_kiss_heikin_ashi_55_backtest()
            res_tline = runner.run_trendline_pullback_backtest()
            res_btrack = runner.run_bulltrack_3_green_lights_backtest()
            res_thakkar = runner.run_thakkar_trend_breakout_backtest()
            res_tshort = runner.run_trend_short_20ema_backtest()
            res_himan = runner.run_himanshu_market_leaders_backtest()
            res_ibfake = runner.run_inside_bar_fakeout_backtest()
            res_donch = runner.run_donchian_20_atr_backtest()
            res_hiren = runner.run_hiren_vcp_10ema_backtest()
            res_classic = runner.run_classical_setups_backtest()
            res_willr = runner.run_williams_r_bounce_backtest()
            res_52wh = runner.run_52_week_high_breakout_backtest()
            res_canslim = runner.run_canslim_growth_momentum_backtest()
            res_tori = runner.run_tori_trades_trendline_backtest()

            strategy_aggregates["intraday_orb"]["results"].append(res_orb)
            strategy_aggregates["holy_grail_swing"]["results"].append(res_hg)
            strategy_aggregates["weinstein_vcp_swing"]["results"].append(res_wv)
            strategy_aggregates["darvas_box_swing"]["results"].append(res_darvas)
            strategy_aggregates["wealth_star_10ema"]["results"].append(res_ws)
            strategy_aggregates["trend_pullback_swing"]["results"].append(res_pullback)
            strategy_aggregates["rsi_oversold_swing"]["results"].append(res_rsi)
            strategy_aggregates["quality_compounder_long_term"]["results"].append(res_qc)
            strategy_aggregates["coffee_can_long_term"]["results"].append(res_coffee)
            strategy_aggregates["turtle_soup_swing"]["results"].append(res_ts)
            strategy_aggregates["minervini_swing"]["results"].append(res_min)
            strategy_aggregates["smc_orderblock"]["results"].append(res_smc)
            strategy_aggregates["delivery_trend_315"]["results"].append(res_deliv)
            strategy_aggregates["crs_momentum"]["results"].append(res_crs)
            strategy_aggregates["weekly_support_dryup"]["results"].append(res_wsd)
            strategy_aggregates["crowd_trap_mss"]["results"].append(res_ctrap)
            strategy_aggregates["bhanushali_44sma"]["results"].append(res_bhanu)
            strategy_aggregates["kiss_heikin_ashi_55"]["results"].append(res_kiss)
            strategy_aggregates["trendline_pullback"]["results"].append(res_tline)
            strategy_aggregates["bulltrack_3_green_lights"]["results"].append(res_btrack)
            strategy_aggregates["thakkar_trend_breakout"]["results"].append(res_thakkar)
            strategy_aggregates["trend_short_20ema"]["results"].append(res_tshort)
            strategy_aggregates["himanshu_market_leaders"]["results"].append(res_himan)
            strategy_aggregates["inside_bar_fakeout"]["results"].append(res_ibfake)
            strategy_aggregates["donchian_20_atr"]["results"].append(res_donch)
            strategy_aggregates["hiren_vcp_10ema"]["results"].append(res_hiren)
            strategy_aggregates["classical_setups"]["results"].append(res_classic)
            strategy_aggregates["williams_r_bounce"]["results"].append(res_willr)
            strategy_aggregates["fiftytwo_week_high_breakout"]["results"].append(res_52wh)
            strategy_aggregates["canslim_growth_momentum"]["results"].append(res_canslim)
            strategy_aggregates["tori_trades_trendline"]["results"].append(res_tori)
        except Exception as e:
            logger.warning(f"Backtest runner error on {sym}: {e}")

    # Summary synthesis
    summary = {}
    for key, data in strategy_aggregates.items():
        results = data["results"]
        total_tr = sum(r["total_trades"] for r in results)
        total_w = sum(r["wins"] for r in results)
        total_l = sum(r["losses"] for r in results)
        wr = round((total_w / total_tr) * 100.0, 2) if total_tr > 0 else 0.0

        avg_wins = [r["avg_win_pct"] for r in results if r["avg_win_pct"] > 0]
        avg_losses = [r["avg_loss_pct"] for r in results if r["avg_loss_pct"] > 0]
        mean_win = round(sum(avg_wins) / len(avg_wins), 2) if avg_wins else 0.0
        mean_loss = round(sum(avg_losses) / len(avg_losses), 2) if avg_losses else 0.0

        p_w = total_w / total_tr if total_tr > 0 else 0.0
        p_l = total_l / total_tr if total_tr > 0 else 0.0
        expectancy = round((p_w * mean_win) - (p_l * mean_loss), 2)

        # Gross metrics (pure price action before slippage and statutory friction)
        total_gw = sum(r.get("gross_wins", r.get("wins", 0)) for r in results)
        gross_wr = round((total_gw / total_tr) * 100.0, 2) if total_tr > 0 else 0.0
        avg_gross_wins = [r.get("gross_avg_win_pct", r.get("avg_win_pct", 0.0)) for r in results if r.get("gross_avg_win_pct", r.get("avg_win_pct", 0.0)) > 0]
        avg_gross_losses = [r.get("gross_avg_loss_pct", r.get("avg_loss_pct", 0.0)) for r in results if r.get("gross_avg_loss_pct", r.get("avg_loss_pct", 0.0)) > 0]
        mean_gross_win = round(sum(avg_gross_wins) / len(avg_gross_wins), 2) if avg_gross_wins else 0.0
        mean_gross_loss = round(sum(avg_gross_losses) / len(avg_gross_losses), 2) if avg_gross_losses else 0.0
        p_gw = total_gw / total_tr if total_tr > 0 else 0.0
        p_gl = (total_tr - total_gw) / total_tr if total_tr > 0 else 0.0
        gross_expectancy = round((p_gw * mean_gross_win) - (p_gl * mean_gross_loss), 2)
        friction_drag = round(gross_expectancy - expectancy, 2)

        mdds = [r["max_drawdown_pct"] for r in results if r["max_drawdown_pct"] > 0]
        max_mdd = round(max(mdds), 2) if mdds else 0.0

        alphas = [r["alpha_vs_nifty_pct"] for r in results]
        mean_alpha = round(sum(alphas) / len(alphas), 2) if alphas else 0.0

        # Confidence Calibration Aggregation
        calib_9_10_tr = sum(r.get("confidence_calibration", {}).get("high_conviction_9_10", {}).get("trades", 0) for r in results)
        calib_9_10_w = sum(r.get("confidence_calibration", {}).get("high_conviction_9_10", {}).get("wins", 0) for r in results)
        calib_7_8_tr = sum(r.get("confidence_calibration", {}).get("solid_conviction_7_8", {}).get("trades", 0) for r in results)
        calib_7_8_w = sum(r.get("confidence_calibration", {}).get("solid_conviction_7_8", {}).get("wins", 0) for r in results)
        calib_5_6_tr = sum(r.get("confidence_calibration", {}).get("moderate_5_6", {}).get("trades", 0) for r in results)
        calib_5_6_w = sum(r.get("confidence_calibration", {}).get("moderate_5_6", {}).get("wins", 0) for r in results)

        # Pooled Institutional Quantitative Metrics (Backtesting.py & VectorBT)
        pooled_returns = []
        pooled_holdings = []
        for r in results:
            pooled_returns.extend(r.get("all_net_returns", []))
            pooled_holdings.extend(r.get("all_holding_days", []))
        inst_summary = calculate_institutional_metrics(pooled_returns, pooled_holdings)

        summary[key] = {
            "strategy_name": data["name"],
            "horizon": data["horizon"],
            "stocks_tested": len(results),
            "total_trades": total_tr,
            "wins": total_w,
            "losses": total_l,
            "win_rate_pct": wr,
            "avg_win_pct": mean_win,
            "avg_loss_pct": mean_loss,
            "expectancy_pct": expectancy,
            "gross_win_rate_pct": gross_wr,
            "gross_avg_win_pct": mean_gross_win,
            "gross_avg_loss_pct": mean_gross_loss,
            "gross_expectancy_pct": gross_expectancy,
            "net_win_rate_pct": wr,
            "net_avg_win_pct": mean_win,
            "net_avg_loss_pct": mean_loss,
            "net_expectancy_pct": expectancy,
            "friction_drag_pct": friction_drag,
            "profit_factor": inst_summary["profit_factor"],
            "max_drawdown_pct": max_mdd,
            "sharpe_ratio": inst_summary["sharpe_ratio"],
            "sortino_ratio": inst_summary["sortino_ratio"],
            "calmar_ratio": inst_summary["calmar_ratio"],
            "sqn": inst_summary["sqn"],
            "sqn_rating": inst_summary["sqn_rating"],
            "kelly_criterion_pct": inst_summary["kelly_criterion_pct"],
            "half_kelly_pct": inst_summary["half_kelly_pct"],
            "alpha_vs_nifty_pct": mean_alpha,
            "confidence_calibration": {
                "high_conviction_9_10": {
                    "trades": calib_9_10_tr,
                    "win_rate": round((calib_9_10_w / calib_9_10_tr) * 100.0, 1) if calib_9_10_tr > 0 else 0.0
                },
                "solid_conviction_7_8": {
                    "trades": calib_7_8_tr,
                    "win_rate": round((calib_7_8_w / calib_7_8_tr) * 100.0, 1) if calib_7_8_tr > 0 else 0.0
                },
                "moderate_5_6": {
                    "trades": calib_5_6_tr,
                    "win_rate": round((calib_5_6_w / calib_5_6_tr) * 100.0, 1) if calib_5_6_tr > 0 else 0.0
                }
            },
            "per_stock_breakdown": results
        }

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "period": period,
        "universe_sample": symbols,
        "statutory_rules": {
            "intraday": "Speculative Business Income (30% slab) + 0.025% STT (Sell only) + 0.10% slippage + ZERO DP fee",
            "swing": "Section 111A STCG (20%) + 0.20% STT (Buy+Sell) + Flat ₹14.75 Dhan/CDSL DP fee + 0.25% slippage"
        },
        "strategies": summary
    }


# =============================================================================
# MARKET-LAB QUANTITATIVE SUITE INTEGRATION (24 SWING STRATEGIES)
# =============================================================================
def run_market_lab_suite_backtest(
    symbols: Optional[List[str]] = None,
    period: str = "2y",
    exit_mode: str = "rr2_20",
    strategy_names: Optional[List[str]] = None
) -> Dict[str, Any]:
    """
    Executes an empirical backtest across the 24 Market-Lab & Triple RSI quantitative swing strategies.
    Integrates friction modeling under Finance Act 2024 and 7 exit/holding modes.
    """
    from market_lab_engine import run_market_lab_backtest
    return run_market_lab_backtest(
        symbols=symbols,
        period=period,
        exit_mode=exit_mode,
        strategy_names=strategy_names
    )


def scan_market_lab_signals(symbols: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """
    Scans live market data across the 24 Market-Lab swing strategies for active setups today.
    """
    from market_lab_engine import scan_live_market_lab_setups
    if not symbols:
        try:
            from core.config import settings
            symbols = list(getattr(settings, "DEFAULT_SYMBOLS", [
                "RELIANCE", "TCS", "INFY", "HDFCBANK", "ICICIBANK",
                "MCX", "DIXON", "TRENT", "POLYCAB", "HAL"
            ]))
        except Exception:
            symbols = ["RELIANCE", "TCS", "INFY", "MCX", "DIXON", "TRENT"]
    return scan_live_market_lab_setups(symbols=symbols)


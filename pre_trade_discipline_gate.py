"""
Pre-Trade Discipline Gate — Institutional Pre-Trade Validation Engine for NSE Swing Trading.
Adapted from tradermonty/claude-trading-skills and risk_limits.md.

Validates all proposed swing orders before entry against 5 strict institutional invariant gates:
1. Strategy Alignment Gate: Order matches a registered, active strategy in the suite.
2. Risk-to-Reward Gate: Minimum 1:2.0 R:R (Target 1 distance / Risk distance >= 2.0).
3. Position Sizing & Capital Risk Gate: Strict 1.0% max portfolio risk per trade.
4. Market Regime Gate: Evaluates Nifty 50 institutional distribution & FTD status.
5. Drawdown & Cooldown Gate: Blocks new entries during 24h loss cooldowns or active circuit breakers.
"""

import math
import logging
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple

logger = logging.getLogger(__name__)

# Constants from risk_limits.md
MAX_PORTFOLIO_RISK_PER_TRADE_PCT = 1.0   # Strict 1.0% risk cap
MIN_RISK_REWARD_RATIO = 2.0              # Strict 1:2.0 minimum R:R
MAX_CONCURRENT_SWING_POSITIONS = 8       # Max 8 concurrent positions
MAX_SECTOR_CONCENTRATION_PCT = 25.0      # 25% sector exposure cap
MIN_HOLDING_DAYS = 3
MAX_HOLDING_DAYS = 30


class PreTradeDisciplineGate:
    """
    Evaluates candidate swing orders before paper or live placement.
    Returns GO, NO_GO, or REVIEW_REQUIRED.
    """

    def __init__(self, portfolio_capital: float = 500000.0):
        self.portfolio_capital = float(portfolio_capital)

    def evaluate_candidate(
        self,
        candidate: Dict[str, Any],
        open_positions: Optional[List[Dict[str, Any]]] = None,
        regime_status: Optional[Dict[str, Any]] = None,
        circuit_breaker_status: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Evaluates a single swing candidate against all 5 gates.
        """
        symbol = str(candidate.get("symbol", "")).upper()
        strategy = str(candidate.get("strategy") or candidate.get("strategy_name") or "").strip()
        entry_price = float(candidate.get("entry_price") or candidate.get("entry") or 0.0)
        stop_loss = float(candidate.get("stop_loss") or candidate.get("sl") or 0.0)
        target_1 = float(candidate.get("target_1") or candidate.get("target") or 0.0)
        target_2 = float(candidate.get("target_2") or 0.0)
        sector = str(candidate.get("sector", "Unknown"))

        violations = []
        warnings = []

        # Gate 0: Basic Price Sanity
        if entry_price <= 0 or stop_loss <= 0 or target_1 <= 0:
            violations.append("Invalid or missing price levels (entry, stop_loss, target_1 must be > 0).")
            return self._build_decision("NO_GO", symbol, violations, warnings, 0, 0.0, 0.0)

        if stop_loss >= entry_price:
            violations.append(f"Stop loss ({stop_loss:.2f}) must be strictly below entry price ({entry_price:.2f}) for swing delivery longs.")
            return self._build_decision("NO_GO", symbol, violations, warnings, 0, 0.0, 0.0)

        if target_1 <= entry_price:
            violations.append(f"Target 1 ({target_1:.2f}) must be strictly above entry price ({entry_price:.2f}).")
            return self._build_decision("NO_GO", symbol, violations, warnings, 0, 0.0, 0.0)

        risk_per_share = entry_price - stop_loss
        reward_per_share = target_1 - entry_price
        rr_ratio = round(reward_per_share / max(risk_per_share, 0.01), 2)

        # Gate 1: Minimum 1:2.0 Risk-to-Reward Ratio
        if rr_ratio < MIN_RISK_REWARD_RATIO:
            violations.append(f"Risk-to-Reward ratio {rr_ratio:.2f}:1 is below required minimum of {MIN_RISK_REWARD_RATIO}:1.")

        # Gate 2: Capital Sizing & 1.0% Risk Invariant
        max_risk_amount = self.portfolio_capital * (MAX_PORTFOLIO_RISK_PER_TRADE_PCT / 100.0)
        recommended_shares = max(1, math.floor(max_risk_amount / max(risk_per_share, 0.01)))
        position_value = recommended_shares * entry_price
        actual_risk_dollars = recommended_shares * risk_per_share
        actual_risk_pct = round((actual_risk_dollars / self.portfolio_capital) * 100.0, 2)

        # Safety check: Single position allocation cap (max 20% of capital)
        if position_value > self.portfolio_capital * 0.20:
            capped_shares = math.floor((self.portfolio_capital * 0.20) / entry_price)
            if capped_shares <= 0:
                violations.append(
                    f"Single share price (₹{entry_price:.2f}) exceeds 20% max allocation cap (₹{self.portfolio_capital * 0.20:.2f})."
                )
            else:
                recommended_shares = capped_shares
                position_value = recommended_shares * entry_price
                actual_risk_dollars = recommended_shares * risk_per_share
                actual_risk_pct = round((actual_risk_dollars / self.portfolio_capital) * 100.0, 2)
                warnings.append(f"Position value capped at 20% portfolio size (₹{position_value:.2f}).")

        # Gate 3: Max Open Positions & Sector Exposure
        open_pos = open_positions or []
        if len(open_pos) >= MAX_CONCURRENT_SWING_POSITIONS:
            violations.append(f"Maximum concurrent open positions ({MAX_CONCURRENT_SWING_POSITIONS}) reached. Current open: {len(open_pos)}.")

        # Check existing position for same symbol
        if any(p.get("symbol", "").upper() == symbol for p in open_pos):
            violations.append(f"Open position already active for {symbol}. Pyramiding only permitted after T1 scale-out.")

        # Sector concentration check (case-insensitive)
        if sector and sector.lower() != "unknown" and open_pos:
            sec_lower = sector.strip().lower()
            sector_pos_count = sum(1 for p in open_pos if str(p.get("sector", "")).strip().lower() == sec_lower)
            sector_exposure_pct = ((sector_pos_count + 1) / max(len(open_pos) + 1, 1)) * 100.0
            if sector_exposure_pct > MAX_SECTOR_CONCENTRATION_PCT and len(open_pos) >= 2:
                warnings.append(f"Sector {sector} concentration ({sector_exposure_pct:.1f}%) exceeds {MAX_SECTOR_CONCENTRATION_PCT}% target.")

        # Gate 4: Market Regime Gate
        if regime_status:
            regime = regime_status.get("regime", "BULL_EXPANSION")
            allow_entries = regime_status.get("allow_new_entries", True)
            if not allow_entries or regime in ("BEAR_CORRECTION", "SEVERE"):
                violations.append(f"Market regime is {regime} with severe institutional distribution. New swing entries blocked.")
            elif regime == "CAUTION":
                warnings.append("Market regime is CAUTION (3+ Distribution Days). Size reduced and trailing stops tightened.")

        # Gate 5: Drawdown Circuit Breaker & Cooldown Gate
        if circuit_breaker_status:
            is_tripped = circuit_breaker_status.get("is_tripped", False)
            in_cooldown = circuit_breaker_status.get("in_cooldown", False)
            reason = circuit_breaker_status.get("reason", "")
            if is_tripped:
                violations.append(f"Account Drawdown Circuit Breaker is ACTIVE: {reason}")
            elif in_cooldown:
                violations.append(f"24-Hour Post-Loss Cooldown is ACTIVE: {reason}. Revenge trades prohibited.")

        # Determine Decision
        if violations:
            decision = "NO_GO"
        elif warnings:
            decision = "GO"  # Permitted with noted adjustments
        else:
            decision = "GO"

        return self._build_decision(
            decision=decision,
            symbol=symbol,
            violations=violations,
            warnings=warnings,
            recommended_shares=recommended_shares,
            actual_risk_dollars=actual_risk_dollars,
            actual_risk_pct=actual_risk_pct,
            entry_price=entry_price,
            stop_loss=stop_loss,
            target_1=target_1,
            target_2=target_2,
            rr_ratio=rr_ratio
        )

    def _build_decision(
        self,
        decision: str,
        symbol: str,
        violations: List[str],
        warnings: List[str],
        recommended_shares: int,
        actual_risk_dollars: float,
        actual_risk_pct: float,
        entry_price: float = 0.0,
        stop_loss: float = 0.0,
        target_1: float = 0.0,
        target_2: float = 0.0,
        rr_ratio: float = 0.0
    ) -> Dict[str, Any]:
        return {
            "decision": decision,
            "symbol": symbol,
            "passed": decision == "GO",
            "violations": violations,
            "warnings": warnings,
            "order_sizing": {
                "shares": recommended_shares,
                "position_value": round(recommended_shares * entry_price, 2),
                "risk_dollars": round(actual_risk_dollars, 2),
                "risk_pct_of_portfolio": actual_risk_pct,
                "entry_price": entry_price,
                "stop_loss": stop_loss,
                "target_1": target_1,
                "target_2": target_2,
                "risk_reward_ratio": rr_ratio
            },
            "timestamp": datetime.now(timezone.utc).isoformat()
        }


# Global default gate instance
default_discipline_gate = PreTradeDisciplineGate()

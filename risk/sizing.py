"""
Capital Sizing & Statutory Tax Engine.
Enforces statutory accuracy under Finance Act 2024:
- Intraday: Section 43(5) Speculative Business Income (30% slab rate), 0.025% STT, ₹0 DP fee.
- Swing: Section 111A STCG (20%), 0.20% STT roundtrip, flat ₹14.75 Dhan/CDSL DP fee on delivery sell.
"""

import math
from typing import Dict, Any
from core.config import settings

FLAT_DP_FEE_INR = 14.75
SLIPPAGE_INTRADAY_PCT = 0.10
SLIPPAGE_SWING_PCT = 0.25
INTRADAY_TAX_SLAB_PCT = 30.0
SWING_STCG_TAX_PCT = 20.0


def calculate_position_size(
    entry: float,
    stop_loss: float,
    target_1: float,
    capital: float = settings.DEFAULT_CAPITAL_INR,
    risk_pct: float = settings.MAX_CAPITAL_RISK_PCT,
    symbol: str = "",
    horizon: str = "swing"
) -> Dict[str, Any]:
    """Budget-aware position sizer with statutory tax and fee deductions."""
    clean_entry = max(entry, 0.01)
    clean_sl = max(stop_loss, 0.01)
    clean_t1 = max(target_1, clean_entry)

    risk_per_share = max(clean_entry - clean_sl, clean_entry * 0.005)
    max_capital_risk = capital * (risk_pct / 100.0)

    # 1. Theoretical risk-based share count
    risk_shares = math.floor(max_capital_risk / risk_per_share)

    # 2. Hard budget ceiling
    cash_shares = math.floor(capital / clean_entry)

    # 3. Final shares
    if cash_shares >= 1:
        qty = max(1, min(risk_shares, cash_shares))
    else:
        qty = 0

    position_value = round(qty * clean_entry, 2)
    risk_inr = round(qty * risk_per_share, 2)
    gross_profit_inr = round(qty * (clean_t1 - clean_entry), 2)
    gross_return_pct = round(((clean_t1 - clean_entry) / clean_entry) * 100.0, 2)
    risk_to_reward = round((clean_t1 - clean_entry) / risk_per_share, 2) if risk_per_share > 0 else 1.8

    is_intraday = horizon.lower() in ("intraday", "orb", "0-1 day")

    if is_intraday:
        # Intraday: STT is 0.025% on sell only + Exchange/SEBI/GST ~0.03%
        stt_inr = round((qty * clean_t1) * 0.00025, 2)
        exchange_charges_inr = round(position_value * 0.0003, 2)
        statutory_charges_inr = round(stt_inr + exchange_charges_inr, 2)
        dp_charges_inr = 0.0  # Zero DP fee for intraday equity
        slippage_inr = round(position_value * (SLIPPAGE_INTRADAY_PCT / 100.0), 2)
        total_friction_inr = round(statutory_charges_inr + dp_charges_inr + slippage_inr, 2)

        net_gain_before_tax = max(0.0, round(gross_profit_inr - total_friction_inr, 2))
        tax_inr = round(net_gain_before_tax * (INTRADAY_TAX_SLAB_PCT / 100.0), 2)
        tax_regime_label = "30% Speculative Business Slab (Sec 43(5))"
    else:
        # Swing / Delivery: STT is 0.10% buy + 0.10% sell = 0.20% + Exchange/GST ~0.03%
        stt_inr = round(position_value * 0.0020, 2)
        exchange_charges_inr = round(position_value * 0.0003, 2)
        statutory_charges_inr = round(stt_inr + exchange_charges_inr, 2)
        dp_charges_inr = FLAT_DP_FEE_INR if qty > 0 else 0.0
        slippage_inr = round(position_value * (SLIPPAGE_SWING_PCT / 100.0), 2)
        total_friction_inr = round(statutory_charges_inr + dp_charges_inr + slippage_inr, 2)

        net_gain_before_tax = max(0.0, round(gross_profit_inr - total_friction_inr, 2))
        tax_inr = round(net_gain_before_tax * (SWING_STCG_TAX_PCT / 100.0), 2)
        tax_regime_label = "20% STCG Tax (Sec 111A) + Flat ₹14.75 DP Fee"

    net_in_hand_inr = round(gross_profit_inr - total_friction_inr - tax_inr, 2)
    net_after_tax_pct = round((net_in_hand_inr / position_value) * 100.0, 2) if position_value > 0 else 0.0

    clean_sym = symbol.replace(".NS", "").replace(".BO", "")
    if qty > 0:
        summary_line = (
            f"💡 <b>₹{capital:,.0f} Budget Plan ({horizon.title()}):</b> Buy <b>{qty} shares</b> of {clean_sym} "
            f"@ ₹{clean_entry:,.2f} (Total: ₹{position_value:,.2f}) ➔ "
            f"Net in Hand (Post {tax_regime_label} & Slippage): <b>+₹{net_in_hand_inr:,.2f} (+{net_after_tax_pct}%)</b> "
            f"[Gross: +₹{gross_profit_inr:,.2f}, Tax: -₹{tax_inr:,.2f}, DP: ₹{dp_charges_inr:.2f}] | Max Risk: <b>₹{risk_inr:,.2f}</b>"
        )
    else:
        summary_line = (
            f"⚠️ <b>Budget Note:</b> 1 share of {clean_sym} (₹{clean_entry:,.2f}) "
            f"exceeds your ₹{capital:,.0f} test budget. Requires minimum capital of ₹{clean_entry:,.2f}."
        )

    return {
        "capital": capital,
        "quantity": qty,
        "position_value": position_value,
        "risk_per_share": round(risk_per_share, 2),
        "total_risk_inr": risk_inr,
        "gross_profit_inr": gross_profit_inr,
        "expected_profit_inr": gross_profit_inr,
        "expected_return_pct": gross_return_pct,
        "statutory_charges_inr": statutory_charges_inr,
        "dp_charges_inr": dp_charges_inr,
        "slippage_inr": slippage_inr,
        "total_friction_inr": total_friction_inr,
        "tax_inr": tax_inr,
        "stcg_tax_inr": tax_inr,
        "tax_regime": tax_regime_label,
        "net_in_hand_inr": net_in_hand_inr,
        "net_after_tax_pct": net_after_tax_pct,
        "risk_reward_ratio": f"1 : {risk_to_reward}",
        "affordable": qty > 0,
        "one_line_summary": summary_line,
        "horizon": horizon
    }

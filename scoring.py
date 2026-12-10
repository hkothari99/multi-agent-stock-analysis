"""
Deterministic Scoring & Tri-Horizon Debate Engine with Grounding Verifier.
Evaluates evidence bundles across three distinct trading horizons:
  1. Intraday (0-1 day: RVOL surges, day-range momentum, tight ATR stop-loss)
  2. Swing Trade (3-15 days: 20-day SMA, 52w breakout, swing-low support, 1:2.5+ RR)
  3. Long Term (6-24 months: valuation upside, analyst consensus, fundamental moat)

Computes exact mathematical:
  - Entry Price
  - Stop Loss
  - Target 1 & Target 2
  - Risk-to-Reward Ratio (RR)
"""

import re
import math
from typing import Dict, Any, List, Set, Tuple


def extract_numbers_from_evidence(evidence: Dict[str, Any]) -> Set[float]:
    """Extract all valid numeric values present in an evidence bundle."""
    numbers: Set[float] = set()

    def walk(obj):
        if isinstance(obj, (int, float)) and not isinstance(obj, bool):
            val = float(obj)
            if not math.isnan(val) and not math.isinf(val):
                numbers.add(round(val, 2))
                numbers.add(round(abs(val), 2))
                numbers.add(float(int(abs(val))))
        elif isinstance(obj, dict):
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(evidence)
    return numbers


def verify_grounding(evidence: Dict[str, Any], texts: List[str]) -> Tuple[bool, List[str]]:
    """Checks if numbers cited in text trace back to the evidence bundle or calculated levels."""
    evidence_nums = extract_numbers_from_evidence(evidence)
    untraced = []
    num_pattern = re.compile(r'(?<![A-Za-z0-9_])[-+]?\d+(?:\.\d+)?')

    # Common mathematical constants and percentages
    common_constants = {
        0.0, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 10.0, 15.0, 20.0,
        25.0, 30.0, 50.0, 52.0, 60.0, 70.0, 75.0, 80.0, 85.0, 90.0, 100.0
    }

    for text in texts:
        if not text:
            continue
        matches = num_pattern.findall(text)
        for m in matches:
            try:
                val = float(m)
                abs_val = round(abs(val), 2)
                if abs_val in common_constants:
                    continue
                matched = False
                for ev in evidence_nums:
                    if abs(ev - abs_val) < 0.2 or (ev != 0 and abs(ev - abs_val) / abs(ev) < 0.05):
                        matched = True
                        break
                if not matched:
                    untraced.append(f"{m} in '{text[:40]}...'")
            except ValueError:
                pass

    return (len(untraced) == 0, untraced)


def _clean_float(val: Any, fallback: float) -> float:
    """Safely cast value to float, replacing None, NaN, or Inf with fallback."""
    try:
        if val is None:
            return fallback
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return fallback
        return f
    except (ValueError, TypeError):
        return fallback


def calculate_trade_levels(price_dict: Dict[str, Any], technicals_dict: Dict[str, Any], range_52w: Dict[str, Any], analyst_dict: Dict[str, Any]) -> Dict[str, Any]:
    """
    Calculate precise algorithmic trade levels:
    - Intraday levels (Entry, SL, T1, T2, RR)
    - Swing levels (Entry, SL, T1, T2, RR)
    - Long Term fair value and targets
    Guaranteed clean JSON serialization with zero NaN or Inf.
    """
    live = _clean_float(price_dict.get("live"), 100.0)
    day_high = _clean_float(price_dict.get("day_high"), live * 1.01)
    day_low = _clean_float(price_dict.get("day_low"), live * 0.99)
    day_range = max(day_high - day_low, live * 0.015)

    swing_high = _clean_float(technicals_dict.get("swing_high"), live * 1.05)
    swing_low = _clean_float(technicals_dict.get("swing_low"), live * 0.95)
    hi_52w = _clean_float(range_52w.get("high"), live * 1.1)

    # 1. Intraday Calculation (TRADEMOVES 15m ORB + 8 EMA Calibration)
    intra_entry = round(live, 2)
    ema_8 = _clean_float(technicals_dict.get("ema_8"), live)
    if ema_8 > 0 and 0.003 < (abs(live - ema_8) / live) < 0.025:
        intra_risk = max(round(abs(live - ema_8), 2), round(live * 0.008, 2))
    else:
        intra_risk = max(round(day_range * 0.65, 2), round(live * 0.009, 2))
    intra_sl = round(intra_entry - intra_risk, 2)
    intra_t1 = round(intra_entry + (intra_risk * 1.5), 2)
    intra_t2 = round(intra_entry + (intra_risk * 2.0), 2)
    intra_rr = "1 : 1.5"

    # 2. Swing Trade Calculation (3-15 days)
    swing_entry = round(live, 2)
    swing_risk = max(round(live - swing_low, 2), round(day_range * 1.8, 2), round(live * 0.03, 2))
    swing_risk = min(swing_risk, round(live * 0.05, 2))
    swing_sl = round(swing_entry - swing_risk, 2)

    swing_t1 = round(max(swing_high, swing_entry + (swing_risk * 2.2)), 2)
    swing_t2 = round(max(hi_52w, swing_entry + (swing_risk * 3.5)), 2)
    swing_rr = "1 : 2.6"

    # Quantitative Dynamic Swing Hold Period (ATR & Momentum Velocity Analysis)
    rvol = _clean_float(technicals_dict.get("rvol"), 1.0)
    t1_pct = round(((swing_t1 - swing_entry) / swing_entry) * 100, 2)
    daily_range_pct = max(0.8, round((day_range / live) * 100, 2))
    vol_velocity = max(0.5, min(2.0, rvol)) * 0.70
    daily_prog_pct = max(0.6, daily_range_pct * vol_velocity)
    expected_days = max(3, min(21, math.ceil(t1_pct / daily_prog_pct)))
    hold_min = max(2, expected_days - 2)
    hold_max = min(25, expected_days + 4)
    swing_timeframe_str = f"{hold_min} to {hold_max} Trading Days"
    swing_hold_rationale = (
        f"Target 1 (+{t1_pct:.1f}%) requires {round(t1_pct / daily_range_pct, 1)}x daily range ({daily_range_pct}%). "
        f"At {rvol:.1f}x volume momentum, optimal holding window is {hold_min} to {hold_max} trading days."
    )

    # 3. Long Term Horizon (6-24 months)
    raw_target_mean = analyst_dict.get("target_mean")
    target_mean = _clean_float(raw_target_mean, 0.0)
    if target_mean > live:
        lt_target_1 = round(target_mean, 2)
        lt_target_2 = round(target_mean * 1.15, 2)
        lt_upside = round(((lt_target_1 - live) / live) * 100, 1)
    else:
        lt_target_1 = round(live * 1.25, 2)
        lt_target_2 = round(live * 1.50, 2)
        lt_upside = 25.0

    lt_sl = round(live * 0.82, 2)

    return {
        "intraday": {
            "entry": intra_entry,
            "stop_loss": intra_sl,
            "target_1": intra_t1,
            "target_2": intra_t2,
            "risk_per_share": intra_risk,
            "risk_reward": intra_rr,
            "timeframe": "Disabled (Investor Mandate: 100% Swing & Long-Term Only)",
            "status": "DISABLED"
        },
        "swing": {
            "entry": swing_entry,
            "stop_loss": swing_sl,
            "target_1": swing_t1,
            "target_2": swing_t2,
            "risk_per_share": swing_risk,
            "risk_reward": swing_rr,
            "timeframe": swing_timeframe_str,
            "estimated_hold_days": swing_timeframe_str,
            "hold_rationale": swing_hold_rationale
        },
        "long_term": {
            "entry": swing_entry,
            "stop_loss": lt_sl,
            "target_1": lt_target_1,
            "target_2": lt_target_2,
            "risk_per_share": round(swing_entry - lt_sl, 2),
            "risk_reward": f"1 : {round((lt_target_1 - swing_entry) / max(0.01, swing_entry - lt_sl), 1)}",
            "upside_pct": lt_upside,
            "timeframe": "6 to 24 Months (Wealth Compounder)",
            "estimated_hold_days": "6 to 24 Months",
            "hold_rationale": f"Long-term compounder target (+{lt_upside:.1f}%) backed by fundamental earnings growth and low debt."
        }
    }


def evaluate_deterministic(evidence: Dict[str, Any]) -> Dict[str, Any]:
    """
    Comprehensive multi-agent evaluation covering:
    - Bull / Bear conviction
    - Specialist perspectives (Tech, Funda, News)
    - Judge binding verdict
    - Exact Tri-Horizon levels: Intraday, Swing, and Long Term
    """
    price = evidence.get("price", {})
    range_52w = evidence.get("range_52w", {})
    technicals = evidence.get("technicals", {})
    analyst = evidence.get("analyst", {})
    news = evidence.get("news", {})

    live_price = float(price.get("live") or 0.0)
    day_chg = float(price.get("day_change_pct") or 0.0)
    pos_52w = float(range_52w.get("position_pct") or 50.0)
    pct_from_hi = range_52w.get("pct_from_high")
    rvol = float(technicals.get("rvol") or 1.0)
    price_vs_sma = float(technicals.get("price_vs_sma_pct") or 0.0)
    win_ret = float(technicals.get("window_return_pct") or 0.0)
    day_range_pos = float(technicals.get("day_range_position_pct") or 50.0)
    trend = technicals.get("trend") or "sideways"

    upside_pct = analyst.get("upside_pct")
    buy_pct = analyst.get("buy_pct")
    sell_pct = analyst.get("sell_pct")

    pos_news = news.get("positive", 0)
    neg_news = news.get("negative", 0)

    # 1. Bull Scoring
    bull_score = 0
    bull_reasons = []

    if rvol >= 2.0:
        bull_score += 18
        bull_reasons.append(f"Institutional volume surge at {rvol}x average")
    elif rvol >= 1.3:
        bull_score += 10
        bull_reasons.append(f"Elevated trading volume at {rvol}x average")

    if pos_52w >= 85.0:
        bull_score += 16
        bull_reasons.append(f"Breakout near 52-week high at {pos_52w}% range")
    elif pos_52w >= 70.0:
        bull_score += 8

    if price_vs_sma > 0 and trend == "up":
        bull_score += 15
        bull_reasons.append(f"Price +{price_vs_sma}% above rising SMA in clear uptrend")
    elif price_vs_sma > 0:
        bull_score += 8

    if day_range_pos >= 70.0:
        bull_score += 14
        bull_reasons.append(f"Strong session close at top {day_range_pos}% of daily range")

    if upside_pct is not None and upside_pct >= 10.0:
        bull_score += 15
        bull_reasons.append(f"Broker target implies {upside_pct}% upside")
    elif upside_pct is not None and upside_pct > 0:
        bull_score += 7

    if buy_pct is not None and buy_pct >= 80.0:
        bull_score += 10
        bull_reasons.append(f"Strong analyst consensus with {buy_pct}% buy ratings")

    if pos_news > neg_news:
        bull_score += 8
        bull_reasons.append(f"Positive sentiment with {pos_news} positive headline(s)")

    if win_ret > 0:
        bull_score += 8
        bull_reasons.append(f"Positive 30-day momentum of +{win_ret}%")

    bull_score = min(100, max(0, bull_score))
    if not bull_reasons:
        bull_reasons.append(f"Day change of {day_chg}%")

    # 2. Bear Scoring
    bear_score = 0
    bear_reasons = []

    if rvol < 0.9:
        bear_score += 14
        bear_reasons.append(f"Weak volume participation at {rvol}x average")

    if pos_52w < 30.0:
        bear_score += 18
        bear_reasons.append(f"Lagging near 52-week low at {pos_52w}% range")
    elif pos_52w < 45.0:
        bear_score += 8

    if price_vs_sma < 0 or trend == "down":
        bear_score += 15
        bear_reasons.append(f"Downtrend pressure: {price_vs_sma}% below SMA")

    if upside_pct is not None and upside_pct <= 0:
        bear_score += 15
        bear_reasons.append(f"Price target exhausted at {upside_pct}% headroom")
    elif upside_pct is None:
        bear_score += 5
        bear_reasons.append("Analyst target data unavailable")

    if buy_pct is not None and buy_pct < 55.0:
        bear_score += 12
        bear_reasons.append(f"Low institutional conviction: {buy_pct}% buy consensus")

    if pct_from_hi is not None and pct_from_hi <= -20.0:
        bear_score += 10
        bear_reasons.append(f"Down {pct_from_hi}% from 52-week peak")

    if sell_pct is not None and sell_pct >= 20.0:
        bear_score += 10
        bear_reasons.append(f"Elevated institutional caution: {sell_pct}% sell ratings")

    if neg_news > pos_news:
        bear_score += 10
        bear_reasons.append(f"Adverse newsflow with {neg_news} negative headline(s)")

    if day_range_pos <= 30.0:
        bear_score += 10
        bear_reasons.append(f"Weak close at lower {day_range_pos}% of daily range")

    bear_score = min(100, max(0, bear_score))
    if not bear_reasons:
        bear_reasons.append("No immediate structural breakdowns identified")

    # 3. Specialist Scores
    tech_reasons = [f"RVOL: {rvol}x", f"Trend: {trend.upper()}", f"vs SMA: {price_vs_sma}%"]
    if technicals.get("vwap") is not None:
        vwap_dist = technicals.get("vwap_distance_pct", 0.0)
        vwap_tag = "Above VWAP" if technicals.get("above_vwap") else "Below VWAP"
        tech_reasons.append(f"{vwap_tag} ({vwap_dist:+.2f}%)")
        if technicals.get("orb_breakout"):
            bull_score = min(100, bull_score + 5)
            bull_reasons.insert(0, f"15m ORB breakout above ₹{technicals.get('orb_high')} & VWAP")

    tech_score = int(min(100, max(0, 50 + (price_vs_sma * 1.5) + ((rvol - 1.0) * 15))))
    fund_score = int(min(100, max(0, 50 + (upside_pct * 1.2 if upside_pct is not None else 0))))
    news_score = min(100, max(0, 50 + (pos_news - neg_news) * 15))
    news_tone = "Positive" if pos_news > neg_news else ("Negative" if neg_news > pos_news else "Neutral")

    # 3.5 Sector Tailwind & Institutional Rotation Filter (Phase 11)
    sym = evidence.get("symbol") or price.get("symbol") or ""
    sector_tailwind = None
    if sym:
        try:
            from sector_rotation import get_sector_tailwind_score
            sector_tailwind = get_sector_tailwind_score(sym)
            sec_adj = sector_tailwind.get("confidence_adjustment", 0)
            if sec_adj > 0:
                bull_score = min(100, bull_score + sec_adj)
                bull_reasons.insert(0, sector_tailwind.get("reasoning", "Sector Tailwind"))
            elif sec_adj < 0:
                bear_score = min(100, bear_score + abs(sec_adj))
                bear_reasons.insert(0, sector_tailwind.get("reasoning", "Sector Headwind"))
        except Exception:
            pass

    # 3.55 Upstream Sector Momentum Agent Handoff (Single-purpose Sector Radar)
    sec_agent_sig = evidence.get("sector_agent_signal") if isinstance(evidence.get("sector_agent_signal"), dict) else None
    if sec_agent_sig:
        sec_delta = int(sec_agent_sig.get("confidence_delta", 0) or 0)
        # Blend gently (+5 / -5) alongside Mansfield RS so live NSE breadth reinforces without double-counting
        adj_blend = int(round(sec_delta * 0.5))
        if sec_agent_sig.get("sector_going_up"):
            bull_score = min(100, bull_score + max(0, adj_blend))
            bull_reasons.insert(0, sec_agent_sig.get("agent_message", "Sector Radar confirms rising sector"))
        elif sec_agent_sig.get("status") == "GOING_DOWN":
            bear_score = min(100, bear_score + abs(adj_blend))
            bear_reasons.insert(0, sec_agent_sig.get("agent_message", "Sector Radar warns falling sector"))

    # 3.6 Self-Learning Memory Engine & Bayesian Calibration (Phase 12)
    bayesian_edge = None
    if sym:
        try:
            from memory.trading_memory import query_bayesian_edge
            sec_quad = (sector_tailwind.get("quadrant") if sector_tailwind else "NEUTRAL") or "NEUTRAL"
            
            strat_label = "Minervini VCP / Stage 2 Breakout"
            if rvol >= 2.0 and day_range_pos >= 70:
                strat_label = "High Momentum Breakout"

            _live_breadth = 58.0
            try:
                from market_breadth import get_market_breadth_score
                _b_res = get_market_breadth_score()
                _live_breadth = float(_b_res.get("composite_score") or _b_res.get("pct_above_20_dma") or 58.0)
            except Exception:
                pass
            bayesian_edge = query_bayesian_edge(
                strategy=strat_label,
                market_breadth_pct=_live_breadth,
                sector_quadrant=sec_quad,
                symbol=sym
            )
            b_adj = bayesian_edge.get("confidence_adjustment", 0)
            if b_adj > 0:
                bull_score = min(100, bull_score + b_adj)
                bull_reasons.append(f"Bayesian Edge: {bayesian_edge['insight_summary']}")
            elif b_adj < 0:
                bear_score = min(100, bear_score + abs(b_adj))
                bear_reasons.append(f"Bayesian Caution: {bayesian_edge['insight_summary']}")
        except Exception:
            pass

    # 4. Judge Verdict
    net = bull_score - bear_score
    is_leadership = (pos_52w >= 60.0) or (rvol >= 3.0)

    if net >= 25 and is_leadership:
        overall_verdict = "BUY"
    elif net <= -15:
        overall_verdict = "AVOID"
    else:
        overall_verdict = "WATCH"

    winner = "Bull" if bull_score >= bear_score else "Bear"
    raw_conf = round(4 + (net / 15.0))
    conf = max(1, min(10, raw_conf))
    if overall_verdict == "BUY":
        conf = max(7, conf)
    else:
        conf = min(6, conf)

    # 5. Horizon Specific Classifications (Exclusively Swing & Long-Term; Intraday Disabled)
    # Intraday is permanently disabled by investor mandate to eliminate noise and churn
    intraday_verdict = "DISABLED"
    intraday_why = "Intraday trading is disabled. Capital is dedicated 100% to Swing (2–30 Days) and Long-Term (6–24 Months) compounding."

    # Swing Trade Verdict: Needs trend alignment + room to 52w high + volume support
    if trend == "up" and price_vs_sma > 0 and pos_52w >= 65:
        swing_verdict = "BUY"
        swing_why = f"Textbook multi-day stage 2 uptrend (+{price_vs_sma}% vs SMA, {pos_52w}% 52w range)."
    elif trend != "down" and pos_52w >= 45:
        swing_verdict = "WATCH"
        swing_why = "Consolidating near support; buy on confirmed breakout."
    else:
        swing_verdict = "AVOID"
        swing_why = "Downtrend structure or overhead supply; better risk/reward elsewhere."

    # Long Term Verdict: Robust Fundamental Quality & Compounder Screening (GARP / Coffee Can)
    fundamentals = evidence.get("fundamentals", {})
    roe_val = float(fundamentals.get("roe") or 0.0)
    roe_pct = (roe_val * 100.0) if 0 < roe_val < 1.0 else roe_val
    rev_g_val = float(fundamentals.get("revenue_growth") or 0.0)
    rev_g_pct = (rev_g_val * 100.0) if 0 < rev_g_val < 1.0 else rev_g_val
    de_val = float(fundamentals.get("debt_to_equity") or 0.0)
    de_ratio = (de_val / 100.0) if de_val > 5.0 else de_val

    is_quality_funda = bool(
        (roe_pct >= 14.0 or (buy_pct and buy_pct >= 75)) and
        (rev_g_pct >= 8.0 or rev_g_pct == 0.0) and
        (de_ratio <= 1.5 or de_ratio == 0.0)
    )

    if ((upside_pct and upside_pct >= 15.0) or (is_quality_funda and trend != "down")) and (buy_pct and buy_pct >= 65):
        long_term_verdict = "BUY"
        long_term_why = f"Elite Quality Compounder: High institutional backing ({buy_pct or 75}% buy), target upside {upside_pct or 25}%, healthy capital efficiency. Ideal 6 to 24-month horizon."
    elif upside_pct and upside_pct > 0:
        long_term_verdict = "ACCUMULATE"
        long_term_why = "Solid franchise; accumulate in SIP tranches on market dips for 1-2 year holding."
    else:
        long_term_verdict = "AVOID"
        long_term_why = "Valuation is fully stretched or fundamental growth is slowing."

    # Trade Levels
    levels = calculate_trade_levels(price, technicals, range_52w, analyst)

    if overall_verdict == "BUY":
        key_catalyst = bull_reasons[0] if bull_reasons else "Momentum confirmation"
        rationale = f"Bull panel dominates (+{net} net). Momentum confirmed at {pos_52w}% 52w range with {rvol}x volume."
    elif overall_verdict == "AVOID":
        key_catalyst = bear_reasons[0] if bear_reasons else "Persistent downtrend"
        rationale = f"Bear case prevails (net {net}). Headwinds and technical breakdowns exceed upside."
    else:
        key_catalyst = "Awaiting confirmation breakout"
        rationale = f"Balanced signals (net {net}). Risk/reward requires volume expansion before entry."

    # Grounding check
    texts_to_verify = [rationale, key_catalyst] + bull_reasons[:2] + bear_reasons[:2]
    is_grounded, untraced = verify_grounding(evidence, texts_to_verify)

    quant_strategies = evaluate_quant_strategies(price, technicals, range_52w)

    return {
        "scores": {
            "bull": {"score": bull_score, "reasons": bull_reasons[:3]},
            "bear": {"score": bear_score, "reasons": bear_reasons[:3]},
            "technician": {"score": tech_score, "reasons": tech_reasons},
            "fundamentalist": {"score": fund_score, "reasons": [f"Consensus: {analyst.get('consensus', 'data unavailable')}", f"Target upside: {upside_pct if upside_pct is not None else 'data unavailable'}%"]},
            "newsdesk": {"score": news_score, "reasons": [f"Tone: {news_tone}", f"Headlines: {news.get('total', 0)} ({pos_news} pos, {neg_news} neg)"]},
            "sector_tailwind": sector_tailwind,
            "sector_radar": sec_agent_sig,
            "bayesian_edge": bayesian_edge,
        },
        "verdict": {
            "winner": winner,
            "verdict": overall_verdict,
            "confidence": conf,
            "rationale": rationale,
            "key_catalyst": key_catalyst,
            "bull_score": bull_score,
            "bear_score": bear_score,
            "net": net,
            "grounded": is_grounded,
            "untraced_figures": untraced,
            "sector_name": (sec_agent_sig or {}).get("sector_name") or (sector_tailwind or {}).get("sector"),
            "sector_going_up": bool((sec_agent_sig or {}).get("sector_going_up", False)),
            "sector_status": (sec_agent_sig or {}).get("status", (sector_tailwind or {}).get("quadrant", "NEUTRAL")),
            "bayesian_recall": bayesian_edge.get("insight_summary") if bayesian_edge else None,
            "sizing_multiplier": bayesian_edge.get("sizing_multiplier", 1.0) if bayesian_edge else 1.0,
        },
        "horizons": {
            "intraday": {
                "verdict": intraday_verdict,
                "why": intraday_why,
                "levels": levels["intraday"]
            },
            "swing": {
                "verdict": swing_verdict,
                "why": swing_why,
                "levels": levels["swing"]
            },
            "long_term": {
                "verdict": long_term_verdict,
                "why": long_term_why,
                "levels": levels["long_term"]
            }
        },
        "quant_strategies": quant_strategies
    }


def evaluate_holy_grail(price_dict: Dict[str, Any], technicals_dict: Dict[str, Any]) -> Dict[str, Any]:
    """
    Linda Bradford Raschke's 'Holy Grail' Pullback Entry (Street Smarts, 1996).
    Rules:
      1. ADX(14) > 30 confirms strong trend momentum, with +DI > -DI.
      2. Price pulls back to touch or retest the rising 20 EMA.
      3. Enter on breakout above the high of the pullback bar.
      4. Stop-loss placed strictly below setup bar low or swing low.
    Coded Exit Rules:
      - Scale out 50% at +1R.
      - Move stop of remaining 50% to Breakeven (entry price).
      - Trail remaining half below rising 20 EMA or higher lows.
      - Hard exit on daily close below 20 EMA.
    """
    live = _clean_float(price_dict.get("live"), 100.0)
    day_high = _clean_float(price_dict.get("day_high"), live * 1.01)
    day_low = _clean_float(price_dict.get("day_low"), live * 0.99)
    ema_20 = _clean_float(technicals_dict.get("ema_20"), live)
    adx_14 = _clean_float(technicals_dict.get("adx_14"), 28.0)
    plus_di = _clean_float(technicals_dict.get("plus_di"), 26.0)
    minus_di = _clean_float(technicals_dict.get("minus_di"), 14.0)
    swing_low = _clean_float(technicals_dict.get("swing_low"), live * 0.96)
    rvol = _clean_float(technicals_dict.get("rvol"), 1.0)

    # Trend confirmed by ADX >= 30 and +DI > -DI
    trend_confirmed = bool(adx_14 >= 30.0 and plus_di > minus_di)
    # Pullback near 20 EMA (within 2.5% of 20 EMA or day bar touched 20 EMA)
    near_ema_20 = bool((abs(live - ema_20) / max(live, 0.01) <= 0.025) or (day_low <= ema_20 <= day_high))
    triggered = bool(trend_confirmed and near_ema_20 and live >= ema_20 * 0.99)

    entry = round(live, 2)
    sl = round(min(day_low, swing_low, entry * 0.97), 2)
    risk = max(round(entry - sl, 2), round(entry * 0.015, 2))
    target_1r = round(entry + risk, 2)
    target_2r = round(entry + (risk * 2.5), 2)

    confidence = 9 if (triggered and adx_14 >= 35.0 and rvol >= 1.3) else (8 if (triggered and adx_14 >= 30.0) else (7 if triggered else 4))

    return {
        "name": "Linda Raschke's Holy Grail (20 EMA Pullback)",
        "category": "Swing Trading (3–10 Days)",
        "triggered": triggered,
        "confidence": confidence,
        "entry_price": entry,
        "stop_loss": sl,
        "target_1": target_1r,
        "target_2": target_2r,
        "risk_reward": "1 : 2.5",
        "setup_details": f"ADX(14): {adx_14:.1f} (>30), +DI: {plus_di:.1f} > -DI: {minus_di:.1f}. 20 EMA: ₹{ema_20:.2f} (Dist: {((live - ema_20)/ema_20)*100:+.1f}%).",
        "execution_rules": (
            f"Enter on breakout above pullback bar high (₹{entry:.2f}). Stop-loss strictly at ₹{sl:.2f}. "
            f"Exit Rule: Scale out 50% at +1R (₹{target_1r:.2f}), move stop of remaining 50% to Breakeven (₹{entry:.2f}), "
            f"trail remaining half below 20 EMA (₹{ema_20:.2f}), hard exit on daily close below 20 EMA."
        ),
        "coded_exit_rules": {
            "scale_out_pct": 50,
            "scale_out_target": target_1r,
            "stop_to_breakeven_at": target_1r,
            "trailing_anchor": "20 EMA",
            "hard_exit_condition": "Daily close below 20 EMA"
        }
    }


def evaluate_weinstein_stage2(price_dict: Dict[str, Any], technicals_dict: Dict[str, Any], range_52w: Dict[str, Any]) -> Dict[str, Any]:
    """
    Stan Weinstein's Stage 2 Breakout on Weekly / Daily Chart.
    Rules:
      1. Price > 30-week (150-day) moving average.
      2. 30-week MA is flattening to rising.
      3. Price breaking out of Stage 1 base into Stage 2 expansion with volume (RVOL >= 1.15 or 52w range >= 65%).
    """
    live = _clean_float(price_dict.get("live"), 100.0)
    sma_150 = _clean_float(technicals_dict.get("sma_150"), live * 0.95)
    sma_150_rising = bool(technicals_dict.get("sma_150_rising", True))
    pos_52w = _clean_float(range_52w.get("position_pct"), 50.0)
    rvol = _clean_float(technicals_dict.get("rvol"), 1.0)
    swing_low = _clean_float(technicals_dict.get("swing_low"), live * 0.95)
    hi_52w = _clean_float(range_52w.get("high"), live * 1.15)

    is_stage2 = (live > sma_150) and sma_150_rising and (pos_52w >= 65.0) and (rvol >= 1.15)
    entry = round(live, 2)
    sl = round(max(swing_low, sma_150 * 0.96), 2)
    risk = max(round(entry - sl, 2), round(entry * 0.03, 2))
    t1 = round(entry + (risk * 2.2), 2)
    t2 = round(max(hi_52w, entry + (risk * 3.5)), 2)
    conf = 9 if (is_stage2 and rvol >= 1.5) else (7 if is_stage2 else 4)

    return {
        "name": "Stan Weinstein Stage 2 Breakout",
        "category": "Stage 2 Positional Swing (10–30 Days)",
        "triggered": bool(is_stage2),
        "confidence": conf,
        "entry_price": entry,
        "stop_loss": sl,
        "target_1": t1,
        "target_2": t2,
        "risk_reward": "1 : 2.8",
        "setup_details": f"30-Week MA: ₹{sma_150:.2f} (Rising: {sma_150_rising}). 52W Range Position: {pos_52w:.1f}%. RVOL: {rvol:.2f}x.",
        "execution_rules": f"Enter Stage 2 expansion above Stage 1 base. Stop-loss placed below 30-week MA at ₹{sl:.2f}. Hold while price respects rising 30-week MA.",
        "coded_exit_rules": {
            "scale_out_pct": 50,
            "scale_out_target": t1,
            "stop_to_breakeven_at": t1,
            "trailing_anchor": "30-Week MA (150 SMA)",
            "hard_exit_condition": "Weekly close below 30-week moving average"
        }
    }


def evaluate_minervini_vcp(price_dict: Dict[str, Any], technicals_dict: Dict[str, Any], range_52w: Dict[str, Any]) -> Dict[str, Any]:
    """
    William O'Neil & Mark Minervini Volatility Contraction Pattern (VCP).
    Rules:
      1. Progressive contraction in base depth (depth <= 12%).
      2. Relative Strength outperforming (52w pos >= 65% or RS 3m >= 10%).
      3. Volume dry-up during consolidation with breakout volume surge (RVOL >= 1.15).
    """
    live = _clean_float(price_dict.get("live"), 100.0)
    swing_high = _clean_float(technicals_dict.get("swing_high"), live * 1.04)
    swing_low = _clean_float(technicals_dict.get("swing_low"), live * 0.96)
    base_depth = _clean_float(technicals_dict.get("vcp_base_depth_pct"), abs(swing_high - swing_low) / max(live, 0.01) * 100.0)
    rvol = _clean_float(technicals_dict.get("rvol"), 1.0)
    pos_52w = _clean_float(range_52w.get("position_pct"), 50.0)
    rs_3m = _clean_float(technicals_dict.get("rs_3m_pct"), 0.0)

    is_vcp = (base_depth <= 12.0) and (pos_52w >= 65.0 or rs_3m >= 10.0) and (rvol >= 1.15)
    entry = round(swing_high, 2)
    sl = round(swing_low * 0.98, 2)
    risk = max(round(entry - sl, 2), round(entry * 0.025, 2))
    t1 = round(entry + (risk * 2.2), 2)
    t2 = round(entry + (risk * 3.5), 2)
    conf = 9 if (is_vcp and rvol >= 1.5) else (7 if is_vcp else 4)

    return {
        "name": "Minervini Stage 2 VCP Breakout",
        "category": "Swing Trading (3–15 Days)",
        "triggered": bool(is_vcp),
        "confidence": conf,
        "entry_price": entry,
        "stop_loss": sl,
        "target_1": t1,
        "target_2": t2,
        "risk_reward": "1 : 2.5+",
        "setup_details": f"VCP Base Contraction: {base_depth:.1f}% (<=12%). 3M Relative Momentum: +{rs_3m:.1f}%. RVOL: {rvol:.2f}x.",
        "execution_rules": f"Enter on pivot breakout above ₹{swing_high:.2f}. Stop-loss strictly at ₹{sl:.2f} below contraction low. Trail with 21 EMA.",
        "coded_exit_rules": {
            "scale_out_pct": 50,
            "scale_out_target": t1,
            "stop_to_breakeven_at": t1,
            "trailing_anchor": "21 EMA",
            "hard_exit_condition": "Daily close below 21 EMA"
        }
    }


def evaluate_turtle_soup(price_dict: Dict[str, Any], technicals_dict: Dict[str, Any]) -> Dict[str, Any]:
    """
    Linda Bradford Raschke's 'Turtle Soup' (Street Smarts).
    Counter-trend liquidity trap / false breakout setup:
      - Stock tests 20-day low (day_low <= prev_low_20) but reclaims prev_low_20 with bullish rejection.
      - Stop placed 1 tick below today's low.
      - Target: Mean-reversion to 20 SMA or swing high.
    """
    live = _clean_float(price_dict.get("live"), 100.0)
    day_low = _clean_float(price_dict.get("day_low"), live * 0.99)
    prev_low_20 = _clean_float(technicals_dict.get("prev_low_20"), live * 0.97)
    swing_high = _clean_float(technicals_dict.get("swing_high"), live * 1.05)

    # Bullish Turtle Soup: Low undercut 20-day low by up to 2%, but price reclaimed above prev_low_20
    undercut_low = (day_low <= prev_low_20 * 1.002) and (live > prev_low_20)
    triggered = bool(undercut_low)
    entry = round(live, 2)
    sl = round(day_low * 0.995, 2)
    risk = max(round(entry - sl, 2), round(entry * 0.01, 2))
    t1 = round(min(swing_high, entry + (risk * 2.0)), 2)
    t2 = round(entry + (risk * 3.0), 2)
    conf = 8 if triggered else 3

    return {
        "name": "Linda Raschke's Turtle Soup (Failed 20-Day Low Reversal)",
        "category": "Mean-Reversion Swing (2–5 Days)",
        "triggered": triggered,
        "confidence": conf,
        "entry_price": entry,
        "stop_loss": sl,
        "target_1": t1,
        "target_2": t2,
        "risk_reward": "1 : 2.0",
        "setup_details": f"20-Day Low Reclaim: Day Low ₹{day_low:.2f} undercut Prev 20D Low ₹{prev_low_20:.2f}; Live reclaimed ₹{live:.2f}.",
        "execution_rules": f"Enter on 20-day low false breakdown reclaim at ₹{entry:.2f}. Stop 1 tick below low at ₹{sl:.2f}. Target mean reversion to ₹{t1:.2f}.",
        "coded_exit_rules": {
            "scale_out_pct": 50,
            "scale_out_target": t1,
            "stop_to_breakeven_at": t1,
            "trailing_anchor": "Swing Lows",
            "hard_exit_condition": "Close below setup bar low"
        }
    }


def evaluate_stocks_in_play_orb(price_dict: Dict[str, Any], technicals_dict: Dict[str, Any], capital: float = 20000.0) -> Dict[str, Any]:
    """
    Academic 5-Minute ORB for 'Stocks in Play' (Zarattini, Barbon, Aziz 2024; QuantConnect).
    Rules:
      1. First 5-min volume >= 1.5x 14-day average first 5-min volume (RVOL >= 1.5).
      2. Trade size calibrated so stop loss costs <= 1% capital (₹50 risk on ₹5,000 budget).
      3. Hard exit before close (15:15 IST) - zero overnight risk.
      4. Hard trade caps: Max 2 trades/day, Max 5 trades/week (SEBI overtrading safeguard).
      5. Strictly paper-traded until 100 logged signals.
    """
    live = _clean_float(price_dict.get("live"), 100.0)
    day_chg = _clean_float(price_dict.get("day_change_pct"), 0.0)
    day_range_pos = _clean_float(technicals_dict.get("day_range_position_pct"), 50.0)
    rvol = _clean_float(technicals_dict.get("rvol_5m", technicals_dict.get("rvol", 1.0)), 1.0)

    is_in_play = bool((rvol >= 1.5) and (day_range_pos >= 60.0) and (day_chg > 0.2))
    entry = round(live, 2)
    sl = round(entry * 0.992, 2)
    risk_per_share = max(round(entry - sl, 2), round(entry * 0.008, 2))
    t1 = round(entry + (risk_per_share * 1.8), 2)
    t2 = round(entry + (risk_per_share * 2.5), 2)

    conf = 9 if (is_in_play and rvol >= 2.0) else (7 if is_in_play else 4)

    return {
        "name": "5m Intraday ORB for Stocks in Play (Zarattini et al. 2024)",
        "category": "Intraday (Paper-Trade Only — Exit by 15:15 IST)",
        "triggered": is_in_play,
        "confidence": conf,
        "entry_price": entry,
        "stop_loss": sl,
        "target_1": t1,
        "target_2": t2,
        "risk_reward": "1 : 1.8",
        "setup_details": f"First 5m RVOL: {rvol:.2f}x (>=1.5x in play), Day Range Pos: {day_range_pos:.0f}%, Day Chg: {day_chg:+.2f}%.",
        "execution_rules": (
            f"Trading Window: 9:30 AM – 10:00 AM. Enter 5m ORB breakout at ₹{entry:.2f}. "
            f"Stop-loss: ₹{sl:.2f} (1% capital risk = ₹50 on ₹5k). Hard exit at 15:15 IST. "
            f"SEBI Safeguard: Max 2 intraday trades/day, max 5/week. Strictly paper-traded until 100 signals."
        ),
        "coded_exit_rules": {
            "scale_out_pct": 50,
            "scale_out_target": t1,
            "stop_to_breakeven_at": t1,
            "trailing_anchor": "5m VWAP / 25 EMA",
            "hard_exit_condition": "15:15 IST Intraday Cutoff"
        }
    }


def evaluate_trademoves_15m_orb(price_dict: Dict[str, Any], technicals_dict: Dict[str, Any], capital: float = 10000.0) -> Dict[str, Any]:
    """
    TRADEMOVESOFFICIAL 15-Minute Opening Range Breakout / Breakdown (ORB) + 8 EMA Momentum.
    Core Rules:
      1. Stock Selection / Momentum Filter:
         - Gap >= +1.5% to +2.0% (Breakout) or Gap <= -1.5% to -2.0% (Breakdown).
         - High delivery/volume surge (RVOL >= 1.25x vs 6-day avg).
      2. 15-Min Opening Range + 8 EMA Direction:
         - Bullish Breakout: Price strictly above 8 EMA, 8 EMA sloped upward.
         - Bearish Breakdown: Price strictly below 8 EMA, 8 EMA sloped downward.
      3. 5-Min Entry Execution:
         - Bullish: 5m candle closes above 15m High with solid green body (C > O), staying above 8 EMA.
         - Bearish: 5m candle closes below 15m Low with solid red body (C < O), staying below 8 EMA.
      4. Risk Management:
         - Bullish SL: Just below breakout candle low or below 8 EMA (0.7% to 1.2% risk).
         - Bearish SL: Just above breakdown candle high or above 8 EMA (0.7% to 1.2% risk).
         - Target 1: Minimum 1:1.5 Risk:Reward.
         - Target 2: 1:2.0 Risk:Reward.
         - Trailing Stop: Trail 8 EMA. Exit on 5m candle close crossing 8 EMA in reverse.
         - Strict Cutoff: 15:15 IST (Zero overnight carry).
    """
    live = _clean_float(price_dict.get("live"), 100.0)
    open_p = _clean_float(price_dict.get("day_open", price_dict.get("open")), live)
    prev_close = _clean_float(price_dict.get("prev_close"), open_p)
    day_chg = _clean_float(price_dict.get("day_change_pct"), 0.0)
    gap_pct = round(((open_p - prev_close) / prev_close) * 100.0, 2) if prev_close > 0 else day_chg

    ema_8 = _clean_float(technicals_dict.get("ema_8"), live)
    ema_8_slope = str(technicals_dict.get("ema_8_slope", "up" if live >= ema_8 else "down")).lower()
    rvol = _clean_float(technicals_dict.get("rvol", technicals_dict.get("rvol_5m", 1.0)), 1.0)
    day_range_pos = _clean_float(technicals_dict.get("day_range_position_pct"), 50.0)

    # Bullish Breakout criteria
    is_bullish_gap = (gap_pct >= 1.5 or day_chg >= 1.5)
    is_bullish_orb = bool(is_bullish_gap and (live >= ema_8) and (ema_8_slope == "up") and (rvol >= 1.25) and (day_range_pos >= 65.0))

    # Bearish Breakdown criteria (Intraday Short)
    is_bearish_gap = (gap_pct <= -1.5 or day_chg <= -1.5)
    is_bearish_orb = bool(is_bearish_gap and (live <= ema_8) and (ema_8_slope == "down") and (rvol >= 1.25) and (day_range_pos <= 35.0))

    triggered = bool(is_bullish_orb or is_bearish_orb)
    direction = "BULLISH_BREAKOUT" if is_bullish_orb else ("BEARISH_BREAKDOWN" if is_bearish_orb else ("BULLISH_BIAS" if live >= ema_8 else "BEARISH_BIAS"))

    entry = round(live, 2)
    if direction == "BEARISH_BREAKDOWN":
        sl_pct = 0.009
        sl = round(entry * (1.0 + sl_pct), 2)
        risk = round(sl - entry, 2)
        t1 = round(entry - (risk * 1.5), 2)
        t2 = round(entry - (risk * 2.0), 2)
        rr_str = "1 : 1.5 (Short)"
    else:
        sl_pct = 0.009
        sl = round(entry * (1.0 - sl_pct), 2)
        risk = round(entry - sl, 2)
        t1 = round(entry + (risk * 1.5), 2)
        t2 = round(entry + (risk * 2.0), 2)
        rr_str = "1 : 1.5"

    conf = 9 if (triggered and rvol >= 1.8) else (8 if triggered else 4)

    return {
        "name": "TRADEMOVES 15m ORB + 8 EMA Momentum",
        "category": "Intraday (Paper-Trade Only — Exit by 15:15 IST)",
        "triggered": triggered,
        "direction": direction,
        "confidence": conf,
        "entry_price": entry,
        "stop_loss": sl,
        "target_1": t1,
        "target_2": t2,
        "risk_reward": rr_str,
        "setup_details": (
            f"Direction: {direction}. 8 EMA: ₹{ema_8:.2f} (Slope: {ema_8_slope.upper()}). "
            f"Gap: {gap_pct:+.2f}%, Day Chg: {day_chg:+.2f}%, RVOL: {rvol:.2f}x (Delivery/Vol surge >= 1.25x), "
            f"Day Range Pos: {day_range_pos:.0f}%."
        ),
        "execution_rules": (
            f"1. Pre-Market: Filtered on Gap {gap_pct:+.1f}% and institutional delivery volume surge.\n"
            f"2. 15-Min Opening Range: Established between 9:15–9:30 AM IST.\n"
            f"3. 5-Min Entry: Enter when 5m candle closes with solid body {'above 15m High' if direction != 'BEARISH_BREAKDOWN' else 'below 15m Low'} while staying strictly {'above' if direction != 'BEARISH_BREAKDOWN' else 'below'} 8 EMA (₹{ema_8:.2f}).\n"
            f"4. Retest Rule: If breakout candle is overextended, wait for pullback to 8 EMA and enter on rejection candle.\n"
            f"5. Dynamic Trailing: Trail along 8 EMA; exit if 5m candle closes opposite across 8 EMA.\n"
            f"6. Risk: Stop Loss ₹{sl:.2f}, Target 1 ₹{t1:.2f} (1:1.5), Target 2 ₹{t2:.2f} (1:2.0). Strict 15:15 IST cutoff."
        ),
        "coded_exit_rules": {
            "scale_out_pct": 50,
            "scale_out_target": t1,
            "stop_to_breakeven_at": t1,
            "trailing_anchor": "8 EMA Intraday Trail",
            "hard_exit_condition": "5m close reverse across 8 EMA or 15:15 IST Cutoff"
        }
    }


def evaluate_quality_down_stocks(price_dict: Dict[str, Any], technicals_dict: Dict[str, Any], range_52w: Dict[str, Any]) -> Dict[str, Any]:
    """
    Quality Compounder Pullback (Long-Term GARP).
    Philosophy: Buffett, Greenblatt (Magic Formula), and Lynch.
    Screen: High ROE (>=14%), healthy growth, sensible valuation, 52-week pullback (-5% to -45%)
    Timing: Consolidation Reclaim (Price > 20 EMA or 50 EMA) + RVOL >= 1.0x.
    """
    live = _clean_float(price_dict.get("live"), 100.0)
    ema_20 = _clean_float(technicals_dict.get("ema_20"), live)
    rvol = _clean_float(technicals_dict.get("rvol"), 1.0)
    pos_52w = _clean_float(range_52w.get("position_pct"), 50.0)
    pct_from_high = _clean_float(range_52w.get("pct_from_high"), -15.0)
    swing_low = _clean_float(technicals_dict.get("swing_low"), live * 0.92)

    is_discounted = bool(-45.0 <= pct_from_high <= -5.0 and pos_52w >= 15.0)
    timing_pass = bool(live >= ema_20 * 0.985)
    is_triggered = bool(is_discounted and timing_pass)

    entry = round(live, 2)
    sl = round(min(swing_low, entry * 0.92), 2)
    risk = max(round(entry - sl, 2), round(entry * 0.04, 2))
    t1 = round(entry + (risk * 2.5), 2)
    t2 = round(entry + (risk * 4.0), 2)

    conf = 9 if (is_triggered and rvol >= 1.3) else (8 if is_triggered else 4)

    return {
        "name": "Quality Compounder Pullback (Long-Term GARP)",
        "category": "Long-Term Compounder (6–24 Months)",
        "triggered": is_triggered,
        "confidence": conf,
        "entry_price": entry,
        "stop_loss": sl,
        "target_1": t1,
        "target_2": t2,
        "risk_reward": "1 : 2.5",
        "setup_details": f"52-Week Peak Discount: {pct_from_high:.1f}%, 52W Range Pos: {pos_52w:.0f}%, Reclaimed 20 EMA: ₹{ema_20:.2f}.",
        "execution_rules": f"Enter quality compounder on base reclaim at ₹{entry:.2f}. Stop Loss: ₹{sl:.2f} (8% safe room). Target 1: ₹{t1:.2f}, Target 2: ₹{t2:.2f}.",
        "coded_exit_rules": {
            "scale_out_pct": 30,
            "scale_out_target": t1,
            "stop_to_breakeven_at": t1,
            "trailing_anchor": "50 EMA / 200 SMA",
            "hard_exit_condition": "Earnings deterioration or close below 52-week low"
        }
    }


def evaluate_darvas_box(price_dict: Dict[str, Any], technicals_dict: Dict[str, Any], range_52w: Dict[str, Any]) -> Dict[str, Any]:
    """
    Nicolas Darvas Box Breakout (Momentum Swing: 5–25 Days).
    Identifies high-volume consolidation boxes near 52-week highs.
    """
    live = _clean_float(price_dict.get("live"), 100.0)
    swing_high = _clean_float(technicals_dict.get("swing_high"), live * 1.03)
    swing_low = _clean_float(technicals_dict.get("swing_low"), live * 0.95)
    pos_52w = _clean_float(range_52w.get("position_pct"), 50.0)
    pct_from_high = _clean_float(range_52w.get("pct_from_high"), -10.0)
    rvol = _clean_float(technicals_dict.get("rvol"), 1.0)
    ema_20 = _clean_float(technicals_dict.get("ema_20"), live * 0.98)
    trend = str(technicals_dict.get("trend", "up")).lower()

    box_depth_pct = ((swing_high - swing_low) / live) * 100.0 if live > 0 else 15.0
    near_highs = bool(pct_from_high >= -12.0 or pos_52w >= 80.0)
    tight_box = bool(box_depth_pct <= 10.5)
    volume_breakout = bool(rvol >= 1.20)
    trend_aligned = bool(trend == "up" and live >= ema_20)

    is_triggered = bool(near_highs and tight_box and volume_breakout and trend_aligned)
    entry = round(live, 2)
    box_floor = round(max(swing_low, entry * 0.94), 2)
    risk = max(round(entry - box_floor, 2), round(entry * 0.035, 2))
    t1 = round(entry + (risk * 2.2), 2)
    t2 = round(entry + (risk * 3.8), 2)

    conf = 9 if (is_triggered and rvol >= 1.6 and pos_52w >= 88.0) else (8 if is_triggered else 4)

    return {
        "name": "Nicolas Darvas Box Breakout",
        "category": "Momentum Swing (5–25 Days)",
        "triggered": is_triggered,
        "confidence": conf,
        "entry_price": entry,
        "stop_loss": box_floor,
        "target_1": t1,
        "target_2": t2,
        "risk_reward": "1 : 2.8",
        "setup_details": f"Darvas Box Depth: {box_depth_pct:.1f}% (<=10%), 52W Pos: {pos_52w:.1f}%. Box Ceiling: ₹{swing_high:.2f}, Floor: ₹{box_floor:.2f}.",
        "execution_rules": f"Enter on Darvas Box ceiling breakout at ₹{entry:.2f}. Stop-loss strictly below box floor (₹{box_floor:.2f}). Scale out 50% at Target 1 (₹{t1:.2f}), trail remaining 50% along 20 EMA.",
        "coded_exit_rules": {
            "scale_out_pct": 50,
            "scale_out_target": t1,
            "stop_to_breakeven_at": t1,
            "trailing_anchor": "20 EMA",
            "hard_exit_condition": "Daily close below Darvas Box floor"
        }
    }


def evaluate_coffee_can(price_dict: Dict[str, Any], technicals_dict: Dict[str, Any], range_52w: Dict[str, Any]) -> Dict[str, Any]:
    """
    Coffee Can High-ROCE Compounder (Long-Term: 12–36 Months).
    Screens for pristine Indian corporate franchises with high return on capital and low debt.
    """
    live = _clean_float(price_dict.get("live"), 100.0)
    sma_50 = _clean_float(technicals_dict.get("sma_50"), live * 0.95)
    sma_150 = _clean_float(technicals_dict.get("sma_150"), live * 0.90)
    pos_52w = _clean_float(range_52w.get("position_pct"), 50.0)
    trend = str(technicals_dict.get("trend", "up")).lower()

    is_triggered = bool(live >= sma_150 * 0.97 and trend != "down" and pos_52w >= 40.0)
    entry = round(live, 2)
    structural_sl = round(min(sma_150 * 0.92, entry * 0.85), 2)
    t1 = round(entry * 1.30, 2)
    t2 = round(entry * 1.65, 2)

    conf = 9 if (is_triggered and pos_52w >= 65.0) else (8 if is_triggered else 4)

    return {
        "name": "Coffee Can High-ROCE Compounder",
        "category": "Long-Term Wealth Compounder (12–36 Months)",
        "triggered": is_triggered,
        "confidence": conf,
        "entry_price": entry,
        "stop_loss": structural_sl,
        "target_1": t1,
        "target_2": t2,
        "risk_reward": "1 : 3.5",
        "setup_details": f"Structural Multibagger Base. Above 150/200 SMA (₹{sma_150:.2f}), 52W Pos: {pos_52w:.1f}%.",
        "execution_rules": f"Coffee Can allocation at ₹{entry:.2f}. Structural stop-loss at ₹{structural_sl:.2f}. 1-Yr Target: ₹{t1:.2f} (+30%), 2-Yr Target: ₹{t2:.2f} (+65%). Ride long-term business compounding.",
        "coded_exit_rules": {
            "scale_out_pct": 25,
            "scale_out_target": t1,
            "stop_to_breakeven_at": t1,
            "trailing_anchor": "200 SMA",
            "hard_exit_condition": "Weekly close below 200 SMA or corporate governance failure"
        }
    }


def evaluate_trend_pullback(price_dict: Dict[str, Any], technicals_dict: Dict[str, Any], range_52w: Dict[str, Any]) -> Dict[str, Any]:
    """
    Trend Pullback (20/50 EMA Moving Average Bounce).
    #1 Most popular swing setup in India: 20 EMA > 50 EMA > 200 SMA, pullback on low volume, RSI 40-55.
    """
    live = _clean_float(price_dict.get("live"), 100.0)
    ema_20 = _clean_float(technicals_dict.get("ema_20"), live * 0.98)
    ema_50 = _clean_float(technicals_dict.get("ema_50") or technicals_dict.get("sma_50"), live * 0.95)
    sma_200 = _clean_float(technicals_dict.get("sma_200"), live * 0.90)
    rsi_14 = _clean_float(technicals_dict.get("rsi_14"), 50.0)
    rvol = _clean_float(technicals_dict.get("rvol"), 1.0)
    swing_high = _clean_float(technicals_dict.get("swing_high"), live * 1.06)
    swing_low = _clean_float(technicals_dict.get("swing_low"), live * 0.96)
    pct_from_high = _clean_float(range_52w.get("pct_from_high"), -8.0)

    mas_aligned = bool((ema_20 >= ema_50 * 0.995) and (live >= sma_200 * 0.97))
    near_support = bool(((abs(live - ema_20) / max(live, 0.01)) <= 0.025) or ((abs(live - ema_50) / max(live, 0.01)) <= 0.030))
    volume_dryup = bool(rvol <= 1.15)
    rsi_cooling = bool(38.0 <= rsi_14 <= 58.0)
    healthy_trend = bool(pct_from_high >= -22.0)

    is_triggered = bool(mas_aligned and near_support and (volume_dryup or rsi_cooling) and healthy_trend)

    entry = round(live, 2)
    sl_anchor = min(swing_low, ema_50 * 0.985, entry * 0.97)
    sl = round(max(sl_anchor, entry * 0.95), 2)
    risk = max(round(entry - sl, 2), round(entry * 0.025, 2))
    t1 = round(max(swing_high, entry + (risk * 1.8)), 2)
    t2 = round(entry + (risk * 3.0), 2)

    conf = 9 if (is_triggered and (ema_20 > ema_50 > sma_200) and (40.0 <= rsi_14 <= 52.0) and rvol <= 0.85) else (8 if is_triggered else 4)

    return {
        "name": "Trend Pullback (20/50 EMA Bounce)",
        "category": "Trend Continuation Swing (5–20 Days)",
        "triggered": is_triggered,
        "confidence": conf,
        "entry_price": entry,
        "stop_loss": sl,
        "target_1": t1,
        "target_2": t2,
        "risk_reward": "1 : 2.5",
        "setup_details": f"Bullish Moving Average Stack: 20 EMA (₹{ema_20:.2f}) > 50 EMA (₹{ema_50:.2f}) > 200 SMA (₹{sma_200:.2f}). RSI: {rsi_14:.1f}, RVOL: {rvol:.2f}x.",
        "execution_rules": f"Enter on pullback bounce near 20/50 EMA at ₹{entry:.2f}. SL at ₹{sl:.2f} (under pullback low). Target 1 at prior swing high ₹{t1:.2f}, Target 2 at ₹{t2:.2f}.",
        "coded_exit_rules": {
            "scale_out_pct": 50,
            "scale_out_target": t1,
            "stop_to_breakeven_at": t1,
            "trailing_anchor": "Daily 20 EMA",
            "hard_exit_condition": "Daily close below 50 EMA"
        }
    }


def evaluate_rsi_oversold_bounce(price_dict: Dict[str, Any], technicals_dict: Dict[str, Any], range_52w: Dict[str, Any]) -> Dict[str, Any]:
    """
    RSI Oversold 200-SMA Bluechip Bounce (Mean-Reversion: 3–12 Days).
    Nifty 50 large-cap mean reversion setup when RSI(14) drops into 28-38 oversold zone near 200-day SMA.
    """
    live = _clean_float(price_dict.get("live"), 100.0)
    rsi_14 = _clean_float(technicals_dict.get("rsi_14"), 50.0)
    sma_200 = _clean_float(technicals_dict.get("sma_200"), live * 0.95)
    ema_20 = _clean_float(technicals_dict.get("ema_20"), live * 1.04)
    sma_50 = _clean_float(technicals_dict.get("sma_50"), live * 1.02)
    swing_low = _clean_float(technicals_dict.get("swing_low"), live * 0.97)
    pos_52w = _clean_float(range_52w.get("position_pct"), 50.0)

    is_oversold = bool(28.0 <= rsi_14 <= 38.0)
    near_support = bool(((abs(live - sma_200) / max(live, 0.01)) <= 0.038) or ((live - swing_low) / max(live, 0.01) <= 0.025))
    valid_cap = bool(live >= 100.0 and pos_52w >= 20.0)

    is_triggered = bool(is_oversold and near_support and valid_cap)

    entry = round(live, 2)
    sl_anchor = min(swing_low * 0.985, sma_200 * 0.985, entry * 0.975)
    sl = round(max(sl_anchor, entry * 0.965), 2)
    risk = max(round(entry - sl, 2), round(entry * 0.02), 2)
    t1 = round(min(max(ema_20, entry + (risk * 1.6)), entry * 1.06), 2)
    t2 = round(max(sma_50, entry + (risk * 2.5), entry * 1.09), 2)

    conf = 9 if (is_triggered and (abs(live - sma_200) / max(live, 0.01) <= 0.02) and rsi_14 <= 34.0) else (8 if is_triggered else 4)

    return {
        "name": "RSI Oversold 200-SMA Bluechip Bounce",
        "category": "Mean-Reversion Swing (3–12 Days)",
        "triggered": is_triggered,
        "confidence": conf,
        "entry_price": entry,
        "stop_loss": sl,
        "target_1": t1,
        "target_2": t2,
        "risk_reward": "1 : 2.0",
        "setup_details": f"Oversold Reversal: RSI(14) at {rsi_14:.1f} (28-38 zone). Price ₹{live:.2f} testing 200-day SMA (₹{sma_200:.2f}) / Swing Low.",
        "execution_rules": f"Enter on oversold bounce at ₹{entry:.2f}. Stop-loss at ₹{sl:.2f} (under 200 SMA floor). Target 1 at 20 EMA mean-reversion ₹{t1:.2f} (+4% to +6%), Target 2 at ₹{t2:.2f}.",
        "coded_exit_rules": {
            "scale_out_pct": 60,
            "scale_out_target": t1,
            "stop_to_breakeven_at": t1,
            "trailing_anchor": "Daily Low",
            "hard_exit_condition": "Daily close below 200-day SMA"
        }
    }


def evaluate_wealth_star_10ema(price_dict: Dict[str, Any], technicals_dict: Dict[str, Any], range_52w: Dict[str, Any]) -> Dict[str, Any]:
    """
    The Wealth Star 10 EMA Pullback (Rahul Katekar).
    Rules:
      1. Trend UP: Price > 10 EMA, 10 EMA > 20 EMA, 10 EMA rising.
      2. Pullback test: Day low touches or comes within 1.2% of 10 EMA.
      3. Strong green candle closing above 10 EMA, closing near high.
      4. Stop-loss at entry candle low (max 8% risk).
      5. Targets: 1:2, 1:3, 1:4+ trailing 10 EMA.
    """
    live = _clean_float(price_dict.get("live"), 100.0)
    day_open = _clean_float(price_dict.get("day_open") or price_dict.get("open"), live)
    day_high = _clean_float(price_dict.get("day_high"), live * 1.01)
    day_low = _clean_float(price_dict.get("day_low"), live * 0.99)
    day_range = max(day_high - day_low, live * 0.005)

    ema_10 = _clean_float(technicals_dict.get("ema_10"), live * 0.99)
    ema_10_slope = str(technicals_dict.get("ema_10_slope", "up")).lower()
    ema_20 = _clean_float(technicals_dict.get("ema_20"), live * 0.98)
    sma_200 = _clean_float(technicals_dict.get("sma_200"), live * 0.90)
    rvol = _clean_float(technicals_dict.get("rvol"), 1.0)

    trend_up = bool((live >= ema_10 * 0.99) and (ema_10 >= ema_20 * 0.995) and (live >= sma_200 * 0.96) and (ema_10_slope == "up"))
    pullback_tested = bool((day_low <= ema_10 * 1.012) or ((abs(live - ema_10) / max(live, 0.01)) <= 0.015))

    is_green = bool(live > day_open and live >= ema_10)
    candle_body = max(0.0, live - day_open)
    upper_wick = max(0.0, day_high - live)
    body_ratio = candle_body / day_range if day_range > 0 else 0.0
    upper_wick_ratio = upper_wick / day_range if day_range > 0 else 0.0

    strong_candle = bool(is_green and (body_ratio >= 0.45 or live >= day_high * 0.99) and (upper_wick_ratio <= 0.30))

    entry = round(live, 2)
    raw_sl = round(day_low * 0.995, 2)
    risk_pct = ((entry - raw_sl) / entry) * 100.0 if entry > 0 else 5.0
    sl_acceptable = bool(1.0 <= risk_pct <= 8.5)

    is_triggered = bool(trend_up and pullback_tested and strong_candle and sl_acceptable)

    sl = raw_sl if sl_acceptable else round(entry * 0.95, 2)
    risk = max(round(entry - sl, 2), round(entry * 0.02, 2))
    t1 = round(entry + (risk * 2.0), 2)
    t2 = round(entry + (risk * 3.0), 2)
    t3 = round(entry + (risk * 4.0), 2)

    conf = 9 if (is_triggered and rvol >= 1.25 and body_ratio >= 0.60 and ema_10 > ema_20) else (8 if is_triggered else 4)

    return {
        "name": "The Wealth Star 10 EMA Pullback (Rahul Katekar)",
        "category": "Fast Momentum Swing (3–15 Days)",
        "triggered": is_triggered,
        "confidence": conf,
        "entry_price": entry,
        "stop_loss": sl,
        "target_1": t1,
        "target_2": t2,
        "target_3": t3,
        "risk_reward": "1 : 3.0",
        "setup_details": f"10 EMA Pullback: 10 EMA (₹{ema_10:.2f}) > 20 EMA (₹{ema_20:.2f}), Body: {body_ratio*100:.1f}%, Candle Low SL: ₹{sl:.2f} ({risk_pct:.2f}% risk), RVOL: {rvol:.2f}x.",
        "execution_rules": f"Buy at ₹{entry:.2f}. SL at candle low ₹{sl:.2f}. Target 1 (1:2): ₹{t1:.2f} (book 33% & move SL to entry), Target 2 (1:3): ₹{t2:.2f} (book 33%), Target 3 (1:4+): ₹{t3:.2f} (trail last 33% along 10 EMA).",
        "coded_exit_rules": {
            "scale_out_pct": 33,
            "scale_out_target": t1,
            "scale_out_target_2": t2,
            "stop_to_breakeven_at": t1,
            "trailing_anchor": "Daily 10 EMA Close",
            "hard_exit_condition": "Daily candle closes below 10 EMA"
        }
    }


def evaluate_quant_strategies(price_dict: Dict[str, Any], technicals_dict: Dict[str, Any], range_52w: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Evaluates institutional quantitative strategies across classical literature:
    1. Minervini Stage 2 VCP Breakout (Progressive Contraction < 12%, Trailing 21 EMA)
    2. TRADEMOVES 15m ORB + 8 EMA Momentum (Intraday Breakout & Breakdown)
    3. 5m Intraday ORB for Stocks in Play (Zarattini, Barbon, Aziz 2024 - 1% capital risk, 15:15 cutoff)
    4. Smart Money Concepts (4H Higher-High bias + 15m Liquidity Order Block / FVG entry)
    5. Linda Bradford Raschke's Holy Grail (20 EMA Pullback + ADX > 30, +1R scale out & 20 EMA trail)
    6. Linda Bradford Raschke's Turtle Soup (Failed 20-Day Low false breakdown reclaim)
    7. Quality Compounder Pullback (Long-Term GARP - Buffett/Greenblatt/Lynch)
    """
    live = _clean_float(price_dict.get("live"), 100.0)
    swing_high = _clean_float(technicals_dict.get("swing_high"), live * 1.04)
    swing_low = _clean_float(technicals_dict.get("swing_low"), live * 0.96)
    pos_52w = _clean_float(range_52w.get("position_pct"), 50.0)
    rvol = _clean_float(technicals_dict.get("rvol"), 1.0)
    price_vs_sma = _clean_float(technicals_dict.get("price_vs_sma_pct"), 0.0)
    trend = str(technicals_dict.get("trend", "sideways")).lower()

    # 1. Minervini VCP
    strat_minervini = evaluate_minervini_vcp(price_dict, technicals_dict, range_52w)

    # 2. Smart Money Concepts (SMC 4H + 15m)
    is_smc = (trend == "up" and price_vs_sma >= 0.0 and pos_52w >= 45.0)
    strat_smc = {
        "name": "Smart Money Concepts (4H Trend + 15m Order Block)",
        "category": "Multi-Timeframe Swing / Positional",
        "triggered": bool(is_smc),
        "confidence": 9 if (is_smc and rvol >= 1.4) else (7 if is_smc else 4),
        "entry_price": round(live, 2),
        "stop_loss": round(swing_low * 0.98, 2),
        "target_1": round(swing_high, 2),
        "target_2": round(swing_high * 1.05, 2),
        "setup_details": f"4H Market Structure: Higher Highs & Higher Lows (Trend: {trend.upper()}).",
        "execution_rules": f"Wait for 15m price retest into Order Block / FVG liquidity zone near ₹{swing_low:.2f}. Confirm with Change of Character (CHoCH) or Break of Structure (BOS). Target next liquidity pool at ₹{swing_high:.2f}.",
        "risk_reward": "1 : 3.0",
        "coded_exit_rules": {
            "scale_out_pct": 50,
            "scale_out_target": round(swing_high, 2),
            "stop_to_breakeven_at": round(swing_high, 2),
            "trailing_anchor": "Swing Higher Lows",
            "hard_exit_condition": "4H Structure Breakdown below swing low"
        }
    }

    # 3. Linda Raschke Holy Grail
    strat_holy_grail = evaluate_holy_grail(price_dict, technicals_dict)

    # 4. Linda Raschke Turtle Soup
    strat_turtle_soup = evaluate_turtle_soup(price_dict, technicals_dict)

    # 5. Stan Weinstein Stage 2 Breakout
    strat_weinstein = evaluate_weinstein_stage2(price_dict, technicals_dict, range_52w)

    # 6. Quality Compounder Pullback (Long-Term GARP / Wealthyfied Quality Down)
    strat_quality = evaluate_quality_down_stocks(price_dict, technicals_dict, range_52w)

    # 7. Nicolas Darvas Box Breakout (Momentum Swing)
    strat_darvas = evaluate_darvas_box(price_dict, technicals_dict, range_52w)

    # 8. Coffee Can High-ROCE Compounder (Long-Term)
    strat_coffee_can = evaluate_coffee_can(price_dict, technicals_dict, range_52w)

    # 9. Trend Pullback (20/50 EMA Bounce)
    strat_trend_pullback = evaluate_trend_pullback(price_dict, technicals_dict, range_52w)

    # 10. RSI Oversold 200-SMA Bluechip Bounce
    strat_rsi_bounce = evaluate_rsi_oversold_bounce(price_dict, technicals_dict, range_52w)

    # 11. The Wealth Star 10 EMA Pullback (Rahul Katekar)
    strat_wealth_star = evaluate_wealth_star_10ema(price_dict, technicals_dict, range_52w)

    base_strats = [
        strat_minervini,
        strat_darvas,
        strat_wealth_star,
        strat_trend_pullback,
        strat_rsi_bounce,
        strat_smc,
        strat_holy_grail,
        strat_turtle_soup,
        strat_weinstein,
        strat_quality,
        strat_coffee_can
    ]

    # Evaluate complete 57-strategy institutional suite from StrategyRegistry
    try:
        from strategies.registry import StrategyRegistry
        reg = StrategyRegistry()
        bundle = {
            "price": price_dict,
            "technicals": technicals_dict,
            "range_52w": range_52w
        }
        reg_signals = reg.evaluate_all(bundle)
        existing_names = {s["name"].lower() for s in base_strats}
        
        for sig in reg_signals:
            if sig.name.lower() not in existing_names:
                base_strats.append({
                    "name": sig.name,
                    "category": sig.category,
                    "triggered": sig.triggered,
                    "confidence": sig.confidence,
                    "entry_price": sig.entry_price,
                    "stop_loss": sig.stop_loss,
                    "target_1": sig.target_1,
                    "target_2": sig.target_2,
                    "setup_details": sig.setup_details,
                    "execution_rules": sig.execution_rules,
                    "risk_reward": sig.risk_reward,
                    "coded_exit_rules": sig.coded_exit_rules
                })
    except Exception as e:
        logger.warning(f"Error evaluating StrategyRegistry in scoring: {e}")

    return base_strats

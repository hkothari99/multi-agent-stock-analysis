"""
Specialist Evaluation Agents.
Implements Bull, Bear, Technician, Fundamentalist, and Newsdesk agents.
"""

from typing import Dict, Any, Tuple, List


def evaluate_bull_panel(evidence: Dict[str, Any]) -> Tuple[int, List[str]]:
    """Bull Agent: Focuses on institutional volume, stage 2 expansion, and upside catalysts."""
    price = evidence.get("price", {})
    range_52w = evidence.get("range_52w", {})
    technicals = evidence.get("technicals", {})
    analyst = evidence.get("analyst", {})
    news = evidence.get("news", {})

    rvol = float(technicals.get("rvol") or 1.0)
    pos_52w = float(range_52w.get("position_pct") or 50.0)
    price_vs_sma = float(technicals.get("price_vs_sma_pct") or 0.0)
    trend = str(technicals.get("trend") or "sideways").lower()
    day_range_pos = float(technicals.get("day_range_position_pct") or 50.0)
    upside_pct = analyst.get("upside_pct")
    buy_pct = analyst.get("buy_pct")
    pos_news = news.get("positive", 0)
    neg_news = news.get("negative", 0)

    score = 0
    reasons = []

    if rvol >= 2.0:
        score += 18
        reasons.append(f"Institutional volume surge at {rvol}x average")
    elif rvol >= 1.3:
        score += 10
        reasons.append(f"Elevated trading volume at {rvol}x average")

    if pos_52w >= 85.0:
        score += 16
        reasons.append(f"Breakout near 52-week high at {pos_52w}% range")
    elif pos_52w >= 70.0:
        score += 8

    if price_vs_sma > 0 and trend == "up":
        score += 15
        reasons.append(f"Price +{price_vs_sma}% above rising SMA in clear uptrend")
    elif price_vs_sma > 0:
        score += 8

    if day_range_pos >= 70.0:
        score += 14
        reasons.append(f"Strong session close at top {day_range_pos}% of daily range")

    if upside_pct is not None and upside_pct >= 10.0:
        score += 15
        reasons.append(f"Broker target implies {upside_pct}% upside")

    if buy_pct is not None and buy_pct >= 80.0:
        score += 10
        reasons.append(f"Strong analyst consensus with {buy_pct}% buy ratings")

    if pos_news > neg_news:
        score += 8
        reasons.append(f"Positive sentiment with {pos_news} positive headline(s)")

    score = min(100, max(0, score))
    return score, reasons[:3]


def evaluate_bear_panel(evidence: Dict[str, Any]) -> Tuple[int, List[str]]:
    """Bear Agent: Identifies overhead supply, distribution, and structural breakdown risks."""
    range_52w = evidence.get("range_52w", {})
    technicals = evidence.get("technicals", {})
    analyst = evidence.get("analyst", {})
    news = evidence.get("news", {})

    rvol = float(technicals.get("rvol") or 1.0)
    pos_52w = float(range_52w.get("position_pct") or 50.0)
    price_vs_sma = float(technicals.get("price_vs_sma_pct") or 0.0)
    trend = str(technicals.get("trend") or "sideways").lower()
    day_range_pos = float(technicals.get("day_range_position_pct") or 50.0)
    upside_pct = analyst.get("upside_pct")
    neg_news = news.get("negative", 0)
    pos_news = news.get("positive", 0)

    score = 0
    reasons = []

    if rvol < 0.9:
        score += 14
        reasons.append(f"Weak volume participation at {rvol}x average")

    if pos_52w < 30.0:
        score += 18
        reasons.append(f"Lagging near 52-week low at {pos_52w}% range")
    elif pos_52w < 45.0:
        score += 8

    if price_vs_sma < 0 or trend == "down":
        score += 15
        reasons.append(f"Downtrend pressure: {price_vs_sma}% below SMA")

    if upside_pct is not None and upside_pct <= 0:
        score += 15
        reasons.append(f"Price target exhausted at {upside_pct}% headroom")

    if neg_news > pos_news:
        score += 10
        reasons.append(f"Adverse newsflow with {neg_news} negative headline(s)")

    if day_range_pos <= 30.0:
        score += 10
        reasons.append(f"Weak close at lower {day_range_pos}% of daily range")

    score = min(100, max(0, score))
    return score, reasons[:3]

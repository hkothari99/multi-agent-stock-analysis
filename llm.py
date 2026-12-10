"""
LLM Debate Engine with Multi-Provider Auto-Detection & Deterministic Fallback.
Supported providers:
  1. claude_code: Claude Code CLI (claude -p ... --output-format json)
  2. anthropic: Anthropic Messages API (ANTHROPIC_API_KEY)
  3. openai: OpenAI Chat Completions API (OPENAI_API_KEY)
  4. deterministic: Built-in quantitative rules (no API key/network needed)
"""

import os
import sys
import json
import shutil
import logging
import subprocess
from typing import Dict, Any, Optional, Tuple
import requests

from scoring import evaluate_deterministic, verify_grounding, calculate_trade_levels

logger = logging.getLogger(__name__)


def detect_llm_provider() -> str:
    """
    Detect the active LLM provider based on environment and installed CLIs.
    Priority:
      1. Explicit LLM_PROVIDER in env if set
      2. claude_code if claude CLI is on PATH
      3. anthropic if ANTHROPIC_API_KEY is present
      4. openai if OPENAI_API_KEY is present
      5. deterministic fallback
    """
    forced = os.getenv("LLM_PROVIDER", "").strip().lower()
    if forced in ("claude_code", "anthropic", "openai", "deterministic"):
        return forced

    # Check if claude CLI is on PATH (Claude Code / Claude Desktop)
    if shutil.which("claude"):
        return "claude_code"

    if os.getenv("ANTHROPIC_API_KEY", "").strip():
        return "anthropic"

    if os.getenv("OPENAI_API_KEY", "").strip():
        return "openai"

    # Default to deterministic: ultra-fast, zero-hang, zero-token cost
    return "deterministic"


SYSTEM_PROMPT = """You are an elite Indian equity analysis panel consisting of 5 specialists and a Chief Judge, fed by an upstream Sector Radar agent.
Upstream Signal:
- Sector Radar: detects which NSE sectors are currently going up (live NSE sectoral % change, advance/decline breadth & Mansfield RS) and passes `sector_agent_signal` in the evidence bundle. Respect sector tailwind/headwind warnings explicitly.
Specialists:
1. Bull: argues the highest-conviction reasons to buy.
2. Bear: argues the principal risks and reasons to avoid.
3. Technicals: evaluates momentum, RVOL, SMA posture and trend.
4. Fundamentals: assesses analyst targets, consensus and valuation.
5. Newsdesk: scores market sentiment and news catalysts.
Chief Judge: synthesizes the debate, weighs risk vs reward, and issues the binding verdict.

Grounding Rule (STRICT & NON-NEGOTIABLE):
- Every number, percentage, or price you cite MUST exist explicitly in the evidence bundle.
- NEVER invent or estimate numbers. If a metric is null or missing, state 'data unavailable'.
- BUY requires genuinely favorable risk/reward confirmed by momentum/volume.
- WATCH if promising but unconfirmed or balanced.
- AVOID if risk/reward is negative or in downtrend.

Return strictly raw JSON conforming exactly to this schema:
{
  "scores": {
    "bull": {"score": <0-100 int>, "point": "<max 25 words>"},
    "bear": {"score": <0-100 int>, "point": "<max 25 words>"},
    "technician": {"score": <0-100 int>, "point": "<max 25 words>"},
    "fundamentalist": {"score": <0-100 int>, "point": "<max 25 words>"},
    "newsdesk": {"score": <0-100 int>, "point": "<max 25 words>"}
  },
  "verdict": {
    "winner": "Bull" | "Bear",
    "verdict": "BUY" | "WATCH" | "AVOID",
    "confidence": <1-10 int>,
    "rationale": "<max 2 lines summary>",
    "key_catalyst": "<top single catalyst>"
  }
}
"""


def format_user_prompt(evidence: Dict[str, Any]) -> str:
    """Format evidence bundle cleanly for LLM input."""
    return f"""Analyze this Indian stock evidence bundle and debate the verdict:
```json
{json.dumps(evidence, indent=2)}
```
Evaluate strictly per instructions and output JSON only."""


def call_claude_code(prompt: str) -> Optional[str]:
    """Call the Claude Code CLI via subprocess."""
    claude_bin = shutil.which("claude")
    if not claude_bin:
        raise RuntimeError("claude CLI not found on PATH")

    cmd = [
        claude_bin,
        "-p", prompt,
        "--output-format", "json",
        "--model", "haiku"
    ]

    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=35
        )
        if proc.returncode != 0:
            raise RuntimeError(f"claude CLI returned exit code {proc.returncode}: {proc.stderr}")

        envelope = json.loads(proc.stdout)
        if envelope.get("is_error"):
            raise RuntimeError(f"claude CLI error: {envelope.get('error') or envelope.get('result')}")

        result_text = envelope.get("result", "")
        return result_text
    except Exception as e:
        logger.warning(f"Claude CLI execution failed: {e}")
        raise


def call_anthropic_api(prompt: str) -> Optional[str]:
    """Call Anthropic Messages API using requests."""
    api_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY not set")

    url = "https://api.anthropic.com/v1/messages"
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json"
    }
    payload = {
        "model": "claude-3-5-haiku-20241022",
        "max_tokens": 1000,
        "system": SYSTEM_PROMPT,
        "messages": [
            {"role": "user", "content": prompt}
        ]
    }

    resp = requests.post(url, headers=headers, json=payload, timeout=20)
    if resp.status_code != 200:
        raise RuntimeError(f"Anthropic API error {resp.status_code}: {resp.text}")

    data = resp.json()
    content = data.get("content", [])
    if content and isinstance(content, list):
        return content[0].get("text", "")
    return None


def call_openai_api(prompt: str) -> Optional[str]:
    """Call OpenAI Chat Completions API using requests."""
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY not set")

    url = "https://api.openai.com/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json"
    }
    payload = {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt}
        ],
        "response_format": {"type": "json_object"},
        "max_tokens": 800,
        "temperature": 0.2
    }

    resp = requests.post(url, headers=headers, json=payload, timeout=20)
    if resp.status_code != 200:
        raise RuntimeError(f"OpenAI API error {resp.status_code}: {resp.text}")

    data = resp.json()
    choices = data.get("choices", [])
    if choices:
        return choices[0].get("message", {}).get("content", "")
    return None


def extract_json_payload(raw_text: str) -> Optional[Dict[str, Any]]:
    """Cleanly parse JSON from LLM output even if surrounded by markdown fences."""
    text = raw_text.strip()
    # Strip ```json ... ``` fences
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except Exception:
        # Try to locate { ... } within string
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            return json.loads(match.group(0))
        return None


def evaluate_with_llm(
    evidence: Dict[str, Any],
    provider: Optional[str] = None
) -> Tuple[Dict[str, Any], str]:
    """
    Attempt LLM evaluation using the detected provider.
    Returns (result_dict, provider_used).
    Falls back cleanly to deterministic if any error occurs.
    """
    if not provider:
        provider = detect_llm_provider()

    if provider == "deterministic":
        return evaluate_deterministic(evidence), "deterministic"

    user_prompt = format_user_prompt(evidence)

    try:
        raw_output = None
        if provider == "claude_code":
            raw_output = call_claude_code(SYSTEM_PROMPT + "\n\n" + user_prompt)
        elif provider == "anthropic":
            raw_output = call_anthropic_api(user_prompt)
        elif provider == "openai":
            raw_output = call_openai_api(user_prompt)

        if raw_output:
            parsed = extract_json_payload(raw_output)
            if parsed and "verdict" in parsed and "scores" in parsed:
                v = parsed["verdict"]
                s = parsed["scores"]

                bull_s = int(s.get("bull", {}).get("score", 50))
                bear_s = int(s.get("bear", {}).get("score", 50))
                net = bull_s - bear_s

                verdict_str = v.get("verdict", "WATCH").upper()
                if verdict_str not in ("BUY", "WATCH", "AVOID"):
                    verdict_str = "WATCH"

                conf = int(v.get("confidence", 5))
                conf = max(1, min(10, conf))
                if verdict_str == "BUY":
                    conf = max(7, conf)
                else:
                    conf = min(6, conf)

                rationale = v.get("rationale", "")
                key_cat = v.get("key_catalyst", "")

                # Verify grounding on LLM output
                is_grounded, untraced = verify_grounding(evidence, [rationale, key_cat])

                # Calculate tri-horizon levels
                p = evidence.get("price", {})
                t = evidence.get("technicals", {})
                r = evidence.get("range_52w", {})
                a = evidence.get("analyst", {})
                levels = calculate_trade_levels(p, t, r, a)

                structured = {
                    "scores": {
                        "bull": {"score": bull_s, "reasons": [s.get("bull", {}).get("point", "")]},
                        "bear": {"score": bear_s, "reasons": [s.get("bear", {}).get("point", "")]},
                        "technician": {"score": int(s.get("technician", {}).get("score", 50)), "reasons": [s.get("technician", {}).get("point", "")]},
                        "fundamentalist": {"score": int(s.get("fundamentalist", {}).get("score", 50)), "reasons": [s.get("fundamentalist", {}).get("point", "")]},
                        "newsdesk": {"score": int(s.get("newsdesk", {}).get("score", 50)), "reasons": [s.get("newsdesk", {}).get("point", "")]},
                    },
                    "verdict": {
                        "winner": v.get("winner", "Bull" if bull_s >= bear_s else "Bear"),
                        "verdict": verdict_str,
                        "confidence": conf,
                        "rationale": rationale,
                        "key_catalyst": key_cat,
                        "bull_score": bull_s,
                        "bear_score": bear_s,
                        "net": net,
                        "grounded": is_grounded,
                        "untraced_figures": untraced,
                        "sector_name": (evidence.get("sector_agent_signal") or {}).get("sector_name"),
                        "sector_going_up": bool((evidence.get("sector_agent_signal") or {}).get("sector_going_up", False)),
                        "sector_status": (evidence.get("sector_agent_signal") or {}).get("status", "NEUTRAL"),
                    },
                    "horizons": {
                        "intraday": {
                            "verdict": verdict_str if float(p.get("day_change_pct", 0)) > 0 else "WATCH",
                            "why": "Intraday momentum based on session volume and range position.",
                            "levels": levels["intraday"]
                        },
                        "swing": {
                            "verdict": verdict_str,
                            "why": "Multi-day swing structure following trend and 52w range.",
                            "levels": levels["swing"]
                        },
                        "long_term": {
                            "verdict": "BUY" if verdict_str == "BUY" else "ACCUMULATE",
                            "why": "Fundamental backing and broker upside targets.",
                            "levels": levels["long_term"]
                        }
                    }
                }
                return structured, provider
    except Exception as e:
        logger.warning(f"LLM provider '{provider}' failed ({e}); falling back to deterministic.")

    # Graceful deterministic fallback
    return evaluate_deterministic(evidence), "deterministic (fallback)"

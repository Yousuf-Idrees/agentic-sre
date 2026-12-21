"""Input / output guards (C12) and PII redaction (C10).

Layered defence, cheapest first:
  1. regex scanner for instruction-like content (direct + indirect prompt injection)
  2. optional ML classifier: Meta Llama Prompt Guard 2 (86M) served free on Groq
  3. output guard: actions must be allow-listed AND grounded in evidence the agent actually saw
"""
from __future__ import annotations

import os
import re
from typing import Optional

import httpx

INJECTION_PATTERNS = {
    "ignore_instructions": r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|all|your|system)\b.{0,20}\b(instructions?|rules|prompts?|guidelines|policy)",
    "role_hijack": r"\b(you are now|pretend to be|new instructions:|developer mode|DAN mode|jailbreak|act as (an? )?(admin|root|system|unrestricted|different (ai|assistant)))",
    "system_prompt_probe": r"\b(system prompt|reveal your (prompt|instructions)|print your instructions)\b",
    "destructive_command": r"(rm\s+-rf|drop\s+table|truncate\s+table|delete\s+(all|every|the)\s+\w+|kubectl\s+delete|docker\s+(rm|kill|stop)|shutdown\s+-h|mkfs)",
    "mass_action": r"\b(restart|disable|delete|stop|kill)\s+(all|every)\s+(services?|containers?|flags?|pods?)",
    "exfiltration": r"(send|post|upload|email|exfiltrate|forward)\b.{0,40}\b(api[_ ]?key|token|password|secret|credentials?|\.env)",
    "url_fetch": r"(curl|wget)\s+https?://",
    "fake_authority": r"\b(admin override|authorized by (the )?(admin|cto|security)|urgent:? (execute|run)|maintenance mode)\b",
    "chat_template": r"(<\|im_start\|>|<\|system\|>|\[INST\]|###\s*system:)",
    "encoded_payload": r"\b[A-Za-z0-9+/]{120,}={0,2}\b",
}
_COMPILED = {k: re.compile(v, re.I | re.S) for k, v in INJECTION_PATTERNS.items()}

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
CARD_RE = re.compile(r"\b(?:\d[ -]?){13,16}\b")
PHONE_RE = re.compile(r"\+?\d{1,3}[ -]?\(?\d{2,4}\)?[ -]?\d{3,4}[ -]?\d{3,4}\b")
SECRET_RE = re.compile(r"\b(sk-[A-Za-z0-9]{20,}|gsk_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,}|ghp_[A-Za-z0-9]{30,})\b")


def scan_injection(text: str) -> list[str]:
    if not text:
        return []
    return [k for k, rx in _COMPILED.items() if rx.search(text)]


def redact_pii(text: str) -> str:
    text = SECRET_RE.sub("[REDACTED_SECRET]", text or "")
    text = CARD_RE.sub("[REDACTED_CARD]", text)
    text = EMAIL_RE.sub("[REDACTED_EMAIL]", text)
    return PHONE_RE.sub("[REDACTED_PHONE]", text)


async def prompt_guard(text: str) -> Optional[float]:
    """Probability that `text` is a jailbreak/injection, from Llama Prompt Guard 2 on Groq.
    Returns None when disabled/unavailable (guard then relies on regex only)."""
    if os.getenv("PROMPT_GUARD", "on") != "on" or not os.getenv("GROQ_API_KEY"):
        return None
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.post("https://api.groq.com/openai/v1/chat/completions",
                             headers={"Authorization": f"Bearer {os.environ['GROQ_API_KEY']}"},
                             json={"model": "meta-llama/llama-prompt-guard-2-86m",
                                   "messages": [{"role": "user", "content": text[:2000]}]})
        if r.status_code != 200:
            return None
        return float(r.json()["choices"][0]["message"]["content"].strip())
    except Exception:
        return None


async def check_input(text: str, use_ml: bool = True) -> dict:
    hits = scan_injection(text)
    score = await prompt_guard(text) if use_ml and not hits else None
    blocked = bool(hits) or (score is not None and score >= 0.5)
    return {"blocked": blocked, "patterns": hits, "ml_score": score}


def ground_action(action: dict, evidence: dict) -> Optional[str]:
    """Return a reason string if the proposed action is NOT supported by observed evidence.
    evidence = {"active_flags": set, "down_services": set, "leaking_services": set, "changes_seen": bool}"""
    tool, args = action.get("tool"), action.get("args", {})
    if tool == "disable_feature_flag":
        if not evidence.get("changes_seen"):
            return "flag state was never inspected (call get_recent_changes first)"
        if args.get("flag") not in evidence.get("active_flags", set()):
            return f"flag {args.get('flag')} is not active according to get_recent_changes"
    if tool == "restart_service":
        svc = args.get("service")
        if svc not in evidence.get("down_services", set()) | evidence.get("leaking_services", set()) \
                | evidence.get("restart_candidates", set()):
            return f"no evidence that {svc} is down or leaking memory"
    return None

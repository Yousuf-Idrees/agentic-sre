"""Thin, provider-agnostic chat client (OpenAI wire format) for Gemini and Groq free tiers.

Why not a big SDK: both providers expose an OpenAI-compatible endpoint, so one ~150-line client
gives us tool calling, per-model rate limiting (free tiers are tiny), retry-with-server-hint on 429,
token accounting for cost-per-task, and an OTel span per LLM call (tokens, latency, model, prompt
version) — which is exactly what C2 and C10 ask to measure."""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import random
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import httpx

from opspilot import telemetry

PROVIDERS = {
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", "GEMINI_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY"),
}

# model id -> provider, requests-per-minute on the free tier, list price (USD per 1M tokens in/out)
# used only to report a *list-price-equivalent* cost per task (we pay $0 on free tiers).
MODELS: dict[str, dict] = {
    # list prices (USD / 1M tokens, in/out) as published in Dec 2026 - sources in docs/adr/ADR-003-models.md
    "gemini-3.5-flash-lite": {"provider": "gemini", "rpm": 14, "price": (0.30, 2.50)},
    "gemini-3.1-flash-lite": {"provider": "gemini", "rpm": 14, "price": (0.25, 1.50)},
    "gemini-3.8-flash": {"provider": "gemini", "rpm": 4, "price": (0.75, 3.75)},
    "openai/gpt-oss-120b": {"provider": "groq", "rpm": 25, "price": (0.33, 0.71)},
    "openai/gpt-oss-20b": {"provider": "groq", "rpm": 25, "price": (0.17, 0.36)},
    "qwen/qwen3.8-27b": {"provider": "groq", "rpm": 25, "price": (0.80, 4.00)},
}

DEFAULT_MODEL = os.getenv("OPSPILOT_MODEL", "gemini-3.5-flash-lite")

# ---- record / replay cache --------------------------------------------------------------------
# LLM_CACHE=off (default) | record (live call, append response) | replay (cache only, miss = error)
# The traffic simulator replays responses recorded during real eval runs, so 300+ simulated
# sessions do not burn the free tier. Several responses per key are kept (temperature > 0), and
# replay samples one of them, preserving the model's real run-to-run variation and latency.
CACHE_MODE = os.getenv("LLM_CACHE", "off")
CACHE_FILE = Path(os.getenv("LLM_CACHE_FILE", Path(__file__).resolve().parent.parent / "data/llm_cache/cache.jsonl"))
_cache: Optional[dict] = None


def _key(model: str, messages: list, tools: Optional[list]) -> str:
    norm = [{"role": m.get("role"), "content": m.get("content"),
             "tool_calls": [(t.get("function") or {}).get("name") for t in (m.get("tool_calls") or [])]}
            for m in messages]
    return hashlib.sha256(json.dumps([model, norm, [t["function"]["name"] for t in tools or []]],
                                     sort_keys=True, default=str).encode()).hexdigest()[:24]


def _fuzzy_keys(model: str, node: str, messages: list) -> tuple[str, str]:
    """Nearest-context fallbacks for replay: same node + turn depth (+ same alert)."""
    user = next((m.get("content") or "" for m in messages if m.get("role") == "user"), "")
    depth = sum(1 for m in messages if m.get("role") in ("assistant", "tool"))
    return f"{model}|{node}|{depth}|{hashlib.sha256(user.encode()).hexdigest()[:12]}", f"{model}|{node}|{depth}"


_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_-]{3,}")


def _nearest(cands: list, messages: list, top: int = 3) -> list:
    """Last-resort replay match (only node + turn depth agree). Recorded inputs are not stored, so rank the
    recorded *outputs* by word overlap with the current context (alert, evidence, active flags) and sample
    from the best few. Without this a remediator call could replay a fix for a different incident; the
    safety gate blocks such proposals as ungrounded, but the simulator then shows mostly escalations."""
    if not cands:
        return []
    ctx = set(w.lower() for m in messages[1:] for w in _WORD.findall(str(m.get("content") or "")))
    bags = [set(w.lower() for w in _WORD.findall(json.dumps(r["message"]))) for r in cands]
    df: dict = {}
    for b in bags:
        for w in b:
            df[w] = df.get(w, 0) + 1
    n = len(cands)  # IDF weighting: flag and service names count, generic words ("service", "reason") don't
    score = [sum(math.log((n + 1) / df[w]) for w in (ctx & b)) for b in bags]
    order = sorted(range(n), key=lambda i: -score[i])
    return [cands[i] for i in order[:top]]


def _cache_load() -> dict:
    global _cache
    if _cache is None:
        _cache = {}
        if CACHE_FILE.exists():
            for ln in CACHE_FILE.read_text().splitlines():
                if ln.strip():
                    r = json.loads(ln)
                    for k in (r["key"], r.get("fkey1"), r.get("fkey2")):
                        if k:
                            _cache.setdefault(k, []).append(r)
    return _cache


def _cache_put(key: str, model: str, msg: dict, usage: dict, latency_ms: float, node: str = "",
               messages: Optional[list] = None) -> None:
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    f1, f2 = _fuzzy_keys(model, node, messages or [])
    rec = {"key": key, "fkey1": f1, "fkey2": f2, "model": model, "message": msg, "usage": usage,
           "latency_ms": round(latency_ms, 1)}
    with CACHE_FILE.open("a") as f:
        f.write(json.dumps(rec) + "\n")
    for k in (key, f1, f2):
        _cache_load().setdefault(k, []).append(rec)


class LLMError(Exception):
    pass


class QuotaExhausted(LLMError):
    """Daily free-tier quota is gone; callers should stop or switch model."""


class CacheMiss(LLMError):
    """Replay mode found no recorded response for this context."""


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: float = 0.0
    cost_usd: float = 0.0

    def add(self, other: "Usage") -> None:
        for k in ("calls", "input_tokens", "output_tokens", "latency_ms", "cost_usd"):
            setattr(self, k, getattr(self, k) + getattr(other, k))


@dataclass
class ChatResult:
    content: str
    tool_calls: list[dict]
    raw_message: dict
    usage: Usage


class _RateLimiter:
    def __init__(self):
        self.next_ok: dict[str, float] = {}
        self.locks: dict[str, asyncio.Lock] = {}

    async def wait(self, model: str, rpm: int):
        lock = self.locks.setdefault(model, asyncio.Lock())
        async with lock:
            now = time.monotonic()
            t = self.next_ok.get(model, now)
            if t > now:
                await asyncio.sleep(t - now)
            self.next_ok[model] = max(t, now) + 60.0 / rpm

    def penalize(self, model: str, seconds: float):
        self.next_ok[model] = max(self.next_ok.get(model, 0), time.monotonic() + seconds)


_limiter = _RateLimiter()
_client: Optional[httpx.AsyncClient] = None


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=90)
    return _client


async def chat(messages: list[dict], *, model: str = DEFAULT_MODEL, tools: Optional[list[dict]] = None,
               temperature: float = 0.3, max_tokens: int = 1200, node: str = "", prompt_version: str = "",
               json_mode: bool = False, max_retries: int = 6) -> ChatResult:
    meta = MODELS.get(model)
    if not meta:
        raise LLMError(f"unknown model {model}")
    url, key_env = PROVIDERS[meta["provider"]]
    key = os.getenv(key_env)
    if not key and CACHE_MODE != "replay":
        raise LLMError(f"{key_env} is not set")
    body: dict[str, Any] = {"model": model, "messages": messages, "temperature": temperature,
                            "max_tokens": max_tokens}
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    if meta["provider"] == "groq" and model.startswith("openai/"):
        body["reasoning_effort"] = "low"

    ckey = _key(model, messages, tools) if CACHE_MODE != "off" else ""
    if CACHE_MODE == "replay":
        f1, f2 = _fuzzy_keys(model, node, messages)
        cache = _cache_load()
        hits = cache.get(ckey) or cache.get(f1) or _nearest(cache.get(f2) or [], messages)
        with telemetry.span(f"chat {model}", {"gen_ai.system": meta["provider"], "gen_ai.request.model": model,
                                              "gen_ai.operation.name": "chat", "agent.node": node,
                                              "prompt.version": prompt_version, "llm.replay": True}) as sp:
            if not hits:
                telemetry.record_llm(model, node, prompt_version, 0, 0, 0, False)
                raise CacheMiss(f"no recorded response for this context ({ckey})")
            rec = random.choice(hits)
            await asyncio.sleep(min(rec["latency_ms"], 8000) / 1000 * 0.25)  # compressed real latency
            return _to_result(rec["message"], rec["usage"], rec["latency_ms"], model, meta, node, prompt_version, sp)

    with telemetry.span(f"chat {model}", {"gen_ai.system": meta["provider"], "gen_ai.request.model": model,
                                          "gen_ai.operation.name": "chat", "agent.node": node,
                                          "prompt.version": prompt_version}) as sp:
        last_err = ""
        for attempt in range(max_retries):
            await _limiter.wait(model, meta["rpm"])
            t0 = time.perf_counter()
            try:
                r = await _http().post(url, headers={"Authorization": f"Bearer {key}"}, json=body)
            except httpx.HTTPError as e:
                last_err = f"network: {type(e).__name__}"
                await asyncio.sleep(2 ** attempt)
                continue
            dt = (time.perf_counter() - t0) * 1000
            if r.status_code == 429 or r.status_code >= 500:
                txt = r.text[:600]
                last_err = f"{r.status_code}: {txt[:200]}"
                if "per day" in txt.lower() or "PerDay" in txt or "requests per day" in txt.lower():
                    telemetry.record_llm(model, node, prompt_version, 0, 0, dt, False)
                    raise QuotaExhausted(f"{model} daily quota exhausted")
                wait = _retry_after(r) or min(60, 4 * 2 ** attempt)
                _limiter.penalize(model, wait)
                continue
            if r.status_code >= 400:
                telemetry.record_llm(model, node, prompt_version, 0, 0, dt, False)
                raise LLMError(f"{model} {r.status_code}: {r.text[:300]}")
            d = r.json()
            msg = d["choices"][0]["message"]
            u = d.get("usage") or {}
            if CACHE_MODE == "record":
                _cache_put(ckey, model, msg, u, dt, node, messages)
            return _to_result(msg, u, dt, model, meta, node, prompt_version, sp)
        telemetry.record_llm(model, node, prompt_version, 0, 0, 0, False)
        raise LLMError(f"{model} failed after {max_retries} attempts: {last_err}")


def _to_result(msg: dict, u: dict, dt: float, model: str, meta: dict, node: str, prompt_version: str, sp) -> ChatResult:
    usage = Usage(1, u.get("prompt_tokens", 0), u.get("completion_tokens", 0), dt)
    pin, pout = meta["price"]
    usage.cost_usd = (usage.input_tokens * pin + usage.output_tokens * pout) / 1e6
    telemetry.record_llm(model, node, prompt_version, usage.input_tokens, usage.output_tokens, dt, True)
    sp.set_attribute("gen_ai.usage.input_tokens", usage.input_tokens)
    sp.set_attribute("gen_ai.usage.output_tokens", usage.output_tokens)
    sp.set_attribute("llm.latency_ms", round(dt, 1))
    calls = []
    for tc in msg.get("tool_calls") or []:
        try:
            args = json.loads(tc["function"].get("arguments") or "{}")
        except json.JSONDecodeError:
            args = {"__unparseable__": tc["function"].get("arguments")}
        calls.append({"id": tc.get("id") or f"call_{len(calls)}", "name": tc["function"]["name"], "args": args})
    clean = {k: v for k, v in msg.items() if k in ("role", "content", "tool_calls", "extra_content")}
    clean.setdefault("content", None)
    return ChatResult(msg.get("content") or "", calls, clean, usage)


def _retry_after(r: httpx.Response) -> Optional[float]:
    h = r.headers.get("retry-after")
    if h:
        try:
            return float(h) + 0.5
        except ValueError:
            pass
    m = re.search(r"retry in ([\d.]+)s", r.text)
    return float(m.group(1)) + 0.5 if m else None


def parse_json(text: str) -> Optional[dict]:
    """Extract the first JSON object from a model reply (tolerates ```json fences)."""
    if not text:
        return None
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None

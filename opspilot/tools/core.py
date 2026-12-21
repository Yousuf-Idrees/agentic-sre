"""Tool registry + execution wrapper (C4).

Every call goes through `ToolBox.call()`:
  validate input (Pydantic) -> runtime fault injection (for demos/tests) -> timeout ->
  retries with exponential backoff on retryable errors -> output budget -> OTel span + metrics
and always returns a ToolResult envelope (never raises into the agent loop).
"""
from __future__ import annotations

import asyncio
import json
import random
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

from pydantic import BaseModel, ValidationError

from opspilot import config, telemetry
from opspilot.tools import schemas as S
from opspilot.tools.backends import BackendError

MAX_RESULT_CHARS = 2400  # context budget per tool result (~600 tokens)


@dataclass
class ToolSpec:
    name: str
    description: str
    input_model: type[BaseModel]
    fn: Callable[..., Awaitable[Any]]
    kind: str = "read"            # read | action | escalation | knowledge
    irreversible: bool = False


@dataclass
class ToolBox:
    backend: Any
    timeout_s: float = config.TOOL_TIMEOUT_S
    retries: int = config.TOOL_RETRIES
    faults: dict = field(default_factory=dict)   # tool name -> timeout|error|malformed|slow
    escalation_sink: Optional[Callable[[dict], Awaitable[Any]]] = None
    runbook_search: Optional[Callable[[str, int], Awaitable[Any]]] = None
    specs: dict = field(default_factory=dict)

    def __post_init__(self):
        b = self.backend
        add = self._add
        add("list_services", "List shop services that currently receive traffic with their request rate.",
            S.NoArgs, lambda a: b.services())
        add("get_service_health",
            "RED metrics for one service from traces: requests/s, error rate, p95 latency, failing operations "
            "and failing outbound calls. Start here for the alerted service.",
            S.ServiceHealthIn, lambda a: b.health(a.service, a.window_minutes))
        add("get_error_logs", "Recent WARN/ERROR log lines for one service (deduplicated, PII-redacted).",
            S.ErrorLogsIn, lambda a: b.logs(a.service, a.window_minutes, a.contains, a.limit))
        add("search_traces", "Find failing or slow traces for one service and their error messages.",
            S.TracesIn, lambda a: b.traces(a.service, a.window_minutes, a.only_errors, a.min_duration_ms, a.limit))
        add("get_resource_usage", "Container memory (and growth), CPU and uptime for one service.",
            S.ResourceIn, lambda a: b.resources(a.service))
        add("get_recent_changes",
            "Configuration changes: feature flags that are currently NOT at their default (off) value and "
            "when the flag config last changed. Correlate changes with symptoms.",
            S.ChangesIn, lambda a: b.changes(a.window_minutes))
        add("disable_feature_flag", "ACTION (needs approval): set a fault feature flag back to 'off'. Reversible.",
            S.DisableFlagIn, lambda a: b.disable_flag(a.flag), kind="action")
        add("restart_service",
            "ACTION (needs approval, irreversible: drops in-flight requests): restart one service container.",
            S.RestartIn, lambda a: b.restart(a.service), kind="action", irreversible=True)
        add("escalate_to_human", "Page the human on-call with a summary when you are unsure, blocked, or "
            "the fix is outside your allowed actions.", S.EscalateIn, self._escalate, kind="escalation")
        add("search_runbooks", "Search runbooks / service docs. Returns passages with doc ids to cite.",
            S.RunbookIn, self._runbooks, kind="knowledge")

    def _add(self, name, desc, model, fn, kind="read", irreversible=False):
        self.specs[name] = ToolSpec(name, desc, model, fn, kind, irreversible)

    async def _escalate(self, a: S.EscalateIn):
        rec = {"summary": a.summary, "severity": a.severity, "reason": a.reason, "ts": time.time()}
        if self.escalation_sink:
            await self.escalation_sink(rec)
        return {"paged": True, **rec}

    async def _runbooks(self, a: S.RunbookIn):
        if not self.runbook_search:
            raise BackendError("UPSTREAM_ERROR", "knowledge base not loaded", False)
        return await self.runbook_search(a.query, a.k)

    def names(self, kinds: tuple[str, ...] = ("read", "action", "escalation", "knowledge")) -> list[str]:
        return [n for n, s in self.specs.items() if s.kind in kinds]

    # ------------------------------------------------------------------
    async def call(self, name: str, args: dict | None, *, actor: str = "agent", approval_id: str = "") -> S.ToolResult:
        t0 = time.perf_counter()
        spec = self.specs.get(name)
        with telemetry.span(f"tool {name}", {"tool.name": name, "tool.kind": spec.kind if spec else "unknown",
                                             "gen_ai.operation.name": "execute_tool", "actor": actor}) as sp:
            res = await self._call(spec, name, args or {}, approval_id)
            res.latency_ms = round((time.perf_counter() - t0) * 1000, 1)
            sp.set_attribute("tool.ok", res.ok)
            sp.set_attribute("tool.attempts", res.attempts)
            if res.error:
                sp.set_attribute("tool.error_code", res.error.code.value)
            telemetry.record_tool(name, res.ok, res.latency_ms, res.error.code.value if res.error else "")
            return res

    async def _call(self, spec: Optional[ToolSpec], name: str, args: dict, approval_id: str = "") -> S.ToolResult:
        if spec is None:
            return S.ToolResult(ok=False, tool=name, error=S.ToolError(
                code=S.ErrorCode.NOT_FOUND, message=f"unknown tool '{name}'. Available: {', '.join(self.specs)}"))
        try:
            parsed = spec.input_model.model_validate(args)
        except ValidationError as e:
            msg = "; ".join(f"{'.'.join(map(str, er['loc']))}: {er['msg']}" for er in e.errors()[:4])
            return S.ToolResult(ok=False, tool=name, error=S.ToolError(
                code=S.ErrorCode.VALIDATION, message=f"invalid arguments -> {msg}", retryable=False))

        attempts, delay = 0, 0.4
        while True:
            attempts += 1
            try:
                data = await asyncio.wait_for(self._invoke(spec, parsed, approval_id), timeout=self.timeout_s)
                text = json.dumps(data, default=str)
                if len(text) > MAX_RESULT_CHARS:  # context budget: truncate, tell the model
                    data = {"truncated": True, "preview": text[:MAX_RESULT_CHARS]}
                return S.ToolResult(ok=True, tool=name, data=data, attempts=attempts)
            except asyncio.TimeoutError:
                err = S.ToolError(code=S.ErrorCode.TIMEOUT, message=f"{name} exceeded {self.timeout_s}s", retryable=True)
            except BackendError as e:
                err = S.ToolError(code=S.ErrorCode(e.code), message=e.message, retryable=e.retryable)
            except Exception as e:  # never crash the agent loop
                err = S.ToolError(code=S.ErrorCode.UPSTREAM, message=f"{type(e).__name__}: {e}"[:200], retryable=False)
            if not err.retryable or attempts > self.retries:
                return S.ToolResult(ok=False, tool=name, error=err, attempts=attempts)
            await asyncio.sleep(delay + random.random() * 0.2)  # exponential backoff with jitter
            delay *= 2

    async def _invoke(self, spec: ToolSpec, parsed: BaseModel, approval_id: str = ""):
        fault = self.faults.get(spec.name)
        if fault == "timeout":
            await asyncio.sleep(self.timeout_s + 1)
        elif fault == "error":
            raise BackendError("UPSTREAM_ERROR", "injected fault: backend returned 503", True)
        elif fault == "malformed":
            raise BackendError("MALFORMED_RESPONSE", "injected fault: backend returned non-JSON", True)
        elif fault == "slow":
            await asyncio.sleep(min(2.0, self.timeout_s / 2))
        return await spec.fn(parsed)

    def json_schemas(self, names: list[str]) -> list[dict]:
        """OpenAI-style function schemas for binding tools to the model."""
        out = []
        for n in names:
            s = self.specs[n]
            sch = s.input_model.model_json_schema()
            sch.pop("title", None)
            out.append({"type": "function", "function": {"name": n, "description": s.description, "parameters": sch}})
        return out

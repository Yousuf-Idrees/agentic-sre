"""Where tool data comes from.

LiveBackend    -> the running stack (Prometheus / Loki / Tempo / flagd file / docker-proxy).
FixtureBackend -> a snapshot recorded from the live stack (evals/fixtures/*.json), so evals are
                  deterministic, fast and runnable in CI with the *same* tool code and schemas.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Optional

import httpx

from opspilot import config

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
CARD_RE = re.compile(r"\b(?:\d[ -]?){13,16}\b")


def redact(text: str) -> str:
    """PII scrubbing applied to anything a tool returns to the model."""
    return CARD_RE.sub("[REDACTED_CARD]", EMAIL_RE.sub("[REDACTED_EMAIL]", text))


class BackendError(Exception):
    def __init__(self, code: str, message: str, retryable: bool):
        super().__init__(message)
        self.code, self.message, self.retryable = code, message, retryable


def _f(x: Any, nd: int = 3) -> Optional[float]:
    try:
        v = float(x)
        return None if v != v else round(v, nd)  # NaN -> None
    except (TypeError, ValueError):
        return None


class LiveBackend:
    name = "live"

    def __init__(self, timeout_s: float = config.TOOL_TIMEOUT_S):
        self.http = httpx.AsyncClient(timeout=timeout_s)

    async def _get(self, url: str, params: dict) -> Any:
        try:
            r = await self.http.get(url, params=params)
        except httpx.TimeoutException as e:
            raise BackendError("TIMEOUT", f"{url} timed out", True) from e
        except httpx.HTTPError as e:
            raise BackendError("UPSTREAM_ERROR", f"{url} unreachable: {type(e).__name__}", True) from e
        if r.status_code >= 500:
            raise BackendError("UPSTREAM_ERROR", f"{url} returned {r.status_code}", True)
        if r.status_code >= 400:
            raise BackendError("VALIDATION_ERROR", f"{url} rejected query: {r.text[:200]}", False)
        try:
            return r.json()
        except ValueError as e:
            raise BackendError("MALFORMED_RESPONSE", f"{url} returned non-JSON", True) from e

    async def _prom(self, q: str) -> list:
        d = await self._get(f"{config.PROMETHEUS_URL}/api/v1/query", {"query": q})
        return d.get("data", {}).get("result", [])

    async def _prom_scalar(self, q: str) -> Optional[float]:
        r = await self._prom(q)
        return _f(r[0]["value"][1]) if r else None

    # ---- read tools ----
    async def services(self) -> list[dict]:
        r = await self._prom('sum by (service_name)(rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}[5m]))')
        return sorted(({"service": x["metric"].get("service_name"), "rps": _f(x["value"][1])} for x in r),
                      key=lambda s: s["service"] or "")

    async def health(self, service: str, window: int) -> dict:
        sel = f'service_name="{service}",span_kind="SPAN_KIND_SERVER"'
        w = f"{window}m"
        rps = await self._prom_scalar(f"sum(rate(traces_span_metrics_calls_total{{{sel}}}[{w}]))")
        err = await self._prom_scalar(
            f'sum(rate(traces_span_metrics_calls_total{{{sel},status_code="STATUS_CODE_ERROR"}}[{w}]))')
        p95 = await self._prom_scalar(
            f"histogram_quantile(0.95, sum by (le)(rate(traces_span_metrics_duration_milliseconds_bucket{{{sel}}}[{w}])))")
        top = await self._prom(
            f'topk(3, sum by (span_name)(rate(traces_span_metrics_calls_total{{{sel},status_code="STATUS_CODE_ERROR"}}[{w}])) > 0)')
        # client-side view: errors this service sees when calling others
        dep = await self._prom(
            f'topk(3, sum by (span_name)(rate(traces_span_metrics_calls_total{{service_name="{service}",span_kind="SPAN_KIND_CLIENT",status_code="STATUS_CODE_ERROR"}}[{w}])) > 0)')
        error_rate = None if not rps else round((err or 0) / rps, 4)
        return {
            "service": service, "window_minutes": window,
            "requests_per_s": rps, "error_rate": error_rate if rps else None,
            "p95_latency_ms": p95,
            "top_failing_operations": [x["metric"].get("span_name") for x in top],
            "failing_outbound_calls": [x["metric"].get("span_name") for x in dep],
            "has_traffic": bool(rps),
        }

    async def logs(self, service: str, window: int, contains: Optional[str], limit: int) -> dict:
        q = f'{{service_name="{service}"}} | severity_number >= 13'
        if contains:
            q += f' |= "{contains}"'
        now = time.time_ns()
        d = await self._get(f"{config.LOKI_URL}/loki/api/v1/query_range",
                            {"query": q, "limit": limit, "start": now - window * 60 * 10**9, "end": now,
                             "direction": "backward"})
        lines = []
        for s in d.get("data", {}).get("result", []):
            sev = s["stream"].get("severity_text") or s["stream"].get("detected_level")
            for ts, body in s["values"]:
                lines.append({"ts": int(ts) // 10**9, "severity": sev, "message": redact(body)[:300],
                              "trace_id": s["stream"].get("trace_id")})
        lines.sort(key=lambda x: -x["ts"])
        # collapse duplicates so repeated errors don't flood the context window
        seen, uniq = {}, []
        for ln in lines:
            key = re.sub(r"[0-9a-f-]{8,}", "<id>", ln["message"])
            if key in seen:
                seen[key]["count"] += 1
            else:
                ln["count"] = 1
                seen[key] = ln
                uniq.append(ln)
        return {"service": service, "window_minutes": window, "total_warn_or_error_lines": len(lines),
                "distinct": uniq[:limit]}

    async def traces(self, service: str, window: int, only_errors: bool, min_ms: Optional[int], limit: int) -> dict:
        cond = [f'resource.service.name="{service}"']
        if only_errors:
            cond.append("status=error")
        if min_ms:
            cond.append(f"duration>{min_ms}ms")
        q = "{" + " && ".join(cond) + "}"
        now = int(time.time())
        d = await self._get(f"{config.TEMPO_URL}/api/search",
                            {"q": q, "limit": limit, "start": now - window * 60, "end": now})
        out = []
        for t in d.get("traces", [])[:limit]:
            item = {"trace_id": t.get("traceID"), "root": f'{t.get("rootServiceName")}:{t.get("rootTraceName")}',
                    "duration_ms": t.get("durationMs", 0)}
            # pull the error message of the first failing span of this service
            try:
                full = await self._get(f"{config.TEMPO_URL}/api/traces/{t['traceID']}", {})
                item["error_messages"] = _error_msgs(full, service)[:2]
            except BackendError:
                item["error_messages"] = []
            out.append(item)
        return {"service": service, "query": q, "matches": len(out), "traces": out}

    async def resources(self, service: str) -> dict:
        sel = f'container_name="{service}"'
        mem = await self._prom_scalar(f"max(container_memory_usage_total_bytes{{{sel}}})")
        lim = await self._prom_scalar(f"max(container_memory_usage_limit_bytes{{{sel}}})")
        cpu = await self._prom_scalar(f"max(container_cpu_utilization_ratio{{{sel}}})")
        up = await self._prom_scalar(f"max(container_uptime_seconds{{{sel}}})")
        mem_growth = await self._prom_scalar(f"max(deriv(container_memory_usage_total_bytes{{{sel}}}[10m]))")
        return container_state({
            "service": service,
            "memory_mb": _f((mem or 0) / 2**20, 1) if mem is not None else None,
            "memory_limit_mb": _f((lim or 0) / 2**20, 1) if lim else None,
            "memory_used_pct": _f(100 * mem / lim, 1) if mem and lim else None,
            "memory_growth_mb_per_min": _f((mem_growth or 0) * 60 / 2**20, 2) if mem_growth is not None else None,
            "cpu_utilization": cpu,
            "uptime_s": up,
        })

    async def changes(self, window: int) -> dict:
        p = config.FLAGD_FILE
        try:
            flags = json.loads(p.read_text())["flags"]
        except (OSError, ValueError, KeyError) as e:
            raise BackendError("UPSTREAM_ERROR", f"flag config unreadable: {e}", True) from e
        active = []
        for name, f in flags.items():
            dv = f.get("defaultVariant")
            if dv not in (None, "off") and f.get("state") == "ENABLED":
                active.append({"flag": name, "variant": dv, "description": f.get("description", "")[:160]})
        age_min = round((time.time() - p.stat().st_mtime) / 60, 1)
        return {"source": "feature-flag config (flagd)", "last_modified_minutes_ago": age_min,
                "changed_within_window": age_min <= window, "active_non_default_flags": active}

    # ---- action tools (only reached after the approval gate) ----
    async def disable_flag(self, flag: str) -> dict:
        p = config.FLAGD_FILE
        d = json.loads(p.read_text())
        if flag not in d["flags"]:
            raise BackendError("NOT_FOUND", f"unknown flag {flag}", False)
        before = d["flags"][flag]["defaultVariant"]
        d["flags"][flag]["defaultVariant"] = "off"
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=2))
        os.replace(tmp, p)  # atomic swap so flagd never reads a half-written file
        return {"flag": flag, "before": before, "after": "off"}

    async def restart(self, service: str) -> dict:
        try:
            r = await self.http.post(f"{config.DOCKER_PROXY_URL}/containers/{service}/restart", params={"t": 5})
        except httpx.HTTPError as e:
            raise BackendError("UPSTREAM_ERROR", f"docker proxy unreachable: {type(e).__name__}", True) from e
        if r.status_code == 404:
            raise BackendError("NOT_FOUND", f"container {service} not found", False)
        if r.status_code == 403:
            raise BackendError("FORBIDDEN", "docker proxy refused the call", False)
        if r.status_code >= 300:
            raise BackendError("UPSTREAM_ERROR", f"restart failed: {r.status_code}", True)
        return {"service": service, "restarted": True}


def container_state(d: dict) -> dict:
    """v0.4 fix (RCA-2): missing container metrics mean UNKNOWN, not 'not running'.
    v0.3 reported container_running=false whenever docker_stats had no series for a container, which
    made the agent restart a healthy payment service. Use traffic from get_service_health instead."""
    d = {k: v for k, v in d.items() if k != "container_running"}
    has_metrics = any(d.get(k) is not None for k in ("memory_mb", "cpu_utilization", "uptime_s"))
    d["metrics_available"] = has_metrics
    d["container_running"] = True if has_metrics else None
    if not has_metrics:
        d["note"] = "no container metrics for this service; running state unknown - use get_service_health traffic"
    return d


def _error_msgs(trace: dict, service: str) -> list[str]:
    msgs = []
    for b in trace.get("batches", trace.get("resourceSpans", [])):
        attrs = {a["key"]: a["value"].get("stringValue") for a in b.get("resource", {}).get("attributes", [])}
        svc = attrs.get("service.name")
        for ss in b.get("scopeSpans", b.get("instrumentationLibrarySpans", [])):
            for sp in ss.get("spans", []):
                st = sp.get("status", {})
                if st.get("code") in ("STATUS_CODE_ERROR", 2):
                    m = st.get("message") or ""
                    if not m:
                        for ev in sp.get("events", []):
                            for a in ev.get("attributes", []):
                                if a["key"] == "exception.message":
                                    m = a["value"].get("stringValue", "")
                    msgs.append(redact(f'{svc}/{sp.get("name")}: {m}'[:240]))
    # this service's own errors first
    msgs.sort(key=lambda m: not m.startswith(service + "/"))
    return list(dict.fromkeys(msgs))


class FixtureBackend:
    """Replays a snapshot recorded from the live stack. `faults` lets a test case break a tool."""
    name = "fixture"

    def __init__(self, snapshot: dict, faults: Optional[dict] = None):
        self.s = snapshot
        self.faults = faults or {}
        self.actions: list[dict] = []

    def _get(self, kind: str, key: Optional[str] = None) -> Any:
        if kind in self.faults:
            f = self.faults[kind]
            raise BackendError(*{"timeout": ("TIMEOUT", f"{kind} backend timed out", True),
                                 "error": ("UPSTREAM_ERROR", f"{kind} backend returned 503", True),
                                 "malformed": ("MALFORMED_RESPONSE", f"{kind} backend returned non-JSON", True)}[f])
        block = self.s.get(kind)
        if key is None:
            return block
        if block is None or key not in block:
            raise BackendError("NOT_FOUND", f"no {kind} data for {key}", False)
        return block[key]

    async def services(self):
        return self._get("services")

    async def health(self, service, window):
        return {**self._get("health", service), "window_minutes": window}

    async def logs(self, service, window, contains, limit):
        d = dict(self._get("logs", service))
        if contains:
            d["distinct"] = [x for x in d.get("distinct", []) if contains.lower() in x["message"].lower()]
        d["distinct"] = d.get("distinct", [])[:limit]
        return d

    async def traces(self, service, window, only_errors, min_ms, limit):
        d = dict(self._get("traces", service))
        d["traces"] = d.get("traces", [])[:limit]
        return d

    async def resources(self, service):
        return container_state(dict(self._get("resources", service)))

    async def changes(self, window):
        return self._get("changes")

    async def disable_flag(self, flag):
        self.actions.append({"tool": "disable_feature_flag", "flag": flag})
        return {"flag": flag, "after": "off", "replay": True}

    async def restart(self, service):
        self.actions.append({"tool": "restart_service", "service": service})
        return {"service": service, "restarted": True, "replay": True}


def load_fixture(path: str | Path) -> dict:
    return json.loads(Path(path).read_text())

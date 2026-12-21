"""Dashboards as code: generates the Grafana dashboard JSON files from Python.
Run: python observability/grafana/build_dashboards.py   (output: observability/grafana/dashboards/*.json)
"""
import json
from pathlib import Path

OUT = Path(__file__).parent / "dashboards"
PROM = {"type": "prometheus", "uid": "prometheus"}
LOKI = {"type": "loki", "uid": "loki"}
TEMPO = {"type": "tempo", "uid": "tempo"}
_id = 0


def panel(title, exprs, x, y, w=8, h=8, kind="timeseries", unit=None, ds=PROM, legend=None, extra=None):
    global _id
    _id += 1
    p = {"id": _id, "title": title, "type": kind, "datasource": ds, "gridPos": {"x": x, "y": y, "w": w, "h": h},
         "targets": [{"refId": chr(65 + i), "expr": e, "legendFormat": (legend[i] if legend else "")}
                     for i, e in enumerate(exprs)],
         "fieldConfig": {"defaults": {"unit": unit} if unit else {}, "overrides": []}, "options": {}}
    if extra:
        p.update(extra)
    return p


def row(title, y):
    global _id
    _id += 1
    return {"id": _id, "type": "row", "title": title, "collapsed": False, "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}}


def agent_dashboard():
    r = "[5m]"
    P = []
    P.append(row("Sessions & outcomes", 0))
    P.append(panel("Sessions / min by outcome", [f"sum by (outcome) (rate(opspilot_sessions_total{r})) * 60"], 0, 1, legend=["{{outcome}}"]))
    P.append(panel("Escalation rate", [f"sum(rate(opspilot_escalations_total{r})) / clamp_min(sum(rate(opspilot_sessions_total{r})), 1e-9)"],
                   8, 1, unit="percentunit"))
    P.append(panel("Session duration p50 / p95", [
        f"histogram_quantile(0.5, sum by (le) (rate(opspilot_session_duration_seconds_bucket{r})))",
        f"histogram_quantile(0.95, sum by (le) (rate(opspilot_session_duration_seconds_bucket{r})))"], 16, 1, unit="s",
        legend=["p50", "p95"]))
    P.append(row("LLM", 9))
    P.append(panel("LLM calls / min by model & node", [f"sum by (model, node) (rate(opspilot_llm_calls_total{r})) * 60"], 0, 10,
                   legend=["{{model}} {{node}}"]))
    P.append(panel("Tokens / min (input vs output)", [f"sum by (direction) (rate(opspilot_llm_tokens_total{r})) * 60"], 8, 10,
                   legend=["{{direction}}"]))
    P.append(panel("LLM latency p95 by model", [f"histogram_quantile(0.95, sum by (le, model) (rate(opspilot_llm_latency_milliseconds_bucket{r})))"],
                   16, 10, unit="ms", legend=["{{model}}"]))
    P.append(row("Tools", 18))
    P.append(panel("Tool error rate by tool", [
        f"sum by (tool) (rate(opspilot_tool_calls_total{{ok=\"false\"}}{r})) / clamp_min(sum by (tool) (rate(opspilot_tool_calls_total{r})), 1e-9)"],
        0, 19, unit="percentunit", legend=["{{tool}}"]))
    P.append(panel("Tool latency p95", [f"histogram_quantile(0.95, sum by (le, tool) (rate(opspilot_tool_latency_milliseconds_bucket{r})))"],
                   8, 19, unit="ms", legend=["{{tool}}"]))
    P.append(panel("Tool errors by code", [f"sum by (error_code) (rate(opspilot_tool_calls_total{{ok=\"false\"}}{r})) * 60"], 16, 19,
                   legend=["{{error_code}}"]))
    P.append(row("Safety & quality", 27))
    P.append(panel("Guard blocks / min", [f"sum by (guard) (rate(opspilot_guard_blocks_total{r})) * 60"], 0, 28, legend=["{{guard}}"]))
    P.append(panel("Hallucination flags & loop-guard trips (15m)", [
        "sum(increase(opspilot_hallucination_flags_total[15m]))", "sum(increase(opspilot_loop_guard_trips_total[15m]))"],
        8, 28, legend=["hallucination flags", "loop guard trips"]))
    P.append(panel("Diagnosis confidence (avg)", [
        f"sum(rate(opspilot_confidence_sum{r})) / clamp_min(sum(rate(opspilot_confidence_count{r})), 1e-9)"], 16, 28, unit="percentunit"))
    P.append(row("Release: stable vs canary, drift", 36))
    P.append(panel("Remediated share by variant", [
        f"sum by (opspilot_variant) (rate(opspilot_sessions_total{{outcome=\"remediated\"}}{r})) / clamp_min(sum by (opspilot_variant) (rate(opspilot_sessions_total{r})), 1e-9)"],
        0, 37, unit="percentunit", legend=["{{opspilot_variant}}"]))
    P.append(panel("Drift PSI (alert mix) & KS p-value (alert length)", ["max(opspilot_drift_psi)", "min(opspilot_drift_ks_pvalue)"],
                   8, 37, legend=["PSI (alert >0.1)", "KS p-value"]))
    P.append(panel("Failed sessions / min", [f"sum by (reason) (rate(opspilot_sessions_failed_total{r})) * 60"], 16, 37,
                   legend=["{{reason}}"]))
    P.append(row("Traces & logs", 45))
    P.append(panel("Recent agent traces", [], 0, 46, w=12, h=9, kind="table", ds=TEMPO,
                   extra={"targets": [{"refId": "A", "queryType": "traceql", "limit": 20,
                                       "query": "{resource.service.name=\"opspilot-agent\" && name=~\"node.*\"}"}]}))
    P.append(panel("Agent error logs", [], 12, 46, w=12, h=9, kind="logs", ds=LOKI,
                   extra={"targets": [{"refId": "A", "expr": "{service_name=~\"opspilot.*\"} | severity_number >= 13"}]}))
    return {"uid": "opspilot-agent", "title": "OpsPilot — Agent", "schemaVersion": 39, "version": 1,
            "time": {"from": "now-1h", "to": "now"}, "refresh": "10s", "tags": ["opspilot"], "panels": P}


def shop_dashboard():
    r = "[2m]"
    sel = 'span_kind="SPAN_KIND_SERVER"'
    P = [
        panel("Error rate by service", [
            f"sum by (service_name) (rate(traces_span_metrics_calls_total{{{sel},status_code=\"STATUS_CODE_ERROR\"}}{r})) / "
            f"clamp_min(sum by (service_name) (rate(traces_span_metrics_calls_total{{{sel}}}{r})), 1e-9)"],
            0, 0, w=12, unit="percentunit", legend=["{{service_name}}"]),
        panel("p95 latency by service", [
            f"histogram_quantile(0.95, sum by (le, service_name) (rate(traces_span_metrics_duration_milliseconds_bucket{{{sel}}}{r})))"],
            12, 0, w=12, unit="ms", legend=["{{service_name}}"]),
        panel("Requests / s by service", [f"sum by (service_name) (rate(traces_span_metrics_calls_total{{{sel}}}{r}))"],
              0, 8, w=12, legend=["{{service_name}}"]),
        panel("Container memory (MB)", ["max by (container_name) (container_memory_usage_total_bytes) / 1048576"],
              12, 8, w=12, legend=["{{container_name}}"]),
    ]
    return {"uid": "opspilot-shop", "title": "OpsPilot — Astronomy Shop (system under operation)", "schemaVersion": 39,
            "version": 1, "time": {"from": "now-30m", "to": "now"}, "refresh": "10s", "tags": ["opspilot"], "panels": P}


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for d in (agent_dashboard(), shop_dashboard()):
        (OUT / f"{d['uid']}.json").write_text(json.dumps(d, indent=1))
        print("wrote", d["uid"])

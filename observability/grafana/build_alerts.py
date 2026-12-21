"""Alert rules as code -> observability/grafana/provisioning/alerting/rules.yml (Grafana unified alerting).
Agent-health alerts follow lecture 10 thresholds; the shop alerts route to the agent via webhook so a
real fault in the shop automatically opens an OpsPilot incident."""
import yaml
from pathlib import Path

R = "[5m]"
RULES = [
    # (uid, title, expr, op, threshold, for, severity, team, summary)
    ("agent-tool-errors", "OpsPilot tool error rate > 10%",
     f'sum(rate(opspilot_tool_calls_total{{ok="false"}}{R})) / clamp_min(sum(rate(opspilot_tool_calls_total{R})), 1e-9)',
     "gt", 0.10, "1m", "warning", "agent", "More than 10% of tool calls are failing (backend down or tool broken)."),
    ("agent-escalation-rate", "OpsPilot escalation rate > 30%",
     f"sum(rate(opspilot_escalations_total{R})) / clamp_min(sum(rate(opspilot_sessions_total{R})), 1e-9)",
     "gt", 0.30, "2m", "warning", "agent", "The agent is handing off too many incidents to humans."),
    ("agent-llm-latency", "OpsPilot LLM p95 latency > 8s",
     f"histogram_quantile(0.95, sum by (le) (rate(opspilot_llm_latency_milliseconds_bucket{R})))",
     "gt", 8000, "2m", "warning", "agent", "LLM provider latency degraded (lecture 10: >50% latency spike)."),
    ("agent-guard-blocks", "OpsPilot guard blocks spike",
     "sum(increase(opspilot_guard_blocks_total[10m]))", "gt", 3, "0s", "critical", "agent",
     "Several prompt-injection / ungrounded-action blocks in 10 minutes: possible attack."),
    ("agent-hallucination", "OpsPilot hallucination flags > 5% of sessions",
     "sum(increase(opspilot_hallucination_flags_total[15m])) / clamp_min(sum(increase(opspilot_sessions_total[15m])), 1)",
     "gt", 0.05, "1m", "warning", "agent", "Diagnoses citing unobserved flags/sources (lecture 10: >5%)."),
    ("agent-loop-guard", "OpsPilot retry loops > 3 in 10m",
     "sum(increase(opspilot_loop_guard_trips_total[10m]))", "gt", 3, "0s", "warning", "agent",
     "The agent repeated identical tool calls (lecture 10: retry loops > 3)."),
    ("agent-drift", "OpsPilot input drift (PSI > 0.1)",
     "max(opspilot_drift_psi)", "gt", 0.1, "0s", "warning", "agent",
     "Alert mix shifted versus the reference window (lecture 10: PSI > 0.1)."),
    ("shop-checkout-errors", "Shop: checkout error rate > 5%",
     'sum(rate(traces_span_metrics_calls_total{service_name="checkout",span_kind="SPAN_KIND_SERVER",status_code="STATUS_CODE_ERROR"}[2m])) / '
     'clamp_min(sum(rate(traces_span_metrics_calls_total{service_name="checkout",span_kind="SPAN_KIND_SERVER"}[2m])), 1e-9)',
     "gt", 0.05, "1m", "critical", "shop", "checkout PlaceOrder error rate above 5%"),
    ("shop-any-service-errors", "Shop: service error rate > 20%",
     'max by (service_name) (sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER",status_code="STATUS_CODE_ERROR",service_name!~"flagd|load-generator"}[2m])) / '
     'clamp_min(sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER",service_name!~"flagd|load-generator"}[2m])), 1e-9))',
     "gt", 0.20, "1m", "critical", "shop", "a shop service error rate is above 20%"),
]


def rule(uid, title, expr, op, thr, for_, sev, team, summary):
    return {"uid": uid, "title": title, "condition": "C", "for": for_, "noDataState": "OK", "execErrState": "OK",
            "labels": {"severity": sev, "team": team},
            "annotations": {"summary": summary},
            "data": [
                {"refId": "A", "relativeTimeRange": {"from": 900, "to": 0}, "datasourceUid": "prometheus",
                 "model": {"refId": "A", "expr": expr, "instant": True}},
                {"refId": "C", "datasourceUid": "__expr__",
                 "model": {"refId": "C", "type": "threshold", "expression": "A",
                           "conditions": [{"evaluator": {"type": op, "params": [thr]}}]}}]}


def build():
    groups = [{"orgId": 1, "name": team, "folder": "OpsPilot", "interval": "30s",
               "rules": [rule(*r) for r in RULES if r[7] == team]} for team in ("agent", "shop")]
    alerting = {
        "apiVersion": 1,
        "groups": groups,
        "contactPoints": [{"orgId": 1, "name": "opspilot-agent-webhook", "receivers": [
            {"uid": "opspilot-webhook", "type": "webhook",
             "settings": {"url": "http://agent:8000/api/alerts/grafana", "httpMethod": "POST"}}]},
            {"orgId": 1, "name": "agent-health-log", "receivers": [
                {"uid": "agent-health-webhook", "type": "webhook",
                 "settings": {"url": "http://agent:8000/api/alerts/agent-health", "httpMethod": "POST"}}]}],
        "policies": [{"orgId": 1, "receiver": "agent-health-log", "group_by": ["alertname"],
                      "group_wait": "10s", "group_interval": "1m", "repeat_interval": "30m",
                      "routes": [{"receiver": "opspilot-agent-webhook", "object_matchers": [["team", "=", "shop"]],
                                  "group_wait": "10s", "repeat_interval": "15m"}]}],
    }
    out = Path(__file__).parent / "provisioning/alerting/alerting.yml"
    out.write_text(yaml.safe_dump(alerting, sort_keys=False, width=200))
    print("wrote", out, len(RULES), "rules")


if __name__ == "__main__":
    build()

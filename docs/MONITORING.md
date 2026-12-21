# Monitoring in production (C10)

Reference stack from lecture 10: **OpenTelemetry → Collector → Tempo (traces) / Loki (logs) /
Prometheus (metrics) → Grafana**. Everything starts with `docker compose up -d`.

| what | where |
|---|---|
| Grafana (anonymous admin) | http://localhost:3000 → folder *OpsPilot* |
| dashboards (as code) | `observability/grafana/build_dashboards.py` → `observability/grafana/dashboards/*.json` |
| alert rules + contact points (as code) | `observability/grafana/build_alerts.py` → `provisioning/alerting/alerting.yml` |
| collector config (PII redaction) | `observability/otel-collector/otelcol-opspilot.yml` |

## Instrumentation (spans per node, tool and LLM call)
- `node <name>` span for every LangGraph node (guard_input, triage, investigator, tools, remediator,
  safety_gate, approval, execute, report) with session id and variant (`opspilot/agents/graph.py::_node`).
- `tool <name>` span for every tool call: tool kind, ok, attempts, error code (`tools/core.py`).
- `chat <model>` span for every LLM call: `gen_ai.request.model`, `gen_ai.usage.input_tokens/output_tokens`,
  latency, `prompt.version`, node (`llm.py`). `service.version` / `opspilot.version` on every resource.
- Metrics: `opspilot_llm_tokens_total`, `opspilot_llm_latency_milliseconds`, `opspilot_tool_calls_total`,
  `opspilot_tool_latency_milliseconds`, `opspilot_sessions_total{outcome,variant}`, `opspilot_escalations_total`,
  `opspilot_guard_blocks_total`, `opspilot_loop_guard_trips_total`, `opspilot_hallucination_flags_total`,
  `opspilot_confidence`, `opspilot_drift_psi`, `opspilot_drift_ks_pvalue`.
- Logs: Python logging bridged to OTLP → Loki, linked to traces by `trace_id`.

## Alerts (9 rules)
Agent health (lecture 10 thresholds): tool error rate > 10%, escalation rate > 30%, LLM p95 > 8 s, guard
blocks spike, hallucination flags > 5% of sessions, retry loops > 3, input drift PSI > 0.1.
Shop: checkout error rate > 5%, any service error rate > 20% → these route to the agent's webhook
(`/api/alerts/grafana`) and **open an incident automatically**.
The traffic simulator injects tool faults, prompt injections and an input-distribution shift, so the agent
alerts fire during the demo (screenshots in `docs/screenshots/`).

## Drift test
`opspilot/drift.py`: **PSI** on the incident-kind mix (categorical, alert at 0.1) and **KS** two-sample test on
alert length (continuous). The simulator shifts its traffic after 60% of sessions (latency/memory incidents,
longer alerts) and exports both statistics as gauges every 10 sessions.

## Shadow / canary rollout
`opspilot/agents/release.yaml`: `canary_percent` routes a deterministic hash share of new sessions to the
`canary` variant; `shadow` runs a candidate on the same input with actions disabled (logged only).
Dashboards split every metric by `opspilot_variant`.

## Failing traces → evals
`python evals/export_failing_traces.py --tempo http://localhost:3200` pulls traces whose `node report` span ended
in ERROR (escalated, hallucination flag, unparseable output) plus 👎-rated sessions into `evals/candidates/`;
after a human labels the expected outcome, `--promote` appends them to `evals/cases.jsonl`.

## PII
Redacted twice: in the tool layer before the model sees data (`backends.redact`, `guards.redact_pii`) and in
the collector for anything exported (`transform/redact_pii`, on top of the demo's own card/email redaction).

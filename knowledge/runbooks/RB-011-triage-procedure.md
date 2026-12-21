# RB-011 Standard triage procedure
1. Scope: get_service_health on the alerted service. Note error rate, p95, failing operations and failing outbound calls (which point to a downstream culprit).
2. Changes: get_recent_changes. Most incidents follow a change. A change is only the root cause if it explains the observed symptoms on the right service.
3. Evidence: error logs or traces on the suspected culprit; resource usage for memory/CPU problems.
4. Decide: root cause service + mechanism + confidence. Cite evidence (tool results and runbook ids).
5. Act with the least risky reversible fix first (disable a flag) before irreversible ones (restart).
6. Verify, then write the incident summary.

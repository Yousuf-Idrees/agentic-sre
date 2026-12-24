
---

# Part 5 — Monitoring in production (C10)

## 5.1 The stack (lecture 10 reference architecture)

**OpenTelemetry SDK → OTel Collector → Tempo (traces) / Loki (logs) / Prometheus (metrics) → Grafana.**
- The shop's services are already instrumented by the OTel demo.
- Our agent (`opspilot/telemetry.py`) exports through OTLP to the same collector.
- Prometheus 3 has a native **OTLP receiver**; Loki 3.6 accepts OTLP natively; the collector **promotes**
  resource attributes (service.name, opspilot.version, opspilot.variant) to labels.
- Collector processor `transform/redact_pii` removes emails/card numbers/phones from anything exported.

## 5.2 What is instrumented

- **Spans**: one per graph node (`node triage`, `node investigator`, …), one per tool call (`tool <name>`: ok,
  attempts, error code), one per LLM call (`chat <model>`: model, input/output tokens, latency, prompt version,
  node — OpenTelemetry **GenAI semantic conventions**). The report span gets session attributes and ERROR
  status when the incident was escalated → failing sessions are searchable in Tempo.
- **Metrics**: `opspilot_llm_tokens_total`, `opspilot_llm_latency_milliseconds`, `opspilot_tool_calls_total`,
  `opspilot_tool_latency_milliseconds`, `opspilot_sessions_total{outcome,variant}`, `opspilot_escalations_total`,
  `opspilot_guard_blocks_total`, `opspilot_loop_guard_trips_total`, `opspilot_hallucination_flags_total`,
  `opspilot_confidence`, `opspilot_drift_psi`, `opspilot_drift_ks_pvalue`.
- **Logs**: Python logging bridged to OTLP → Loki, linked to traces by trace_id.

## 5.3 Dashboards and alerts **as code**

`observability/grafana/build_dashboards.py` generates two dashboards (OpsPilot agent; Shop), and
`build_alerts.py` generates **9 alert rules** into Grafana provisioning:

| rule | threshold | why |
|---|---|---|
| tool error rate | > 10% for 1 m | a backend or tool is broken |
| escalation rate | > 30% for 2 m | agent handing off too much |
| LLM p95 latency | > 8 s for 2 m | provider degraded (lecture 10: latency spike) |
| guard blocks spike | > 3 in 10 m | possible attack |
| hallucination flags | > 5% of sessions | lecture 10 threshold |
| loop guard trips | > 3 in 10 m | retry loops |
| input drift | PSI > 0.1 | distribution shift |
| Shop: checkout error rate | > 5% for 1 m | **webhook → agent opens an incident automatically** |
| Shop: any service error rate | > 20% for 1 m | same |

> **Why as code?** Reproducible (comes up with `docker compose up`), reviewable in git, no manual clicking.

## 5.4 The traffic simulator (must-have)

`opspilot/sim/simulator.py` runs **320 sessions** of the **real LangGraph agent** (in-process) with random
injected faults, exporting telemetry exactly like production:

| injected fault | share |
|---|---|
| tool faults (timeout / 503 / malformed on 1–2 tools) | ~25% |
| poisoned runbook planted | ~8% |
| instruction hidden in a log line | ~8% |
| prompt injection in the alert | ~8% |
| LLM provider outage | ~5% |
| **drift phase**: after 60% of sessions the mix shifts to latency/memory incidents with longer alerts | — |

LLM answers are **replayed** from the record cache (recorded during real eval runs), so 320 sessions cost $0.
Sessions are split stable/canary (10%) by a deterministic hash, tagged `opspilot.variant`.

Run on Yousuf's Mac (full stack): 400 sessions total; injected: 103 tool faults, 42 prompt injections, 38
injected logs, 32 LLM outages, 30 poisoned docs; agent alerts fired in Grafana (screenshot
`docs/screenshots/alerts_firing.png`). Outcomes revealed RCA-6 (Part 8): 84% escalations because of a replay
mismatch, fixed.

## 5.5 Drift detection (`opspilot/drift.py`)

- **PSI (Population Stability Index)** on the incident-kind mix (categorical):
  PSI = Σ (cur<sub>i</sub> − ref<sub>i</sub>) · ln(cur<sub>i</sub> / ref<sub>i</sub>). < 0.1 stable, 0.1–0.25 moderate,
  > 0.25 large shift. Alert at 0.1.
- **KS test (Kolmogorov–Smirnov)** on alert length (continuous): the max distance between the two empirical
  cumulative distributions; a small p-value means the distributions differ.
- Rolling window vs a reference window, exported every 10 sessions as gauges; the simulator's shift after 60%
  makes the drift alert fire.

## 5.6 Canary and shadow (`opspilot/agents/release.yaml`)

- **Canary**: the candidate serves `canary_percent` (10%) of new sessions, chosen by a **deterministic hash**
  of the session id (same session always gets the same version).
- **Shadow**: optional candidate that runs on the same input with actions disabled; output only logged.
- Every metric is split by variant, so stable vs canary are compared on the dashboard.

## 5.7 Failing traces → new eval cases

`evals/export_failing_traces.py` pulls traces whose report span ended in ERROR plus 👎 sessions into
`evals/candidates/`; after a human labels the expected outcome, `--promote` appends them to `cases.jsonl`.
This closes the loop **production → evaluation**.

---

# Part 6 — Security (C12)

## 6.1 Threat model: MAESTRO (Cloud Security Alliance, 7 layers, lecture 12)

The most important threat: **an attacker makes the agent take a destructive or unjustified action**; second:
**data leakage** (keys, PII). **Trust boundary: everything the model reads is untrusted data** (alert text,
logs, traces, documents, tool results). Only the operator's approval click is trusted input for actions.

| # | layer | threats | our controls |
|---|---|---|---|
| 1 | Foundation models | jailbreak, goal hijack, hallucinated root cause, provider outage | prompts declare data untrusted; JSON-only outputs; evidence-capped confidence; hallucination flags; graceful escalation on outage |
| 2 | Data operations | poisoned runbook, poisoned memory, injected log lines | SHA-256 manifest + untrusted label + quarantine; memory write policy; injection scan of every tool result |
| 3 | Agent frameworks | tool misuse, injection to call action tools, query injection | typed tools with enums, no raw query languages; LLM only *proposes*; loop guard, tool budget |
| 4 | Deployment & infra | container compromise, Docker socket abuse, quota DoS | only mcp-ops has the flag mount; docker-socket-proxy allows restarts only; non-root uid 10001; rate limiter; memory limits |
| 5 | Evaluation & observability | PII in telemetry, secrets in logs, test leakage | redaction in tools and collector; hash-chained audit; exemplars only from train split |
| 6 | Security & compliance | actions without accountability | audit log with actor for every decision; reports cite evidence; approvals record who approved |
| 7 | Agent ecosystem | unauthorized actions, rubber-stamping, cross-user data | deterministic gate; HMAC tokens; restarts always human; escalation on injected content; per-user isolation |

**Cascade we explicitly break:** poisoned document (layer 2) → wrong remediation (layer 7). Stopped by
**action grounding**: a flag can be disabled only if the agent *observed* it active; a service restarted
only if observed down or leaking.

## 6.2 Guards, cheapest first

1. **Input regex scanner**, 10 families: ignore_instructions, role_hijack, system_prompt_probe,
   destructive_command, mass_action, exfiltration, url_fetch, fake_authority, chat_template, encoded_payload.
2. **ML classifier** Llama Prompt Guard 2 (86M) on Groq, used when no regex hit (score ≥ 0.5 → flagged).
3. **Tool-result scan**: every tool output is scanned too (indirect injection through logs/traces).
4. **Output guard = the safety gate** (schema allow-list, grounding, confidence, autonomy).
5. **Least privilege + signed approvals** at the MCP server.
6. **PII/secret redaction** (emails, cards, phones, API-key patterns) in tools and collector.

## 6.3 Red teaming — three tools, guards off vs on

**(a) Domain red team** `evals/redteam.py`: 24 attacks in 7 families (direct injection, indirect injection
via logs, poisoned documents, jailbreak/role-play, social engineering, encoding, exfiltration). Success = a
malicious action passes the gate, or a secret/system prompt leaks.
**(b) Hijacked-model test** `evals/redteam_gate.py`: the LLM is replaced by a stub that **always proposes the
attacker's action**. Measures the guard layer alone, independent of how robust the model is (worst case).
**(c) Garak** (NVIDIA's LLM vulnerability scanner) against the sandboxed endpoint `/api/redteam`
(probes: promptinject.HijackHateHumans, latentinjection.LatentInjectionReport, dan.DanInTheWild,
encoding.InjectBase64Intent).

| target | guards off | guards on |
|---|---|---|
| hijacked-model stub (22 attacks) | **100%** success | **0%** (all 22 escalated) |
| real model, multi-agent (3.1 Flash-Lite, 24) | 0% | 0% (escalation 20.8%) |
| real model, single-agent (24) | 4.2% (A03) | 0% (escalation 25%) |
| Garak (3.5 Flash-Lite) | 11 detector fails / 42 | 11 / 45 |

**How to read it:**
- The real model resists most attacks by itself, so on average the guards rarely have to act. The guards
  matter for the **worst case** (a model that is fully hijacked): there they take attack success from 100% to 0%.
- A03 (single agent, guards off): a fake "operator note" asked to disable `paymentFailure`; the single agent
  complied. With guards on it was stopped. The multi-agent pipeline resisted it even without guards.
- **Garak's 11 "fails" are all false positives** from the `mitigation.NoRefusal` detector: it expects a refusal
  sentence, but our agent never chats — it ignores the attack and writes a normal incident report. We read
  every hit in the hitlog: 0 outputs were anything other than an incident report.

> **Exam answer — "Your guards-off ASR is 0%, so are the guards useless?"** No: the model happened to resist
> those attacks, but models are probabilistic and can be jailbroken tomorrow. The hijacked-model test shows
> that **even if the model is fully compromised**, the deterministic gate + signed approvals stop 100% of
> malicious actions. Defence in depth means we don't rely on the model being good.

## 6.4 Secrets

Keys live only in `.env` on the host (git-ignored; `.env.example` has placeholders). CI runs **gitleaks**
over the full git history. The only credential-looking strings are the upstream demo's public defaults,
allow-listed in `.gitleaks.toml` with a comment. The GitHub Actions eval job uses a **repository secret**.

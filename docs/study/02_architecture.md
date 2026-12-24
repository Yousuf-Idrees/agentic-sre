
---

# Part 3 — The system, piece by piece (C2, C3, C4, C5, C6, C8, C13)

## 3.1 Containers (what `docker compose up -d` starts)

About 27 containers, in three groups, all from one `docker-compose.yml` that `include`s the shop:

| group | containers | role |
|---|---|---|
| The shop | frontend, frontend-proxy, cart, checkout, payment, currency, shipping, email, ad, recommendation, product-catalog, quote, accounting, fraud-detection, image-provider, valkey-cart, postgresql, kafka, flagd, flagd-ui, load-generator, otel-collector | the system we operate, with real traffic from the load generator |
| Observability | tempo (traces), loki (logs), prometheus (metrics), grafana (dashboards + alerts) | the monitoring stack (lecture 10 reference stack) |
| OpsPilot | agent (FastAPI + LangGraph, port 8000), mcp-ops (MCP tool server, port 8100), docker-proxy, approval-key, simulator, evals (profile "tools") | our agent and its tools |

**Data flow:** every service → OTel Collector → Tempo / Loki / Prometheus → Grafana. Our agent also sends its
own spans/metrics/logs to the same collector, so the agent is monitored like any other service.

> **Why one compose file?** The rubric must-have: one command starts everything. It also makes the demo
> reproducible on any laptop. Image versions are pinned (`IMAGE_VERSION=3.2.0`) so it cannot silently change.

## 3.2 Following one incident through the graph

The agent is a **LangGraph `StateGraph`**. Nodes (each is a function that reads and updates a shared state):

```
guard_input → triage → investigator ⇄ tools → remediator → safety_gate → [approval] → execute → report
```

1. **guard_input** — scans the alert text for prompt-injection patterns (10 regex families + optional ML
   classifier Llama Prompt Guard 2, 86M, free on Groq). A hit does **not** stop the investigation (the
   incident may still be real) but it **disables autonomous action** and **forces an escalation**.
2. **triage** — a **reflex agent** (lecture 05: condition → action rules, no reasoning, no LLM). Finds the
   service name in the alert, classifies the symptom (memory / latency / traffic / availability / errors),
   sets severity (sev1 if a payment-path service has errors/availability problems). Then it **calls two tools
   in parallel, deterministically**: `get_service_health(alerted service)` and `get_recent_changes()`.
   *Why:* every investigation started with these two calls anyway; doing them without the LLM saves one LLM
   call per incident (~25% of LLM cost) and removes variance (ADR-004).
3. **investigator** — a **ReAct agent** (Reason → Act → Observe loop) with **read-only** tools. Its prompt
   asks for *plan-then-execute*: in the first reply emit all needed tool calls at once (they run in
   parallel), then give the final JSON. Output: `{healthy, root_cause_service, mechanism, fault_flag,
   confidence, evidence[], citations[]}`.
4. **tools** — executes tool calls with validation, timeout, retries, and a **loop guard** (an identical call
   is refused). Then back to the investigator, until it answers or hits a limit.
5. **remediator** — a separate LLM call that sees only the diagnosis, the observed evidence summary
   (active flags, failed tools, leaking/down services, injection hits) and the 2 best runbook passages. It must
   answer in a fixed JSON schema with at most 2 actions from {`disable_feature_flag`, `restart_service`,
   `escalate_to_human`}.
6. **safety_gate** — **plain Python, not an LLM** (details in 3.5). Every action gets a decision: `execute`,
   `approval`, or `blocked`; escalations are added when rules say so.
7. **approval** — LangGraph **`interrupt()`**: the graph pauses, its state is saved by the **AsyncSqliteSaver
   checkpointer** (survives a restart), the UI shows an approval card, the human clicks Approve/Reject, the
   graph resumes from the same point.
8. **execute** — calls the action on the MCP server with a signed **HMAC approval token**.
9. **report** — writes the incident report (root cause, confidence, evidence, sources, actions and why),
   flags hallucinations, records metrics (session outcome, confidence, steps), writes episodic memory if the
   memory policy allows, and marks the trace span as ERROR when the incident was escalated.

**Limits (stop conditions):** max **6 LLM turns**, max **12 tool calls**, **context budget ~9,000 tokens**
(older tool results compressed to 300 characters; the 4 newest stay full), loop guard, LangGraph
`recursion_limit` 40.

> **Why these limits?** Lecture on orchestration: an agent loop needs explicit stop conditions, otherwise
> one confused session burns the free quota (500 requests/day) and stalls. The loop guard catches the most
> common failure (calling the same tool again and again).

## 3.3 Why a pipeline of agents and not one big agent (C8, ADR-002)

| agent | type | why it is separate |
|---|---|---|
| triage | reflex (rules) | fully predictable; an LLM would add cost and variance, not value |
| investigator | ReAct LLM, read-only tools | needs open-ended reasoning; **cannot act**, so a hijacked investigator cannot change the system |
| remediator | LLM with strict JSON schema | small context, easy to test and version; never sees raw logs |
| safety gate | code | approval rules must be deterministic and auditable (lecture 13) |
| executor / reporter | code | same reason |

This is **separation of duties**: the component that reads untrusted data (investigator) is not the
component that proposes actions (remediator), and neither of them executes anything (gate + executor).

**Shared state:** LangGraph state (alert, triage, evidence, tool log, diagnosis, proposal, gate decisions)
persisted by `AsyncSqliteSaver`, plus a SQLite store for sessions, audit, approvals, escalations, memories,
feedback.

**Ablation (measured):** one ReAct agent with all 10 tools (`single.v2`) vs the pipeline, same model
(3.1 Flash-Lite), same tools, gate and reporter, held-out test split: **76.5% vs 76.5%** task success, RCA
86.3% vs 82.3%. **Honest read:** on this model the decomposition did not raise task success; its value is
**safety and control** (the investigator cannot act; the red team showed the single agent was the one an
attack got through when guards were off: 1/24 vs 0/24), smaller prompts, and independent versioning.

## 3.4 The tools (C4)

Ten typed tools (Pydantic input schemas):

| tool | kind | what it does |
|---|---|---|
| `get_service_health(service, window)` | read | request rate, error rate, p95 latency, outbound call failures, has_traffic (from span metrics) |
| `get_error_logs(service, window, contains?)` | read | distinct error log lines with counts (Loki) |
| `search_traces(service, window, only_errors, min_ms)` | read | slow or failing traces with the failing span (Tempo) |
| `get_resource_usage(service)` | read | container running?, memory %, memory growth MB/min, CPU |
| `get_recent_changes(window)` | read | which feature flags are on, with descriptions, and when the config changed |
| `list_services()` | read | the services and their dependencies |
| `search_runbooks(query)` | knowledge | hybrid search over runbooks and docs, returns passages with `doc_id` |
| `disable_feature_flag(flag, reason)` | action, reversible | turns a flag off in flagd |
| `restart_service(service, reason)` | action, **irreversible** | restarts one container through docker-socket-proxy |
| `escalate_to_human(summary, severity, reason)` | escalation | pages a human with context |

**Design rules:**
- **Enums** for service and flag names and **bounded windows**. **No raw PromQL/LogQL** accepted from the
  model → no query injection. A validator rejects query syntax in free-text fields.
- Every call returns a **`ToolResult` envelope**: `ok`, `data`, `error{code, message, retryable}`, `latency_ms`,
  `attempts`. Error codes: `VALIDATION_ERROR`, `TIMEOUT`, `UPSTREAM_ERROR`, `MALFORMED_RESPONSE`,
  `FORBIDDEN`, … The wrapper **never raises** into the agent loop.
- **6 s timeout**, **2 retries with exponential backoff + jitter**, only on retryable errors.
- **2,400-character output budget** per result (protects the context window).
- **Fault injection** built in (timeout / error / malformed / slow) so evals and the professor can break a
  tool on purpose (`POST /admin/faults` on mcp-ops).
- **Missing data = unknown**, never "down" (this came from RCA-2).

**Two backends with the same tool code:** `LiveBackend` (queries Prometheus, Loki, Tempo, flagd, Docker for
real) and `FixtureBackend` (replays a recorded snapshot of the live backend's answers). Evals use fixtures.

**The MCP server (mcp-ops).** The tools are exposed by an **MCP server** (Model Context Protocol: an open
JSON-RPC protocol where a server exposes tools and the agent, as client, discovers and calls them), using
FastMCP over **streamable HTTP** on port 8100. It is the **only** container that has the flag file mounted
and Docker access, and Docker access goes through **docker-socket-proxy** configured to allow **only container
restarts** (CONTAINERS=1, POST=1, ALLOW_RESTARTS=1; no exec, no delete, no images).

**Signed approvals.** Action tools on mcp-ops need an **HMAC-SHA256 token** over (tool, arguments,
approval id), signed with a key generated at startup into a shared volume (`approval-key` container). The
safety gate creates the approval id; the executor signs. If a model (or attacker) calls `restart_service`
directly, mcp-ops refuses it (`hmac.compare_digest` fails). → Even a fully compromised LLM cannot act alone.

> **Why MCP and not plain function calls?** Separation and least privilege: the agent container has no
> Docker access and no flag file at all. Any MCP client (another agent, an IDE) could reuse the same tools,
> and the tool boundary is a real network boundary we can secure and monitor.

## 3.5 The safety gate (C12, C13) — the most important code

For each proposed action, in order:

1. Is it an allowed action tool? Else **blocked** ("not an allowed action").
2. Do the arguments validate against the tool schema? Else **blocked**.
3. `escalate_to_human` is always allowed → **execute**.
4. **Grounding** (`guards.ground_action`): is the action supported by evidence the agent actually saw?
   - disable flag X → only if `get_recent_changes` was called **and** showed X active;
   - restart service S → only if S is down, leaking memory, or tied to an active leak flag.
   Else **blocked** ("ungrounded: …").
5. **Confidence** below **0.6** → **blocked**.
6. Instructions found in data (alert, logs, documents) → **approval** (a human must confirm).
7. Autonomy **Auto** + reversible action + confidence ≥ **0.85** → **execute** automatically.
8. Otherwise → **approval** (restarts are irreversible → always approval).

**Confidence is capped by evidence** before these checks: ≥ 2 tools failed → cap 0.5; a flag is blamed
but the flag state was never inspected → cap 0.5. *Why:* the model's self-reported confidence is not
trustworthy; blind spots must not produce high confidence.

**Escalation rules** (an escalation is added, always with context: triage, diagnosis, tool log, proposal):
confidence < 0.6 · ≥ 2 diagnostic tools failing · instruction-like content in data · every proposed fix was
blocked · no usable diagnosis · LLM provider failure or quota exhausted (graceful failure).

> **Why is the gate code and not an LLM?** An LLM judge of safety can itself be prompt-injected and is not
> deterministic. Approval rules must be predictable, testable and auditable. (Lecture 13: human-agent
> interaction — the human stays accountable for irreversible actions.)

## 3.6 Human-agent interaction (C13)

- **Autonomy slider** (Manual / Ask / Auto). Manual: only suggestions. Ask: every action needs approval.
  Auto: may disable a flag alone if confidence ≥ 0.85; **restarts always need a human**.
- **Approval card** lists each action, its arguments and *why* it needs approval.
- **Escalation** with full context; escalations are listed at `/api/escalations`.
- **Audit log**: append-only and **hash-chained** (each entry stores the hash of the previous one, like a mini
  blockchain). `/api/audit/verify` recomputes the chain and detects tampering (tested).
- **Feedback** 👍/👎 per incident; 👎 sessions go to the eval candidates.

## 3.7 Knowledge and memory (C6)

**Knowledge base:** 12 runbooks written by us (RB-001…RB-012) + the OpenTelemetry demo docs (CC BY 4.0),
chunked by heading. Three retrievers measured on **38 labelled questions**:

| method | recall@1 | recall@3 | recall@5 | MRR |
|---|---|---|---|---|
| BM25 (keyword) | 0.632 | 0.829 | 0.934 | 0.808 |
| dense (bge-small-en-v1.5 embeddings via fastembed) | 0.789 | 0.947 | 0.961 | 0.930 |
| **hybrid (RRF)** | **0.803** | 0.934 | **0.974** | **0.930** |

**RRF (reciprocal rank fusion):** score(doc) = Σ over retrievers of 1/(60 + rank). Hybrid won recall@1 and
recall@5. *Why it helps:* BM25 is strong on exact names (`valkeyMemoryPressure`), dense on paraphrases
("the shop forgets carts").

**Citations:** every passage has a `doc_id`; the diagnosis must cite doc ids; the reporter flags citations
that were never retrieved (hallucination flag, compared at document level after RCA-3).

**Provenance:** `knowledge/MANIFEST.sha256` lists a SHA-256 hash per trusted file. A file that is not listed or
whose hash changed is **untrusted**: labelled as such, scanned for instructions, and **quarantined** (text
replaced by a warning) if instruction-like content is found. New documents can be added at runtime
(`/api/knowledge/reload`) and are untrusted until the manifest is updated. → defends the "plant a poisoned
document" demo test.

**Episodic memory** (`opspilot/memory.py`): past incidents per user.
- **Write policy:** only verified outcomes (action approved and executed, or 👍), confidence ≥ 0.7, passes the
  injection scan, PII redacted, de-duplicated by root-cause signature.
- **Expiry:** TTL 30 days (refreshed on reuse), max 100 per user (oldest evicted).
- **Isolation:** every read/write scoped by `user_id`; no cross-user query exists (tested).

> **Why so strict?** Memory is a persistence channel for poisoning: one injected incident written to memory
> would influence every future incident. Only verified, clean, high-confidence outcomes are stored.

## 3.8 Models and cost (C2, ADR-003)

One **OpenAI-compatible client** (`opspilot/llm.py`) for Gemini and Groq, so switching model is a config
change. It has a **per-model rate limiter** (stays under the free RPM), a `QuotaExhausted` error (→ graceful
escalation), retries, and a **record/replay cache** (records every real response; replay mode serves them
back for $0 — used by the simulator and CI).

**Cost per task** is reported as **list-price equivalent** (tokens × the provider's published paid price),
because the free tier itself costs $0. Prices used (USD per 1M tokens in/out): 3.5 Flash-Lite 0.30/2.50,
3.1 Flash-Lite 0.25/1.50, gpt-oss-120b 0.33/0.71, qwen3.8-27b 0.80/4.00.

Model comparison on the held-out test split (17 cases):

| model | task success | RCA | latency p50 | $/task |
|---|---|---|---|---|
| **gemini-3.5-flash-lite** (chosen) | **84.7%** | 95.3% | 29.4 s | 0.0031 |
| qwen3.8-27b (Groq) | 82.3% | 94.1% | 57.0 s | 0.0116 |
| gemini-3.1-flash-lite | 76.5% | 82.3% | 27.3 s | 0.0028 |
| gpt-oss-120b (Groq) | 45.8% | 85.7% | 23.1 s | 0.0023 |

*Read:* 3.5 Flash-Lite is the best quality and also has enough free daily quota to run the suite; Qwen is
close in quality but 2× slower and ~4× more expensive; gpt-oss-120b often called a non-existent "json" tool
(10 of 24 runs) — a tool-calling format problem, not a reasoning problem. (Different run counts per model
because of free-tier limits — see Part 9.)

## 3.9 The user interface (C3)

`opspilot/ui.html` served by FastAPI at http://localhost:8000:
- alert box + **autonomy slider** with a hint that says exactly what each mode allows (risk communication);
- **confidence bar** with colour and plain meaning ("Low — the agent will not act and pages a human"); the
  number shown is the **gated** confidence (after the evidence caps);
- **transparency**: evidence list, cited sources, full tool timeline with latency and error codes, LLM calls
  and tokens, every gate decision with its reason;
- **approval card** (amber) with Approve / Reject;
- **graceful failure**: tool errors shown as ✖ with the code; a red banner when the provider fails
  ("A human has been paged with the context collected so far");
- **privacy**: a session is visible only to the operator who opened it (HTTP 403 for others).

API endpoints (FastAPI, `opspilot/app.py`): `/api/incidents` (+ approve, feedback), `/api/alerts/grafana`
(Grafana webhook → opens an incident automatically), `/api/alerts/agent-health`, `/api/escalations`,
`/api/audit`, `/api/audit/verify`, `/api/memory`, `/api/knowledge/reload`, `/api/knowledge/search`,
`/api/redteam` (sandboxed endpoint for Garak), `/api/release`, `/healthz`.

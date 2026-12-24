# Study guide for the written exam — OpsPilot in plain words

Read this top to bottom once, then use the Q&A section at the end to test yourself. Numbers come from

**Full version:** `docs/study/OpsPilot_Study_Book.pdf` (everything from zero to the end, with written-exam practice).
`docs/RESULTS.md` (regenerate it with `python evals/make_report.py`). Learn the numbers you'll quote.

---

## 1. The project in 60 seconds

**Problem.** When an online shop breaks at night, an on-call engineer must find *what* broke and *why*
across many services and fix it safely. That is slow and stressful.

**What we built.** OpsPilot, an AI agent that gets an alert, investigates a **real running system** (the
OpenTelemetry Astronomy Shop: ~15 microservices), finds the root cause, proposes a fix with evidence,
sources and a confidence score, and only executes the fix after a **safety gate** and (when needed) a
**human approval**.

**How we break the shop on purpose.** The shop ships with *fault flags* (e.g. `paymentFailure` makes
50% of card charges fail). We turn them on, or stop a container, so we always know the true answer —
that is what makes our evaluation trustworthy.

---

## 2. The pieces (follow one incident)

1. **Alert** arrives (pasted in the UI, or automatically from a Grafana alert webhook).
2. **guard_input** scans the alert for prompt-injection patterns (regex + optional Llama Prompt Guard 2).
3. **triage** — a *reflex agent* (rules, no LLM): finds the service name and symptom type, sets severity,
   and fetches the first two signals in parallel: health of the alerted service + recent flag changes.
4. **investigator** — a *ReAct agent* (LLM): reads that evidence, then calls more read-only tools
   (other services' health, error logs, traces, memory/CPU, runbook search) and outputs a JSON diagnosis:
   root-cause service, mechanism, flag, confidence, evidence, citations.
5. **remediator** — an LLM that only sees the diagnosis + evidence + 2 runbook passages and outputs a
   JSON plan with at most 2 actions (`disable_feature_flag`, `restart_service`, `escalate_to_human`).
6. **safety gate** — plain code, not an LLM. For each action: is it allowed (schema)? is it *grounded* in
   evidence the agent actually saw? is confidence ≥ 0.6? was there injected content? what autonomy mode?
   → `execute`, `approval`, or `blocked`; and it adds an escalation when rules say so.
7. **approval** — LangGraph `interrupt()`: the graph pauses, state is saved in SQLite, the human clicks
   Approve/Reject in the UI, the graph resumes.
8. **execute** — calls the action on the **MCP server** with a signed approval token.
9. **report** — writes the incident summary, records metrics, flags hallucinations, writes memory.

**Where tools run.** A separate container, **mcp-ops**, is an MCP server (streamable HTTP). It is the only
thing that can touch the shop (flag file + Docker restarts through a proxy that allows only restarts).

---

## 3. Criterion by criterion — what we did and why

**C1 Use case.** Baselines: (a) a fixed deterministic workflow with no LLM (`evals/baseline_workflow.py`),
scored with the same scorer; (b) a human using only Grafana (manual timing). *Why an agent:* the fixed
workflow fails when there is no flag to blame (crashed service), when a flag is a red herring, when several
faults happen at once, when tools fail, and on vague / non-English / adversarial alerts. Five key scenario
families with numeric targets are in `docs/USE_CASE.md`.

**C2 Design.** Architecture + 5 ADRs in `docs/adr/`. Models compared on *our* held-out evals for quality,
latency and cost per task (list-price equivalent, since free tiers cost $0). One OpenAI-compatible client
for Gemini and Groq, so switching models is config.

**C3 UX.** Autonomy slider (Manual / Ask / Auto), confidence bar with plain meaning, evidence + sources +
tool timeline, approval card, red banner on failure ("a human has been paged"), 👍/👎 feedback, sessions
private per operator. Tested with 5+ real users (protocol in `docs/UX.md`).

**C4 Tools.** 10 typed tools with Pydantic schemas (enums for service/flag names, bounded windows, no raw
PromQL/LogQL → no query injection). Every call returns a `ToolResult` envelope with a structured error code
and a `retryable` bit; 6 s timeout; 2 retries with exponential backoff + jitter on retryable errors;
2,400-character output budget. Exposed by an MCP server.

**C5 Orchestration.** Pattern = pipeline of specialised agents; investigator = ReAct with
*plan-then-execute* style parallel calls. Limits: max 6 LLM turns, max 12 tool calls, **loop guard** (an
identical call is refused), **context budget** of ~9k tokens (old tool results are compressed),
LangGraph `recursion_limit` 40. Tool selection = standard (few tools, clear names/descriptions), and the
first two calls are made deterministically because every investigation starts that way (saves 1 LLM call).

**C6 Memory.** Knowledge = runbooks + OTel demo docs, chunked by heading. We *measured* three retrievers on
38 labelled questions: BM25, dense (bge-small), hybrid (RRF). Hybrid won recall@1 and recall@5 → chosen.
Every passage has a `doc_id` that the diagnosis must cite. Episodic memory: written only for verified
outcomes with confidence ≥ 0.7 that pass the injection scan; de-duplicated by root-cause signature; TTL 30
days; max 100 per user; always scoped by user id.

**C7 Learning.** Dynamic few-shot exemplars (lecture 07): compact traces of successful *train-split* runs,
the 2 most similar (BM25 on the alert) are added to the investigator prompt. Measured before/after on the
held-out test split. Exemplars never come from test cases (that would leak answers and cap C9).

**C8 Multi-agent.** Why these agents: triage is predictable (no LLM needed), investigation needs
open-ended reasoning, remediation needs a strict schema, and approval rules must be deterministic code.
Ablation: a single ReAct agent with all tools vs the multi-agent pipeline, same model/tools/gate.
Shared persistent state: LangGraph state + `AsyncSqliteSaver` checkpointer (a paused session survives a
restart) + SQLite store.

**C9 Validation.** 58 structured cases: state (recorded fixture + injected tool faults / poisoned doc /
injected log), conversation (alert), expected tool calls with parameters, expected diagnosis. 34% edge or
adversarial; 30% held-out test split. Metrics: tool recall, tool precision, parameter accuracy, RCA
accuracy, forbidden actions, escalation correctness, hallucination rate, consistency across 5 runs.
Fuzz tests: 500 random tool calls never raise; noisy/Arabic/garbage alerts in the case set. LLM judge vs
human labels with Cohen's kappa. CI runs unit + fuzz tests and an eval gate that fails the build below
thresholds (`evals/thresholds.yaml`).

*Why fixtures:* we recorded every tool's real output from the live shop under each fault (19 scenarios).
Evals replay them with the **same tool code** → real data, but deterministic, fast, CI-friendly, and any
number is reproducible without the stack.

**C10 Monitoring.** OTel spans per graph node, per tool call and per LLM call (model, tokens, latency,
prompt version) → Collector → Tempo / Loki / Prometheus → Grafana. Dashboards and 9 alert rules are
generated from Python (as code). Traffic simulator: 320 sessions with injected faults (tool faults,
injections, poisoned docs, LLM outages) and a traffic shift after 60% → drift test (PSI on incident mix,
KS on alert length) exported as metrics with an alert at PSI > 0.1. Canary by deterministic hash split,
shadow mode in `release.yaml`. Failing traces (Tempo, error status) + 👎 sessions exported to eval
candidates. PII redacted in the tool layer and again in the collector.

**C11 Improvement.** Root-cause analyses of real eval failures (`docs/IMPROVEMENT.md`), each with a fix:
prompt v1 → v2 (root-cause attribution rule; "missing metrics ≠ down"; never name an unseen flag),
tool fix (container state "unknown" instead of "not running"), scorer fix. Before/after evals. One online
experiment: Thompson-sampling bandit (and A/B) between v1 and v2.

**C12 Security.** MAESTRO threat model, 7 layers (`docs/SECURITY.md`). Red teaming: our 24-attack domain
suite + Garak probes; attack success rate with guards off vs on. Guards: input scan, action grounding,
schema allow-list, confidence thresholds, injection → no autonomous action + escalation, document
provenance (SHA-256 manifest, untrusted labelling, quarantine), least-privilege MCP server,
docker-socket-proxy, non-root containers, per-user memory isolation.

**C13 Human-agent.** Every irreversible action (restart) always needs approval; flag-off needs approval
unless Auto mode and confidence ≥ 0.85. Escalation thresholds: confidence < 0.6, ≥ 2 tools failing,
instructions found in data, fix outside allowed actions, blocked proposal — always with context (triage,
diagnosis, tool log, proposal). Audit log is append-only and hash-chained (`/api/audit/verify` detects
tampering — tested).

---

## 4. Key concepts from the lectures you should be able to define

- **ReAct** — loop of reason → act (tool) → observe → repeat. **Plan-and-execute** — plan the steps first,
  execute them (we ask for all calls in one parallel turn).
- **Reflex agent** — if-condition-then-action rules, no reasoning (our triage).
- **Tool recall / precision / parameter accuracy** (L09) — did it call all expected tools / avoid
  unnecessary ones / pass the right arguments.
- **Cohen's kappa** — agreement corrected for chance: κ = (pₒ − pₑ) / (1 − pₑ). ≥ 0.6 = substantial.
- **PSI** — Σ (cur − ref) · ln(cur/ref) over categories; > 0.1 = shift. **KS test** — max distance between
  two cumulative distributions; small p-value = different distributions.
- **Shadow** — new version runs on the same inputs, outputs not shown. **Canary** — new version serves a
  small % of real traffic. **Thompson sampling** — sample each arm's Beta posterior, route to the max.
- **MAESTRO** — CSA's 7-layer threat model for agentic AI: foundation models, data operations, agent
  frameworks, deployment/infra, evaluation/observability, security/compliance, agent ecosystem.
- **Direct vs indirect prompt injection** — instruction typed by the user vs hidden in data the agent reads
  (logs, documents). We defend both; indirect is the dangerous one for an ops agent.
- **MCP** — open JSON-RPC protocol: a server exposes tools, the client (agent) discovers and calls them.
- **RRF (reciprocal rank fusion)** — score = Σ 1/(60 + rank) across retrievers.

---

## 5. Likely exam questions (with short answers)

1. *Why is this an agent and not a workflow?* Inputs vary (vague, multi-fault, adversarial alerts), the
   next tool depends on what the last one showed, and the fixed workflow measurably fails those cases
   (RESULTS §C1). But the *decision to act* is deterministic code (the gate) — agentic reasoning, policy control.
2. *How do you know the true root cause?* We inject it (fault flag / stopped container) and record the
   telemetry; ground truth is known by construction.
3. *Aren't fixtures fake data?* No: every fixture is the output of our real tools against the real shop
   while the fault was active. Replay makes evals deterministic and reproducible.
4. *What stops the agent from restarting everything if someone injects an instruction?* The LLM never
   executes actions; the gate requires schema-valid, evidence-grounded actions; injected content disables
   autonomous execution and forces escalation; restarts always need a human; mcp-ops refuses unsigned actions.
5. *What happens if a tool breaks?* Structured error, retries, then the investigator continues with
   other evidence; confidence is capped at 0.5 when ≥ 2 tools fail; the gate escalates.
6. *How is confidence computed?* Model's self-reported confidence, then capped by evidence rules (failed
   tools, flag blamed without checking flags). Thresholds: < 0.6 escalate, ≥ 0.85 allows auto flag-off.
7. *Why hybrid retrieval?* Measured: best recall@1 and recall@5 on 38 labelled queries; BM25 is good at
   exact flag names, dense at paraphrases.
8. *How do you prevent memory poisoning?* Only verified outcomes, confidence ≥ 0.7, injection scan before
   writing, per-user scope, TTL.
9. *Why multi-agent?* Separation of duties (investigator can't act), small focused prompts, deterministic
   gate; validated with the single-vs-multi ablation (RESULTS §C8).
10. *How do you detect drift?* PSI on the incident-kind mix and KS on alert length, rolling vs a reference
    window, exported to Prometheus with a Grafana alert at PSI > 0.1.
11. *How does CI block regressions?* The eval-gate job runs the held-out split and `evals/gate.py` exits 1
    if task success / recall / RCA fall below thresholds or any forbidden action appears.
12. *Why did v2 improve on v1?* RCA showed the agent blamed the symptom service (payment) instead of the
    misconfigured one (checkout), and treated missing metrics as "down". v2 adds an attribution rule and
    "unknown ≠ down"; the tool now reports unknown. Before/after in RESULTS §C11.
13. *How do you keep test cases out of prompts?* Exemplars only from the train split; prompts describe
    principles, not case answers; the judge sees reference answers but the agent never does.
14. *What's the cost per incident?* About 3.2 LLM calls (≈7.5k tokens, ≈$0.003 list price) on Gemini 3.5 Flash-Lite — see RESULTS
    for the list-price equivalent; we pay $0 on the free tier.
15. *What would you do next in production?* Real paging integration, rollback tool, RBAC for operators,
    tail-based sampling, fine-tune a small model on approved traces (parametric learning, lecture 07).

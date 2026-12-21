# ADR-002 — Pipeline of specialised agents with a policy gate, not one big agent

**Status:** accepted (validated by the single-vs-multi ablation in docs/RESULTS.md) · **Criteria:** C2, C5, C8

**Decision.** `guard_input → triage (reflex agent, rules) → investigator (ReAct LLM, read-only tools)
→ remediator (planner LLM, structured output) → safety gate (policy code) → human approval
(LangGraph interrupt) → executor → reporter`.

**Why this split (agent count justified).**
- *Triage* is a reflex agent (lecture 05): parsing the alert and fetching the first two signals is
  fully predictable — an LLM would add cost and variance, not value.
- *Investigator* needs open-ended reasoning over noisy telemetry → ReAct with read-only tools only.
  Separating it from actions means a hijacked investigator cannot change the system.
- *Remediator* sees only the diagnosis + evidence + runbook passages and must answer in a fixed JSON
  schema → small context, easy to test, easy to version.
- *Safety gate* is deliberately NOT an LLM: approval rules must be deterministic and auditable
  (lecture 13). Same reason the executor is code.
- Shared state = LangGraph state persisted by an `AsyncSqliteSaver` checkpointer (survives restarts
  while waiting for approval) + SQLite store (audit, approvals, escalations, memory).

**Alternative considered.** One ReAct agent with all 10 tools (`variant=single`). Kept as an ablation
with the *same* tools, gate, executor and reporter, so the measured difference isolates the decomposition.

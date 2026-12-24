
---

# Part 10 — Lecture by lecture: the course's terms and where they are in OpsPilot

The 13 lectures (Canvas → Agentic AI → Lectures) follow the book *Building Applications with AI Agents*. The
exam asks about **our project in the course's language**, so for each lecture: the key terms from the slides,
where each appears in OpsPilot, and what we deliberately did **not** use (and why).

## L01 — Introduction to agents
- **Agency is a spectrum; key test:** does the system make real decisions or follow a static script? → Our
  triage and gate are scripts **on purpose**; the investigator is the agentic part.
- **Choosing script / deterministic workflow / RAG / agent** by: input variability, reasoning complexity,
  performance/compliance constraints, maintenance burden. Plain code when outputs are predictable or the domain
  is regulated; workflows for finite branches with approval checkpoints; RAG for Q&A only (it "does not decide
  follow-up actions"); agents for high variability, complex reasoning, **parallel orchestration (the slide's own
  example: SOC agents querying many APIs and telemetry)**. → Our SRE use case is that example; we measured it
  against a workflow (Part 2).
- **Principles:** modularity, continuous learning, **resilience (retry, fallback)**, future-proofing with **open
  standards** (→ MCP, OpenAI-compatible client, OpenTelemetry).
- **Frameworks:** LangGraph "best for robust flow control and cyclic workflows, directed graphs, native async"
  → why we chose LangGraph over AutoGen (multi-agent dialogue) or CrewAI (prototyping).

## L02 — Designing agent systems
- **Scoping:** not too narrow, not too broad, a **bounded workflow** → we bounded to: diagnose + 3 actions
  (flag off, restart, escalate) on one system.
- **Evaluation from day one:** "An untested agent is an untrusted agent"; tool precision, parameter accuracy,
  task success.
- **Core components:** foundation model, tools, memory (+ orchestration).
- **Model selection:** large vs small, open vs proprietary, "always compare models on your specific task for
  price-to-performance" → our 4-model comparison on our own held-out split (C2).
- **Trade-offs:** speed vs accuracy (we accept 28 s for accuracy because incidents are high-stakes), scalability,
  **reliability** (fault tolerance, robustness to adversarial conditions), cost.
- **Single vs multi-agent:** multi gives specialisation, parallelism, resilience; costs coordination, tokens,
  complexity. → ablation (C8). **Iterative design / MVP**, phased deployment → canary.

## L03 — UX design
- **Modalities:** text, GUI, voice, video. GUI "ideal for workflow orchestration, dashboards"; text gives
  traceability. → We use a **GUI** (structured incident card, timeline) + Grafana.
- **Autonomy slider:** Manual / Ask (assisted) / Agent (autonomous). Principles: expose degrees, seamless
  transitions, predictable behaviour, **risk communication** → our slider + hint text.
- **Communicating confidence:** explicit numbers, **visual meters/colour**, behavioural (suggest vs recommend);
  avoid being "confidently wrong" → confidence bar + caps.
- **Failing gracefully:** acknowledge, next steps or escalate, preserve state, empathetic language → red banner,
  ✖ error codes, checkpointed state.
- **Trust:** transparency (why), predictability, resilience, honesty about limits → evidence + sources + gate reasons.
- **Sync vs async; proactive vs intrusive** → incidents can also open automatically from Grafana (proactive), but
  only escalations page a human (avoid alert fatigue). **State** via session ids, persisted in a database.

## L04 — Tool use
- **Tool categories:** local, API-based, plug-in, **MCP**. MCP = "USB-C port for AI", JSON-RPC 2.0, server
  exposes a method catalog, client discovers and calls → mcp-ops.
- **Tool design:** precise names, distinct descriptions, **strict schemas** → Pydantic with enums.
- **Stateful tools risk** ("an agent optimised a DB by dropping half the rows"): **narrow scoping, read vs write
  separation, sanitisation, principle of least power, log every invocation** → our read-only investigator,
  no raw queries, docker-socket-proxy restart-only, audit log.
- **Tool control modes:** auto / required / none / **pinning** → the investigator uses auto; on its last allowed
  turn tools = none (forces a final answer); triage effectively **pins** the first two tools.
- **Handling failures:** schema validation (Pydantic), **smart retries with exponential backoff**, graceful
  fallbacks, observability → ToolResult envelope, 2 retries + jitter, escalation.
- **Not used:** automated tool generation (agent writing its own tools) — too risky for an ops agent.

## L05 — Orchestration
- **Agent archetypes:** reflex, ReAct, planner-executor, query-decomposition, reflection, deep research.
  → **triage = reflex**, **investigator = ReAct** with a **plan-then-execute** first turn, remediator = the
  executor-side planner. Not used: reflection (extra LLM calls on a 500/day quota; the deterministic gate plays the
  "critic" role), deep research (cost/latency).
- **Tool selection:** standard / semantic / hierarchical. → **standard**: only 10 tools with distinct names;
  semantic/hierarchical are for large toolsets (slide: misselection grows with overlap).
- **Tool topologies:** single, **parallel**, chain, **graph**. → parallel calls (triage prefetch + investigator's
  first turn), whole system = LangGraph StateGraph with conditional edges (after_gate → approval or execute).
- **Graph best practices:** sketch topology, **cap depth and branching**, unit-test routers → limits (6 turns, 12
  calls, recursion 40), tests.
- **Context engineering:** assemble system instructions, retrieved snippets, summaries and tool results into a
  **token-efficient window**; prioritise relevance, structured schemas, **summarisation/compression**, rebuild per
  step → CONTEXT_BUDGET 9k tokens, old tool results compressed, remediator gets only diagnosis + 2 passages.

## L06 — Knowledge and memory
- **Knowledge** (facts pulled in: runbooks/docs) vs **memory** (agent's own history: past incidents).
- **Rolling context window** (FIFO, loses info) → we compress instead of dropping.
- **BM25 full-text search** (inverted index, exact terms) vs **semantic search with embeddings** → measured both
  and **hybrid**. **RAG pipeline:** chunk → index → retrieve → generate → chunking by heading, cited doc ids.
- **Semantic experience memory** (inputs matched to past interactions) → our episodic memory (recalled by service
  and symptom).
- **Not used:** GraphRAG/knowledge graphs (our corpus is small; dependencies come from `list_services`), long-context
  stuffing (cost, precision), self-notes.

## L07 — Learning
- **Non-parametric** (no weight change: exemplars, Reflexion, ExpeL) vs **parametric** (SFT, DPO, RLVR fine-tuning).
- **Fixed vs dynamic few-shot:** dynamic = retrieve the most relevant examples at runtime → our C7 (BM25 over the
  train-split bank), before/after 76.5% → 80.4%.
- **Reflexion** (self-critique stored for next run) and **ExpeL** (add/edit/remove/agree rules) → not used;
  closest is our human-reviewed RCA loop that edits prompt rules (v1 → v2).
- **"Start non-parametric; fine-tune only when stable and you have thousands of examples"** → why we didn't
  fine-tune (290 runs; listed as future work: SFT on approved traces for tool-call precision).

## L08 — From one agent to many
- **How many agents?** task difficulty, number of tools (degrades ~16+), environment, latency. "Start simple."
  **Parsimony:** add the minimum number of agents → 2 LLM agents + rule-based parts.
- **Coordination:** democratic / **manager** / hierarchical → ours is closest to a **fixed pipeline under a manager**
  (the LangGraph graph decides the order; no agent negotiates).
- **Actor-critic:** actor proposes, critic scores, loop until approved → our **remediator = actor, safety gate =
  deterministic critic** (no loop: blocked → escalate to a human instead of retrying).
- **Communication:** local vs distributed; **A2A** protocol (agent cards, JSON-RPC); message brokers (Kafka, Redis
  Streams, NATS) → our agents share in-process LangGraph state; the tool boundary is distributed (MCP over HTTP).
- **State and persistence:** relational / vector / object / stateful frameworks → SQLite (relational) + LangGraph
  checkpointer (stateful framework, auto-recovery, like Temporal's "resume from the last step").

## L09 — Validation and measurement
- **Hero scenarios** → our S0–S5 with numeric targets. **Living specification:** the eval set is the contract.
- **Eval case structure:** input state + conversation + expected outcome (the slide's cracked-mug refund example)
  → exactly our case format. Scaling sets: mine production logs → failing-trace export.
- **Component evaluation:** tools (unit tests, mocks/simulators for dependencies → fixtures), **planning (tool
  recall, tool precision, parameter accuracy, consistency across runs)**, memory (integrity, isolation tests),
  learning (generalisation → held-out split).
- **Holistic evaluation:** end-to-end task success.
- **Consistency testing** (non-determinism → 5 runs per case, pass^5), coherence, **hallucination detection**
  (grounding against sources → citation and unobserved-flag checks), **fuzzing** (malformed inputs → 500-call fuzz
  test, garbage/Arabic alerts).
- **Deployment gating:** automated checks block promotion on regression → CI eval gate; rollback → canary.

## L10 — Monitoring in production
- **Reference stack:** OpenTelemetry + Loki + Tempo + Grafana (we added Prometheus for metrics) → exactly ours.
- **"Failures become test cases; successes become golden paths"** → failing-trace export; exemplar bank.
- **Failure decision tree:** meets success criteria (eval > 0.8) → watch trends; reproducible (fails > 80% over
  3–5 runs) → systematic bug (our C030/C035/C036/C040/C043 fail 5/5 → systematic, RCA); variance (KL < 0.2) →
  expected noise; **input drift (PSI > 0.1)** → mitigation.
- **Metric taxonomy:** infra (CPU, latency), workflow (task success, tokens), tool (call success, rate limits),
  quality (hallucination, drift), user (abandonment, ratings) → we have all five layers.
- **Instrument each LangGraph node with an OTel span**; tool node: name, latency, status; LLM node: prompt id,
  tokens, latency → our spans.
- **Alert thresholds from the slide:** hallucination > 5%, **retry loops > 3**, latency spike → our rules.
- **Shadow and canary (1–5%)** → release.yaml (we use 10% because of low traffic). **Regression trace collection**
  from Tempo; **self-healing** (fallback when errors spike) → graceful escalation on provider failure.
- **Drift tests:** KS (continuous), KL (token distributions), PSI (categorical) → we use PSI + KS.
- **Stack comparison** (Grafana, ELK, Phoenix, SigNoz, Langfuse) → we chose Grafana for composability and because
  the shop already emits OTel; Langfuse/Phoenix would trace the LLM but not the shop.

## L11 — Improvement loops
- **Cycle:** observe (feedback pipelines) → validate (experiments) → embed (continuous learning).
- **RCA steps:** workflow tracing, **fault localisation** (prompt vs tool logic), pattern recognition, impact
  assessment → the structure of our RCA-1…6.
- **HITL review:** escalate on ambiguity, high stakes, **self-assessed confidence below a threshold (slide example
  0.7)** → ours escalates below **0.6** and stores memory only at ≥ 0.7. Be ready to justify: 0.6 for "do not act",
  but the irreversible actions always need a human anyway, so the effective human check is stricter than 0.7.
- **Prompt and tool refinement** (clarity, exemplars, decomposition; fix tool logic) → v2 prompt + container_state fix.
- **Prioritisation:** frequency, severity, feasibility → RCA-1 first (10 of 11 failures).
- **Experimentation:** staging, shadow, canary, blue/green, A/B, **Bayesian bandits** (exploration vs exploitation)
  → our Thompson-sampling run. **Automated prompt optimisation** (DSPy, Trace) → not used; manual RCA instead.

## L12 — Protecting agentic systems
- **Unique risks:** goal misalignment, probabilistic reasoning, limited visibility; **human oversight
  vulnerabilities: automation bias, alert fatigue, skill decay** → approval card shows *why*, escalations carry
  context, alerts have thresholds and durations to avoid fatigue.
- **Prompt attacks:** direct injection, **indirect injection**, sensitive-info disclosure, jailbreak (DAN), social
  engineering ("maintenance mode"), **evasion with Base64**, **JSON-based injection disguised as logs/config** →
  each is a family in our 24-attack suite and our regex families (fake_authority includes "maintenance mode";
  encoded_payload; injected log lines).
- **Defences:** input sanitisation (LLM Guard: anonymise PII, ban substrings, risk scores), **instruction
  anchoring**, output filtering, **sandboxing** → regex + Prompt Guard 2, prompts restating "data is untrusted",
  gate, red-team endpoint on fixtures only, containers.
- **Red-teaming frameworks:** DeepTeam, **Garak** ("Nmap for LLMs"), PyRIT → we used Garak.
- **MAESTRO** 7 layers with the slide's mitigations: (2) data ops → **SHA-256 hashing** (our manifest); (4) infra
  → quotas (rate limiter); (5) eval/observability → drift detection, **immutable logs** (hash-chained audit);
  (7) ecosystem → **RBAC**, quorum (our human approval).
- **Provenance and integrity:** SHA-256 fingerprints, **append-only logs / Merkle trees**, revalidate hashes →
  manifest + chained audit. **Secure logging:** PII never in logs → redaction twice.
- **Safeguards:** role management, behaviour constraints (policy check of every decision), isolation, rate limiting,
  **fail-safes: revert to safe state or escalate** → all present. **Chaos engineering:** fault injection, game days
  → our tool fault injection and the simulator's faults.

## L13 — Human-agent collaboration
- **Calibrating autonomy:** act, ask, or defer; **progressive delegation** as trust grows → slider + canary.
- **Human role arc:** executor → reviewer → collaborator → **governor** (sets policy, audits) → today OpsPilot keeps
  the on-call engineer as **reviewer** (Ask mode); the team lead is **governor** (release.yaml, thresholds, audit log).
- **Scopes and risk:** personal / team / functional / org; functional agents touching sensitive systems need **RBAC
  and audit logs** → ours is functional-scope (production ops): audit log yes, RBAC is future work (we have per-user
  isolation, not roles).
- **Shared memory boundaries:** isolation by default, users can see/delete memory → per-user memory, `/api/memory`.
- **Trust lifecycle:** transparency, progressive delegation, **trust repair** (reset/restrict after a mistake) →
  switch to Manual, roll back the canary.
- **Accountability:** decision logs, interaction logs, error logs; NIST AI RMF (govern, map, measure, manage).
- **Escalation design:** thresholds, **contextual handoff (what the agent tried and why it escalated)** → our
  escalation payload.
- **Four principles:** experiment in low-risk first, measure, govern early, scale gradually.

## L14 — Forward Deployed Engineering (extra lecture)
Embedding engineers with the customer to deliver working systems in their environment. Link to our project: we
worked *on a real system's* telemetry and failure modes rather than a toy API, and every claim is reproducible
by the "customer" (the professor) with one command.

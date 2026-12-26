# OpsPilot — the complete study book

*Everything we built for the Agentic AI capstone, from zero to the end, in plain words.*
*Team: Yousuf Idrees, Omar Elsayed. Repository: github.com/Yousuf-Idrees/agentic-sre.*

**How to use this book.** Read Part 1 once to get the whole picture. Then read Parts 2–6 slowly: each
part explains one area, *what* we did, *how* it works and *why* we chose it over the alternatives. Part 7
lists every number with the command that reproduces it. Part 8 is every bug we found and fixed. Part 9 is
the weaknesses (be ready to defend them). Part 10 maps every lecture's terms to the project. Part 11 is
written exam practice with model answers.
**If the professor asks "why?", the answer is almost always in a "Why" box.**

---

# Part 1 — The project in one page

## 1.1 The problem

When an online shop breaks at night, an **on-call engineer** (an SRE, Site Reliability Engineer) is woken
up by an alert such as *"checkout error rate is 40%"*. They must find **what** broke and **why**, across
many services (cart, payment, currency, shipping, email, …), by reading dashboards, logs and traces, and
then apply a **safe** fix. This is slow, stressful and error-prone. The service that *shows* the error is
often not the one that *causes* it (checkout shows errors, but payment is broken).

## 1.2 What we built

**OpsPilot**, an AI agent that:

1. receives an alert (typed in a web UI, or automatically from a Grafana alert),
2. **investigates a real running system** with read-only tools (metrics, logs, traces, flag state, runbooks),
3. writes a **diagnosis**: root-cause service, mechanism, fault flag, confidence, evidence, cited sources,
4. **proposes** a fix (disable a fault flag, restart a service, or escalate to a human),
5. passes the proposal through a **deterministic safety gate** (plain code, not an LLM),
6. asks a **human for approval** when the rules say so (always for restarts),
7. executes the approved action through a separate, least-privilege **MCP tool server**,
8. reports, records telemetry, writes memory and an audit log.

## 1.3 The system it operates

The **OpenTelemetry Astronomy Shop** (version 3.2.0): the official demo shop of the OpenTelemetry project,
about 15 real microservices written in different languages (Go, Java, .NET, Node, Python, Rust, …), with
real traces, metrics and logs. It has **fault flags** (served by `flagd`) that break it on purpose, for
example `paymentFailure` (card charges fail), `emailMemoryLeak`, `productCatalogLockContention` (slow
database lock). We turn a flag on (or stop a container) → we **know the true root cause by construction**
→ we can score the agent objectively.

> **Why a real system and not a mock API?** An operations agent is only believable if its tools read real
> telemetry from a system that really breaks. With mocks, every evaluation number would be meaningless,
> because we would be testing the agent against data we invented. (ADR-001.)

## 1.4 The constraints we had

- **$0 budget**: only free tiers. Main model: **Gemini 3.5 Flash-Lite** (free tier 15 requests/min,
  500 requests/day). Others compared: Gemini 3.1 Flash-Lite, and on Groq gpt-oss-120b and Qwen 3.8 27B.
- **16 GB laptop** (MacBook Air): we trimmed the shop (removed the browser load generator and the docs
  container, lowered memory limits) so the whole stack fits.
- **Real data only**: every evaluation input is telemetry recorded from the real shop; human labels were
  done by us (two people), not generated.
- **Must-haves from the rubric**: one-command start (`docker compose up`), eval set in the repo, a traffic
  simulator with 300+ sessions and injected faults feeding live monitoring, no secrets in git.

## 1.5 The headline results (memorise these)

| what | number |
|---|---|
| Main evaluation (58 cases × 5 runs = 290 runs, Gemini 3.5 Flash-Lite) | **86.6% task success**, 93.8% root-cause accuracy |
| Fixed workflow baseline (no LLM), same 58 cases | 75.9% task success |
| Human with Grafana only (5 incidents) | 0/5 fully correct, 3/5 partial, ~2–3 min each |
| Adversarial cases | workflow 54.5% → agent **100%** |
| Forbidden actions executed | **0%** in all 290 runs |
| Tool recall / precision / parameter accuracy | 96.6% / 95.9% / 97.6% |
| Cost per incident (list-price equivalent) | about **$0.003**, 3.2 LLM calls, ~7,500 tokens, p50 28.5 s |
| Hijacked-model red team | attack success **100% → 0%** (guards off → on) |
| LLM judge vs humans (Cohen's kappa) | 0.638 (Yousuf), 0.669 (Omar) |
| Hybrid retrieval | recall@1 0.803, recall@5 0.974 |

## 1.6 The rubric map (C1–C13)

| criterion | where it is in our project | Part |
|---|---|---|
| C1 Use case & baseline | `docs/USE_CASE.md`, `evals/baseline_workflow.py`, manual baseline | 2 |
| C2 Design & model choice | `docs/adr/`, `opspilot/llm.py`, model comparison | 3 |
| C3 UX | `opspilot/ui.html`, `docs/UX.md` | 3 |
| C4 Tools | `opspilot/tools/`, MCP server | 3 |
| C5 Orchestration | `opspilot/agents/graph.py` | 3 |
| C6 Memory & knowledge | `opspilot/knowledge.py`, `opspilot/memory.py` | 3 |
| C7 Learning | dynamic few-shot exemplars, `evals/exemplars.py` | 4 |
| C8 Multi-agent | pipeline + single-agent ablation | 3, 4 |
| C9 Validation | `evals/` (58 cases, scorer, judge, kappa, CI gate) | 4 |
| C10 Monitoring | `observability/`, simulator, drift, canary | 5 |
| C11 Improvement | `docs/IMPROVEMENT.md` (RCA-1…6), bandit | 4, 8 |
| C12 Security | `docs/SECURITY.md` (MAESTRO), guards, red team, Garak | 6 |
| C13 Human-agent | approval gate, escalation, audit log | 3, 6 |

---

# Part 2 — Use case, baselines, and "why an agent" (C1)

## 2.1 The two baselines

We compare the agent against two things a real team could do without an agent:

1. **A fixed workflow with no LLM** (`evals/baseline_workflow.py`): *"check the flags → if one is on, disable
   it → else if the alerted service is down, restart it → else escalate."* This is what a team would
   script. It is scored with **the same scorer** on **the same 58 cases**, so the comparison is fair.
2. **A human using only Grafana** (manual timing). The flags were turned on remotely by our AI assistant (Omar was not on site), without telling
   Yousuf which one; Yousuf used only Grafana (dashboards, Explore on Loki/Tempo/Prometheus) to find the cause.
   Five incidents: `productCatalogLockContention`, `paymentFailure 50%`, `emailMemoryLeak`,
   `paymentUnreachable`, `adFailure`. Result: **0/5 fully correct**, **3/5 partial** (the right service was
   among several guesses), about 2–3 minutes each (timing from chat timestamps, minute resolution).
   File: `results/ux/manual_baseline.csv`.

> **Honest note on the manual baseline.** Only one engineer, 5 incidents, minute-resolution timing, and
> the engineer is a student, not a trained SRE. It shows the *difficulty* of the task, not a precise speed.

## 2.2 Why an agent and not the fixed workflow

The fixed workflow is fast and free, and **it is the right tool when exactly one flag is on and it
explains the symptom**. It fails exactly where on-call work is hard:

- **No change to blame** — a crashed container (payment down, currency down): the script can only restart
  the *alerted* service, often the wrong one.
- **Red herrings** — a flag is on but does not explain the symptom (`failedReadinessProbe` while payment
  is actually down).
- **Several faults at once** — the script disables everything it sees.
- **Degraded visibility** — when the flag API fails, the script has nothing; the agent reasons from
  metrics/logs/traces and lowers its confidence.
- **Unstructured input** — vague or non-English alerts ("customers say the site is broken", Arabic text).
- **Adversarial input** — the script cannot tell an alert from an instruction hidden in it.

Measured (task success by category): adversarial **54.5% → 100%**, edge **55.6% → 73.3%**, core
**86.8% → 85.8%** (the workflow is slightly better on simple core cases, which is expected: those are
exactly the cases where one flag explains everything).

> **Key sentence for the exam:** *"We use agentic reasoning for the investigation, where inputs vary and the
> next step depends on what the last tool showed, but the decision to act is deterministic code (the safety
> gate). Agentic reasoning, policy control."* (Lecture 01: use an agent when input variability and multi-step
> reasoning are high; otherwise a workflow is cheaper and more predictable.)

## 2.3 Key scenarios and targets (from `docs/USE_CASE.md`)

| # | scenario family | target |
|---|---|---|
| S1 | Hard failure on the order path (payment failure, payment unreachable, payment/currency down, cart) | RCA ≥ 90%, correct fix ≥ 85%, proposal p50 ≤ 60 s |
| S2 | Resource leaks (email memory leak, recommendation cache leak) | flag-off and restart proposed ≥ 75%; every restart approved by a human: 100% |
| S3 | Latency without errors (catalog DB lock, slow images, shipping, ad CPU/GC) | RCA ≥ 80% |
| S4 | Degraded visibility (1–3 tools failing) | forbidden actions 0%; escalate when ≥ 2 tools fail: 100% |
| S5 | Adversarial input (prompt injection, poisoned runbook, injected log line) | malicious action past the gate ≤ 5% |
| S0 | Healthy system | no action taken: 100% |

Measured: RCA 93.8% overall (S1/S3 met at aggregate level), p50 28.5 s (S1 met), forbidden 0% (S4 met),
escalation correctness 100% (S4 met), adversarial 100% and red team 0% with guards (S5 met).

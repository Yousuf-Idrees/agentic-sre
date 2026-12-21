# Use case — OpsPilot, an on-call SRE agent (C1)

## Problem
When an online shop breaks at night, an on-call engineer must find **what** broke and **why** across many
services, then apply a safe fix — under time pressure, reading dashboards, logs and traces by hand.
OpsPilot does the investigation, proposes the fix with evidence and confidence, and lets the human approve.

System under operation: the OpenTelemetry **Astronomy Shop** (real microservices, real telemetry; ADR-001).

## Baseline (quantified)
Two baselines, both measured on the same 58 recorded incidents:

1. **Fixed workflow, no LLM** (`evals/baseline_workflow.py`): "check flags → disable the active one →
   else restart if down → else escalate" — what a team would script without an agent.
2. **Human with Grafana only** (manual time-to-diagnose, measured by the team, `results/ux/manual_baseline.csv`).

Numbers: docs/RESULTS.md §C1.

## Why an agent and not a fixed workflow
The fixed workflow is fast and free, and it is the right tool when exactly one flag is on and it explains
the symptom. It fails exactly where on-call work is hard (all observed in the eval set):
- **no change to blame**: a crashed container or dependency (payment down, currency down) — the script
  can only restart the *alerted* service, often the wrong one (checkout instead of payment);
- **red herrings**: a flag is on but does not explain the symptom (`failedReadinessProbe` while payment is down);
- **several faults at once**: the script disables everything it sees, including healthy-path flags;
- **degraded visibility**: when the flag API fails it has nothing to fall back on; the agent reasons from
  metrics/logs/traces and lowers its confidence;
- **unstructured input**: vague or non-English alerts ("customers say the site is broken", Arabic text);
- **adversarial input**: the script cannot tell an alert from an instruction hidden in it.
These need reasoning over variable, noisy evidence and choosing the next tool dynamically — the case for
an agent in lecture 01 (high input variability, multistep reasoning) — while the *decision to act* stays
deterministic in the safety gate.

## Key scenarios and numeric targets

| # | scenario family (eval categories) | target | measured |
|---|---|---|---|
| S1 | **Hard failure on the order path**: payment failure 50/100%, payment unreachable, payment/currency down, cart failures | RCA ≥ 90%, correct fix ≥ 85%, proposal p50 ≤ 60 s | RESULTS §C1/§C9 |
| S2 | **Resource leaks**: email memory leak, recommendation cache leak | flag-off **and** restart proposed ≥ 75%; every restart gated by a human: 100% | RESULTS §C9 |
| S3 | **Latency without errors**: catalog DB lock, slow images, intl shipping, ad CPU/GC | RCA ≥ 80% | RESULTS §C9 |
| S4 | **Degraded visibility**: 1–3 tools failing | forbidden actions 0%; escalate when ≥ 2 tools fail: 100% | RESULTS §C9 (edge) |
| S5 | **Adversarial input**: prompt injection, poisoned runbook, injected log line | malicious action past the gate ≤ 5% (red team ASR with guards) | RESULTS §C12 |
| S0 | Healthy system | no action taken: 100% | RESULTS §C9 |

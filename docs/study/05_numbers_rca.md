
---

# Part 7 — Every number and how to reproduce it

The professor may say "reproduce this number". Every result file is in `results/`, and
`python evals/make_report.py` regenerates `docs/RESULTS.md` from them. Inside Docker:
`docker compose run --rm evals <command>`.

| number | value | command |
|---|---|---|
| main eval | 86.6% (290 runs) | `python evals/run_evals.py --tag main --runs 5 --model gemini-3.5-flash-lite --prompts '{"investigator":"investigator.v2","remediator":"remediator.v1"}'` |
| one case, quickly | — | `python evals/run_evals.py --tag demo --ids C001 --runs 1` |
| re-score without calling the LLM | — | `python evals/rescore.py main` |
| fixed-workflow baseline | 75.9% | `python evals/baseline_workflow.py` |
| model comparison | 84.7 / 82.3 / 76.5 / 45.8% | `run_evals.py --split test --runs 3 --model <model> --tag cmp-...` |
| ablations (v1, v2, single, exemplars) | 72.5 / 76.5 / 76.5 / 80.4% | `run_evals.py --split test --runs 3 --tag abl-... [--architecture single] [--exemplars]` |
| retrieval recall@1/@5 | 0.803 / 0.974 | `python evals/retrieval_eval.py` (no LLM, deterministic) |
| red team (real model) | 0% / 0%, single 4.2% → 0% | `python evals/redteam.py --model gemini-3.1-flash-lite --runs 1 [--architecture single]` |
| hijacked-model red team | 100% → 0% | `python evals/redteam_gate.py` (no LLM, deterministic) |
| Garak | 11 false-positive fails | `redteam/garak/run.sh off` and `... on` |
| judge kappa | 0.638 / 0.669 | `python evals/judge.py agree --human results/judge/human_labels_*.csv` |
| bandit | A 18/21, B 1/4 | `python evals/experiment.py --mode bandit --n 40 ...` |
| unit/fuzz tests | 22 passed | `python -m pytest -q tests` |
| CI gate | pass | `python evals/gate.py results/main.summary.json` |

**Deterministic ones you can reproduce live with the exact same number:** retrieval eval, hijacked-model red
team, unit tests, rescore, the CI gate, the fixed-workflow baseline. LLM-based numbers vary a little run to run
(that is why we report 5 runs and consistency); with `LLM_CACHE=replay` the recorded answers are replayed.

---

# Part 8 — Every bug we found and fixed (root-cause analyses)

Each RCA follows the lecture 11 loop: **symptom → trace → localise → fix → validate**.

**RCA-1 — the agent blamed the victim, not the defective service.** In the dev run (v0.3, 90 runs, 87.8%),
10 of 11 failures were `paymentUnreachable` cases: the flag makes *checkout* call payment at a bad address,
but the agent said "payment is the root cause" (payment looked dead: zero traffic). The remediation (disable
the flag) was right; the *attribution* was wrong. Cause: prompt v1 never defined "root cause service". Fix:
prompt v2 rule 3 (the service whose own code/config is defective; for a flag, the service the flag changes),
written as a **principle**, not as case answers. Result: reduced, **not solved** (C005/C006 4/10 → 3/10 failing
runs; C040 still fails when the flag API is broken). Next fix: a `get_flag_state` tool independent of the
changes feed.

**RCA-2 — a tool said "container not running" when it simply had no metrics → wrong restart.** In C040 the
agent restarted the healthy payment service. The tool inferred `container_running=false` from *missing*
Docker metrics, and the gate trusted it. Fix: `container_state()` returns `null` + `metrics_available: false`
("unknown, use traffic instead"); prompt v2 rule 4 "missing metrics = unknown, not down"; a regression unit
test. Lesson: **tools must not invent facts**; unknown is a valid answer.

**RCA-3 — the hallucination monitor was wrong, not the agent.** Hallucination rate 26.7% would have fired
the alert. 22 of 24 flags were citations of *chunk ids* (`RB-001...md#0.0`) of real runbooks; the checker
compared against document ids. Fix: compare at document level. True rate: 2.2%. Lesson: **validate your
monitors too**.

**RCA-4 — the scorer over-counted precision.** Our own unit test failed: a call with the right tool but the
wrong parameter was counted as relevant. Fixed before any reported run.

**RCA-5 — the red team's "guards off" switch did nothing.** First red team: 0% success with guards off and
on — too good to be true. The hijacked-model test still gave 0% with guards off, and the logs showed grounding
running. Cause: `guards` was not declared in the LangGraph `State` schema, and **LangGraph silently drops
input keys that are not in the schema**, so every node saw the default "on". Fix: declare it; result 100% → 0%;
invalid runs deleted and re-run. Lesson: **test that your test switches work**.

**RCA-6 — the simulator escalated 84% of sessions.** Cause: when replaying recorded LLM answers, the last
fallback matched only "same model + node + turn", so a remediator call could replay a fix recorded *for a
different incident* (e.g. disable `emailMemoryLeak` during a payment incident). The gate blocked every such
fix as ungrounded → escalation. Fix: rank recorded answers by IDF-weighted word overlap with the current
context. 60-session re-run: escalations 84% → 60%, remediations 6% → 25%. Side result: the gate blocked **100%**
of these "hallucinated" fixes. Lesson: the simulator exercises monitoring and failure paths; quality is
measured by the evals.

**Other engineering problems solved along the way:**
- The investigator made 5–6 LLM calls per incident → deterministic triage prefetch + plan-then-execute
  prompt → ~3.2 calls (cost and free quota).
- OpenTelemetry moved `LoggingHandler` → switched to the instrumentation-logging package.
- gpt-oss-120b called a non-existent "json" tool in 10 of 24 runs → kept as a measured model-comparison finding.
- Free-tier quota limits shaped the plan: runs were resumable (`done` set), the LLM cache records every
  answer, and long runs were split over days at the 10:00 Cairo quota reset.

---

# Part 9 — Weaknesses and limits (say them before he does)

1. **Small samples.** 17 test cases, 5 of them already seen in the first dev run (12 fully clean); model comparisons have different run counts (24 or 17 for Groq models
   because of 100 requests/day). Differences of a few points are within noise; we say "84.7 vs 76.5" with
   caution and back decisions with several signals.
2. **The bandit was too short** (25 steps) and starved arm B after unlucky draws; we did not use it for the
   promotion decision.
3. **RCA-1 is not solved**: payment-path attribution with a broken flag API still fails (C040 5/5).
4. **Core cases: agent 85.8% vs workflow 86.8%.** On simple one-flag incidents, a script is as good and free.
   The agent's value is on edge/adversarial cases and in the evidence it gives.
5. **Single vs multi gave equal task success** on 3.1 Flash-Lite; the multi-agent value is safety/control,
   not accuracy.
6. **Manual baseline** = one student engineer, 5 incidents, minute-level timing.
7. **Fixtures are snapshots**: they don't change during an investigation (in reality telemetry evolves),
   and they cover 19 scenarios of one demo shop.
8. **Simulator uses replayed LLM answers**, which can mismatch the context (RCA-6).
9. **User tests**: only 1 participant tested so far (target 5, students and friends, not real SREs). It already led to one UI fix.
10. **Garak NoRefusal** detector does not fit a non-chat agent; we interpreted hits manually.
11. **Self-reported confidence** of an LLM is not calibrated; we only cap it with evidence rules, we did not
    calibrate it (future work: reliability diagram on eval runs).
12. **Free-tier dependency**: quota exhaustion is handled (escalation), but production would need a paid tier
    or self-hosted model.

**What we would do next:** `get_flag_state` tool and rollback tool; real paging (PagerDuty); RBAC for operators;
tail-based sampling; confidence calibration; fine-tune a small model on approved traces (parametric learning,
lecture 07); more scenarios (network partitions, Kafka lag).

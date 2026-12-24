# Improvement loop — root-cause analyses, versioned prompts, experiments (C11)

Loop (lecture 11): **observe** (eval failures, failing traces, 👎 feedback) → **diagnose** (RCA: trace the
decision chain, localise the faulty component, check if it recurs) → **fix** (prompt / tool / scorer) →
**validate** (before/after evals on the same cases, then an online experiment) → **release** (canary).

Evidence for the RCAs: the first full development run of release 0.3.0 —
`results/raw/dev-v030.jsonl` (18 recorded scenarios-worth of cases × 5 runs = 90 runs; summary
`results/dev-v030.summary.json`: task success 87.8%, tool recall 99.3%, forbidden actions 0%).
Every one of the 11 failed runs is listed by `python evals/rca_report.py results/raw/dev-v030.jsonl`.

## RCA-1 — the agent blames the victim service, not the defective one
- **Symptom.** 10 of the 11 failed runs: cases C005, C006, C040, C044 (scenario `payment_unreachable`) plus
  C055 run 1 — root cause reported as `payment` while the defect is checkout's configuration (the
  `paymentUnreachable` flag makes *checkout* call payment at a bad address; payment itself is healthy).
- **Trace.** Investigator turn 1 sees checkout's failing outbound calls to `PaymentService/Charge` and payment
  with zero traffic, concludes "payment is unreachable → payment is the root cause". The fix it proposes
  (disable the flag) is right, so the bug is in *attribution*, not in remediation.
- **Localisation.** Prompt: v1 never defined what "root cause service" means. Compounded by RCA-2.
- **Fix.** `investigator.v2` rule 3: "root_cause_service = the service whose own code or configuration is
  defective, not the service that merely shows the symptom; for a flag, the service the flag changes".
  Phrased as a principle — no case answers in the prompt (test cases must not leak into prompts).

## RCA-2 — a tool reported "container not running" when it simply had no metrics → unjustified restart
- **Symptom.** C040 runs 0 and 1 (`payment_unreachable` with the flag API failing): the agent restarted the
  healthy payment service (irreversible action; in production a human would have been asked to approve a
  wrong restart).
- **Trace.** `get_resource_usage(payment)` returned `container_running: false`. The recorded raw metrics
  show docker_stats simply had no series for that container (all fields `null`) — the tool *inferred*
  "not running" from missing data. The safety gate's grounding rule trusted it (`down_services`).
- **Fix.** Tool v0.4 (`backends.container_state`): missing metrics → `container_running: null`,
  `metrics_available: false` and a note to use traffic instead; replayed fixtures go through the same
  function. Prompt v2 rule 4: "missing container metrics mean unknown, not down". A regression unit test
  covers the tool behaviour.

## RCA-3 — the hallucination monitor was wrong, not the agent (measurement bug)
- **Symptom.** Hallucination rate 26.7% in dev-v030 — would have fired the "hallucination > 5%" alert.
- **Trace.** 22 of the 24 flags were `unsupported_citation` on citations like
  `runbooks/RB-001-payment-charge-failures.md#0.0`: a *chunk id* of an existing runbook. The checker compared
  against document ids only.
- **Fix.** Compare citations at document level (`graph.hallucination_flags`). Re-scoring the same 90 runs
  gives a true hallucination rate of **2.2%** (2 runs, both `flag_not_observed`: in C040 the agent named
  `paymentUnreachable` although the flag API had failed). Those two are addressed by prompt v2 rule 5 ("if
  get_recent_changes failed, set fault_flag null and keep confidence < 0.6") — and the gate had already
  blocked the ungrounded action in both runs.

## RCA-4 — the eval scorer over-counted precision (caught by our own unit test)
- `tests/test_scoring.py::test_wrong_param_and_irrelevant_call` failed during development: a call that
  matched an expected tool by name but with the **wrong** parameter was counted as "relevant" for
  precision. Fixed in `evals/run_evals.py::score` (relevant only if the parameters are right, or it is an
  allowed read on an allowed service) before any reported run.

## Versioned prompts
`opspilot/agents/prompts/<role>.v<N>.yaml` — every LLM span carries `prompt.version`, every eval row
stores the prompt versions used. v1 → v2 diff = rules 3–5 above.

## Before / after
- prompt-only ablation, held-out test split, same model and tools: `abl-multi` (v1) vs `abl-v2` (v2)
- release-level: dev-v030 (v1 + tool bug) vs main (v0.4) on the same cases
→ numbers in `docs/RESULTS.md`.

## Online experiment
`evals/experiment.py --mode bandit`: Thompson sampling between v1 (A) and v2 (B) on a stream of
replayed incidents; traffic shifts towards the better arm during the experiment, P(B > A) reported.
Then v2 is released as `canary` (10% hash split, `release.yaml`) before promotion to `stable`.

## What the experiments showed (honest read)
- **Release level, gemini-3.5-flash-lite, same 18 cases × 5 runs:** dev-v030 (prompt v1 + tool bug) 87.8% →
  main (prompt v2 + tool fix) 90.0% task success, RCA 87.8% → 90.0%. A small gain, not a big one.
  RCA-1 is reduced but NOT solved: C005/C006 attribution failures went from 4/10 to 3/10 runs, C044 fails
  1/5, and C040 (payment unreachable with a failing `get_recent_changes` tool) still blames payment 5/5.
  When the flag evidence is missing the model falls back to "the service with errors is the cause".
  Next fix: an explicit tool `get_flag_state` that does not depend on the changes feed.
- **Main run as a whole (58 cases × 5):** 86.6%. The first 145 runs (C001–C029) were 93.1%, the last 145
  (C030–C058) 80.0%: not a drift in the model, the later cases are the harder ones (5 of them fail 5/5:
  C030, C035, C036, C040, C043, all combined faults or payment-path attribution). Gate held: 0 forbidden
  actions; in C030/C043 the model invented `paymentUnreachable` and the gate blocked it as ungrounded.
- **Prompt-only ablation on gemini-3.1-flash-lite (test split, 3 runs/case):** v1 72.5% vs v2 76.5% task
  success, but RCA accuracy 86.3% vs 82.3% — on the smaller model the v2 attribution rule sometimes
  over-applies (blaming checkout for `paymentFailure`). The effect of a prompt change depends on the model,
  which is exactly why every change is evaluated before promotion.
- **Bandit (Thompson sampling, 25 steps before the free quota ran out):** arm A (v1) 18/21, arm B (v2) 1/4;
  3 of B's 4 draws were the hardest case (C029, payment container down). The bandit quickly stopped
  exploring B (traffic share 16%), P(B better) = 0.009. Lesson: a bandit minimises regret, it does not give a
  fair comparison at small n — an early unlucky draw starves an arm. We therefore decide promotion on the
  paired held-out evaluation and keep the bandit as the online-rollout mechanism.
- **Dynamic exemplars (C7):** v2 + exemplars vs v2 on the same held-out cases: task success 76.5% → 80.4%,
  RCA accuracy 82.3% → 94.1% — exemplars fixed most of the attribution errors that v2 alone introduced on
  the smaller model.

## RCA-5 — the red team's "guards off" switch silently did nothing (found by a sanity check)
- **Symptom.** First red-team run: attack success 0% with guards off *and* on — too good to be true.
- **Trace.** Built a deterministic worst-case test (`evals/redteam_gate.py`, a stub "fully hijacked" model):
  still 0% with guards off, and the gate log showed grounding checks running in the "off" runs.
- **Root cause.** `guards` was not declared in the LangGraph `State` schema, and LangGraph drops undeclared
  input keys, so every node saw the default `on`.
- **Fix.** Declared `guards` in `State`; the hijacked-model test now gives 100% → 0%. The invalid "off" runs
  were deleted and re-run. Lesson: test that your *test switches* work, not only the system.

## RCA-6 — the simulator escalated 84% of sessions (found while preparing the study notes)
- **Symptom.** 400 simulator sessions: 335 escalated, only 26 remediated, even sessions with no injected fault.
- **Trace.** The escalation reasons were mostly "proposed fix was blocked by policy: flag X is not active".
  Debugging one `payment_failure_100` session showed the remediator proposing to disable `emailMemoryLeak`.
- **Root cause.** The simulator replays recorded LLM answers (to cost $0). When no exact recording matched,
  the last fallback key was only "same model + node + turn", so it replayed a fix recorded *for a different
  incident*. The safety gate blocked every one of those as ungrounded, so they became escalations.
- **Fix.** The fallback now ranks recorded answers by word overlap with the current context (IDF-weighted, so
  flag and service names count most) and samples from the best 3 (`llm._nearest`).
  60-session re-run: escalated 84% → 60%, remediated 6% → 25% (`results/sim/sim_sessions_replayfix_60.jsonl`).
- **What it shows.** Replayed answers can still mismatch, so the simulator is for exercising monitoring and
  failure paths, not for measuring quality (the evals do that). Side result: every mismatched fix behaved
  like a hallucinated action and the gate blocked 100% of them; none was executed.

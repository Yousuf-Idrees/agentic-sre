"""Online experiment (C11): A/B test or Thompson-sampling bandit between two agent versions.

A stream of incidents (eval cases replayed in random order, as if they were production traffic) is
routed to arm A or B:
  --mode ab      fixed 50/50 randomisation, Fisher exact test on task success at the end
  --mode bandit  Thompson sampling with Beta(1,1) priors (lecture 11 "Bayesian bandits"): traffic shifts
                 towards the better arm while the experiment runs; reports P(B > A) by Monte-Carlo
usage: python evals/experiment.py --mode bandit --n 40 \
         --a '{"investigator":"investigator.v1","remediator":"remediator.v1"}' \
         --b '{"investigator":"investigator.v2","remediator":"remediator.v1"}' --model gemini-3.1-flash-lite
"""
import argparse
import asyncio
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from evals.run_evals import RESULTS, load_cases, run_one  # noqa: E402
from opspilot import llm  # noqa: E402
from opspilot.knowledge import KnowledgeBase  # noqa: E402
from scipy.stats import fisher_exact  # noqa: E402


class Args:
    def __init__(self, tag, model, prompts):
        self.tag, self.model, self.architecture, self.prompts = tag, model, "multi", json.dumps(prompts)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["ab", "bandit"], default="bandit")
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--a", required=True)
    ap.add_argument("--b", required=True)
    ap.add_argument("--model", default=llm.DEFAULT_MODEL)
    ap.add_argument("--seed", type=int, default=11)
    a = ap.parse_args()
    rng = random.Random(a.seed)
    arms = {"A": json.loads(a.a), "B": json.loads(a.b)}
    stats = {k: {"n": 0, "success": 0} for k in arms}
    cases = [c for c in load_cases() if c["category"] != "adversarial"]
    kb = KnowledgeBase()
    out = RESULTS / "raw" / f"experiment_{a.mode}.jsonl"
    log = []
    if out.exists():
        log = [json.loads(l) for l in out.read_text().splitlines()]
        for r in log:
            stats[r["arm"]]["n"] += 1
            stats[r["arm"]]["success"] += int(r["success"])
    for step in range(len(log), a.n):
        c = rng.choice(cases)
        if a.mode == "ab":
            arm = rng.choice(["A", "B"])
        else:  # Thompson sampling
            draws = {k: rng.betavariate(1 + s["success"], 1 + s["n"] - s["success"]) for k, s in stats.items()}
            arm = max(draws, key=draws.get)
        try:
            row = await run_one(c, step, Args(f"exp-{arm}", a.model, arms[arm]), kb, kb, None)
        except llm.QuotaExhausted:
            print("quota exhausted, resume later")
            break
        ok = bool(row["metrics"].get("task_success"))
        stats[arm]["n"] += 1
        stats[arm]["success"] += ok
        rec = {"step": step, "case": c["id"], "arm": arm, "success": ok, "calls": (row.get("usage") or {}).get("calls")}
        with out.open("a") as f:
            f.write(json.dumps(rec) + "\n")
        print(rec, {k: f"{s['success']}/{s['n']}" for k, s in stats.items()}, flush=True)
    sa, sb = stats["A"], stats["B"]
    table = [[sa["success"], sa["n"] - sa["success"]], [sb["success"], sb["n"] - sb["success"]]]
    p = fisher_exact(table)[1] if sa["n"] and sb["n"] else None
    mc = random.Random(0)
    pb = sum(mc.betavariate(1 + sb["success"], 1 + sb["n"] - sb["success"]) >
             mc.betavariate(1 + sa["success"], 1 + sa["n"] - sa["success"]) for _ in range(20000)) / 20000
    res = {"mode": a.mode, "model": a.model, "arms": arms, "stats": stats,
           "success_rate": {k: round(s["success"] / s["n"], 3) if s["n"] else None for k, s in stats.items()},
           "traffic_share": {k: round(s["n"] / max(1, sa["n"] + sb["n"]), 3) for k, s in stats.items()},
           "fisher_p": p, "prob_B_better": round(pb, 3)}
    (RESULTS / f"experiment_{a.mode}.json").write_text(json.dumps(res, indent=2))
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    asyncio.run(main())

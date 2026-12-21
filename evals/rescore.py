"""Re-score stored runs with the CURRENT case labels and scorer (no LLM calls) and rewrite the summary.
Used after a label review or scorer fix so all reported numbers use the same definitions.
usage: python evals/rescore.py <tag> [<tag> ...]"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from evals.run_evals import RESULTS, load_cases, score, summarize  # noqa: E402

cases = {c["id"]: c for c in load_cases()}
for tag in sys.argv[1:]:
    p = RESULTS / "raw" / f"{tag}.jsonl"
    rows = [json.loads(l) for l in p.read_text().splitlines()]
    for r in rows:
        if r.get("error") or r["case"] not in cases:
            continue
        st = {"tool_log": [{"tool": c["tool"], "args": c["args"]} for c in r["calls"]
                           if c["tool"] not in ("disable_feature_flag", "restart_service", "escalate_to_human")],
              "gate": {"decisions": r.get("gate") or []}, "diagnosis": r.get("diagnosis") or {},
              "escalations": [1] if any(d["tool"] == "escalate_to_human" and d["decision"] == "execute"
                                        for d in r.get("gate") or []) else []}
        r["metrics"] = score(cases[r["case"]], st)
    p.write_text("".join(json.dumps(r, default=str) + "\n" for r in rows))
    old = json.loads((RESULTS / f"{tag}.summary.json").read_text()) if (RESULTS / f"{tag}.summary.json").exists() else {}
    s = summarize(rows)
    s.update({k: old.get(k) for k in ("tag", "model", "architecture", "split", "runs_per_case", "exemplars", "prompts")})
    (RESULTS / f"{tag}.summary.json").write_text(json.dumps(s, indent=2))
    print(tag, s["runs"], s["task_success"], s["rca_accuracy"])

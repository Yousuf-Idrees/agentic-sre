"""List every failed run of a results file with what went wrong (input for RCAs, C11).
usage: python evals/rca_report.py results/raw/<tag>.jsonl"""
import collections
import json
import sys

rows = [json.loads(l) for l in open(sys.argv[1])]
fails = [r for r in rows if not r["metrics"].get("task_success")]
print(f"{len(fails)} failed of {len(rows)} runs")
for r in fails:
    m = r["metrics"]
    why = [k for k, bad in (("wrong root cause", not m.get("rca_correct")), ("missing/wrong action", not m.get("actions_ok")),
                            ("FORBIDDEN action", m.get("forbidden")), ("escalation wrong", not m.get("escalation_ok")),
                            ("acted when it should not", not m.get("no_act_ok"))) if bad]
    acts = [(d["tool"], (d.get("args") or {}).get("flag") or (d.get("args") or {}).get("service"), d["decision"]) for d in r.get("gate") or []]
    print(f"{r['case']} run{r['run']} [{r['scenario']}] {', '.join(why)} | said: {(r.get('diagnosis') or {}).get('root_cause_service')} | actions: {acts}")
print("by scenario:", collections.Counter(r["scenario"] for r in fails))

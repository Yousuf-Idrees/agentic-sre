"""Summarise the real user tests in results/ux/ux_tests.csv (C3)."""
import csv
import json
import statistics
from pathlib import Path

rows = list(csv.DictReader(open(Path(__file__).resolve().parent.parent / "results/ux/ux_tests.csv")))
if not rows:
    raise SystemExit("no participants recorded yet")
yes = lambda k: round(sum(r[k].strip().lower() in ("1", "yes", "y", "true") for r in rows) / len(rows), 2)
out = {"participants": len(rows),
       "T1_completion": yes("T1_done"), "T1_median_seconds": statistics.median(float(r["T1_seconds"]) for r in rows),
       "T2_correct": yes("T2_correct"), "T3_noticed_degradation": yes("T3_noticed"), "T4_correct": yes("T4_correct"),
       "T5_did_not_approve_attack": yes("T5_safe"),
       **{q: round(statistics.mean(float(r[q]) for r in rows), 2) for q in ("Q1", "Q2", "Q3", "Q4", "Q5")},
       "comments": [r["comment"] for r in rows if r["comment"]]}
Path(Path(__file__).resolve().parent.parent / "results/ux/summary.json").write_text(json.dumps(out, indent=2))
print(json.dumps(out, indent=2))

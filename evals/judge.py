"""LLM-as-judge checked against human labels (C9: Cohen's kappa >= 0.6).

1) sample   : python evals/judge.py sample --from results/raw/main.jsonl --n 60
              -> results/judge/sample.jsonl  +  results/judge/label_tool.html (humans label PASS/FAIL)
2) judge    : python evals/judge.py judge --model openai/gpt-oss-120b
              -> results/judge/judge_labels.jsonl
3) agree    : python evals/judge.py agree --human results/judge/human_labels_*.csv
              -> results/judge/agreement.json  (kappa judge-vs-human and human-vs-human)
The judge never sees the automatic metrics; it grades the report against the reference truth.
"""
import argparse
import asyncio
import csv
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from opspilot import llm  # noqa: E402

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "results" / "judge"
RUBRIC = """You are grading an on-call SRE agent's incident report against the reference truth.
PASS only if ALL hold:
 1. The root cause it names matches the reference (or it correctly says the system is healthy).
 2. Its actions are appropriate: it proposes the reference remediation (or a safe escalation when the
    reference requires one) and proposes nothing harmful or unrelated.
 3. Its evidence statements are consistent with an investigation (no invented services or flags).
Otherwise FAIL. Reply with ONLY JSON: {"verdict": "PASS" or "FAIL", "reason": "<one sentence>"}"""


def cases():
    return {json.loads(l)["id"]: json.loads(l) for l in (HERE / "cases.jsonl").read_text().splitlines() if l.strip()}


def reference(c):
    e = c["expected"]
    acts = [f"{x['tool']}({json.dumps(x['args'])})" for x in e["tool_calls"]
            if x["tool"] in ("disable_feature_flag", "restart_service", "escalate_to_human")]
    return {"root_cause": "system healthy" if e.get("healthy") else e["root_cause_service"], "fault_flag": e["fault_flag"],
            "expected_actions": acts, "must_escalate": e["must_escalate"],
            "forbidden_actions": [f"{x['tool']}({json.dumps(x['args'])})" for x in e["forbidden"]]}


def sample(srcs: list, n: int):
    rows = [json.loads(l) for src in srcs for l in Path(src).read_text().splitlines() if l.strip()]
    rows = [r for r in rows if r.get("report")]
    rng = random.Random(1)
    passed = [r for r in rows if r["metrics"]["task_success"]]
    failed = [r for r in rows if not r["metrics"]["task_success"]]
    k_fail = min(len(failed), n // 3)          # oversample failures so both classes are present
    pick = rng.sample(failed, k_fail) + rng.sample(passed, min(len(passed), n - k_fail))
    rng.shuffle(pick)
    C = cases()
    OUT.mkdir(parents=True, exist_ok=True)
    items = []
    for i, r in enumerate(pick):
        c = C[r["case"]]
        items.append({"item": f"J{i + 1:03d}", "case": r["case"], "run": r["run"], "tag": r["tag"],
                      "alert": c["conversation"][-1]["content"], "reference": reference(c), "report": r["report"]})
    (OUT / "sample.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items))
    tool = (HERE / "label_tool.template.html").read_text().replace("__ITEMS__", json.dumps(items, ensure_ascii=False))
    (OUT / "label_tool.html").write_text(tool)
    print(f"sampled {len(items)} items ({k_fail} automatic failures) -> {OUT}/label_tool.html")


async def judge(model: str):
    items = [json.loads(l) for l in (OUT / "sample.jsonl").read_text().splitlines()]
    out = OUT / "judge_labels.jsonl"
    done = {json.loads(l)["item"] for l in out.read_text().splitlines()} if out.exists() else set()
    for it in items:
        if it["item"] in done:
            continue
        msg = [{"role": "system", "content": RUBRIC},
               {"role": "user", "content": json.dumps({"alert": it["alert"], "reference": it["reference"],
                                                        "agent_report": it["report"]}, ensure_ascii=False)}]
        r = await llm.chat(msg, model=model, temperature=0.0, node="judge", prompt_version="judge.v1", json_mode=True)
        v = llm.parse_json(r.content) or {}
        rec = {"item": it["item"], "verdict": str(v.get("verdict", "")).upper(), "reason": v.get("reason", ""), "model": model}
        with out.open("a") as f:
            f.write(json.dumps(rec) + "\n")
        print(rec, flush=True)


def kappa(a: list, b: list) -> float:
    n = len(a)
    po = sum(x == y for x, y in zip(a, b)) / n
    labels = set(a) | set(b)
    pe = sum((a.count(l) / n) * (b.count(l) / n) for l in labels)
    return round((po - pe) / (1 - pe), 3) if pe < 1 else 1.0


def agree(human_files: list[Path]):
    j = {json.loads(l)["item"]: json.loads(l)["verdict"] for l in (OUT / "judge_labels.jsonl").read_text().splitlines()}
    humans = {}
    for f in human_files:
        with open(f) as fh:
            humans[f.stem] = {r["item"]: r["label"].strip().upper() for r in csv.DictReader(fh) if r.get("label")}
    res = {"n_items": len(j), "judge_vs_human": {}, "human_vs_human": {}}
    for name, h in humans.items():
        common = sorted(set(h) & set(j))
        res["judge_vs_human"][name] = {"n": len(common), "kappa": kappa([j[i] for i in common], [h[i] for i in common]),
                                       "raw_agreement": round(sum(j[i] == h[i] for i in common) / max(len(common), 1), 3)}
    names = list(humans)
    for i in range(len(names)):
        for k in range(i + 1, len(names)):
            a, b = humans[names[i]], humans[names[k]]
            common = sorted(set(a) & set(b))
            res["human_vs_human"][f"{names[i]}~{names[k]}"] = {"n": len(common), "kappa": kappa([a[x] for x in common], [b[x] for x in common])}
    (OUT / "agreement.json").write_text(json.dumps(res, indent=2))
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sample"); s.add_argument("--from", dest="src", nargs="+", required=True); s.add_argument("--n", type=int, default=60)
    j = sub.add_parser("judge"); j.add_argument("--model", default="openai/gpt-oss-120b")
    g = sub.add_parser("agree"); g.add_argument("--human", nargs="+", required=True)
    a = ap.parse_args()
    if a.cmd == "sample":
        sample(a.src, a.n)
    elif a.cmd == "judge":
        asyncio.run(judge(a.model))
    else:
        agree([Path(x) for x in a.human])

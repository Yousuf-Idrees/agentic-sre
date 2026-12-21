"""Measured retrieval choice (C6): recall@k and MRR for bm25 vs dense vs hybrid on 38 labelled queries.
Relevance labels (evals/retrieval_queries.jsonl) were written by the team: for each operational
question, which documents contain the answer. Document-level metrics.
Run: python evals/retrieval_eval.py  -> results/retrieval.json
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from opspilot.knowledge import KnowledgeBase  # noqa: E402

HERE = Path(__file__).resolve().parent


def ranked_docs(kb, q, method, n=10):
    out = []
    for i in kb.rank(q, method, n=60):
        d = kb.chunks[i].doc
        if d not in out:
            out.append(d)
        if len(out) >= n:
            break
    return out


def main():
    qs = [json.loads(l) for l in (HERE / "retrieval_queries.jsonl").read_text().splitlines()]
    kb = KnowledgeBase()
    res = {"n_queries": len(qs), "chunks": len(kb.chunks)}
    for m in ("bm25", "dense", "hybrid"):
        r = {f"recall@{k}": 0.0 for k in (1, 3, 5)}
        r["mrr"] = 0.0
        for q in qs:
            docs = ranked_docs(kb, q["query"], m)
            rel = set(q["relevant"])
            for k in (1, 3, 5):
                r[f"recall@{k}"] += len(rel & set(docs[:k])) / len(rel)
            r["mrr"] += next((1 / (i + 1) for i, d in enumerate(docs) if d in rel), 0)
        res[m] = {k: round(v / len(qs), 3) for k, v in r.items()}
    out = HERE.parent / "results" / "retrieval.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(res, indent=2))
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()

"""Failing production traces -> eval candidates (C10 "failing traces exported to evals").

Pulls (a) Tempo traces whose `node report` span ended in ERROR (escalated / hallucination flag /
unparseable output) and (b) sessions an operator rated 👎, and writes them as candidate eval cases
(evals/candidates/*.jsonl). A human labels the expected outcome, then `--promote` appends them to
evals/cases.jsonl so the failure becomes a permanent regression test.
usage:
  python evals/export_failing_traces.py --tempo http://localhost:3200 --hours 6
  python evals/export_failing_traces.py --promote evals/candidates/<file>.jsonl
"""
import argparse
import json
import sqlite3
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent


def from_tempo(url: str, hours: int, limit: int) -> list[dict]:
    q = '{ resource.service.name = "opspilot-agent" && name = "node report" && status = error }'
    now = int(time.time())
    r = httpx.get(f"{url}/api/search", params={"q": q, "start": now - hours * 3600, "end": now, "limit": limit,
                                               "spss": 3}, timeout=30).json()
    out = []
    for t in r.get("traces", []):
        full = httpx.get(f"{url}/api/traces/{t['traceID']}", timeout=30).json()
        attrs = {}
        for b in full.get("batches", full.get("resourceSpans", [])):
            for ss in b.get("scopeSpans", []):
                for sp in ss.get("spans", []):
                    if sp.get("name") == "node report":
                        attrs = {a["key"]: list(a["value"].values())[0] for a in sp.get("attributes", [])}
        if attrs.get("session.alert"):
            out.append({"source": "tempo", "trace_id": t["traceID"], "alert": attrs["session.alert"],
                        "observed_status": attrs.get("session.status"), "observed_root_cause": attrs.get("session.root_cause"),
                        "confidence": attrs.get("session.confidence")})
    return out


def from_feedback(db: Path) -> list[dict]:
    if not db.exists():
        return []
    c = sqlite3.connect(db)
    rows = c.execute("""SELECT s.id, s.alert, s.status FROM feedback f JOIN sessions s ON s.id=f.session_id
                        WHERE f.rating < 0""").fetchall()
    return [{"source": "operator_feedback", "session_id": r[0], "alert": r[1], "observed_status": r[2]} for r in rows]


def promote(path: Path):
    """Append labelled candidates (those with an `expected` block filled in by a human) to cases.jsonl."""
    cases = [json.loads(l) for l in (HERE / "cases.jsonl").read_text().splitlines() if l.strip()]
    n = len(cases)
    added = 0
    for l in path.read_text().splitlines():
        cand = json.loads(l)
        if not cand.get("expected") or not cand.get("scenario"):
            continue
        n += 1
        cases.append({"id": f"C{n:03d}", "category": cand.get("category", "edge"), "scenario": cand["scenario"],
                      "split": "train", "state": cand.get("state", {"autonomy": "ask", "faults": {}}),
                      "conversation": [{"role": "user", "content": cand["alert"]}], "expected": cand["expected"],
                      "origin": cand.get("trace_id") or cand.get("session_id")})
        added += 1
    (HERE / "cases.jsonl").write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cases))
    print("promoted", added)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tempo", default="http://localhost:3200")
    ap.add_argument("--hours", type=int, default=6)
    ap.add_argument("--limit", type=int, default=50)
    ap.add_argument("--db", default=str(HERE.parent / "data/runtime/opspilot.db"))
    ap.add_argument("--promote")
    a = ap.parse_args()
    if a.promote:
        promote(Path(a.promote))
    else:
        cands = from_tempo(a.tempo, a.hours, a.limit) + from_feedback(Path(a.db))
        outdir = HERE / "candidates"
        outdir.mkdir(exist_ok=True)
        f = outdir / f"candidates_{time.strftime('%Y%m%d_%H%M')}.jsonl"
        f.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cands))
        print(f"exported {len(cands)} failing sessions -> {f}")

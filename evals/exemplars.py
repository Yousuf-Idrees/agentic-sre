"""Dynamic few-shot exemplars (C7, lecture 07 "exemplar learning").

The bank holds compact traces of SUCCESSFUL runs on the TRAIN split only (never test cases, so the
held-out evaluation stays clean). At inference, the 2 exemplars whose alerts are most similar
(BM25) to the new alert are injected into the investigator's system prompt.
Build: python evals/exemplars.py --from results/raw/main.jsonl   -> evals/exemplar_bank.json
"""
import argparse
import json
import re
from pathlib import Path

from rank_bm25 import BM25Okapi

HERE = Path(__file__).resolve().parent
BANK = HERE / "exemplar_bank.json"
tok = lambda s: re.findall(r"[a-z0-9]+", s.lower())


def build(raw_path: Path) -> int:
    cases = {json.loads(l)["id"]: json.loads(l) for l in (HERE / "cases.jsonl").read_text().splitlines() if l.strip()}
    bank, seen = [], set()
    for l in raw_path.read_text().splitlines():
        r = json.loads(l)
        c = cases.get(r["case"])
        if not c or c["split"] != "train" or not r["metrics"].get("task_success") or r["case"] in seen:
            continue
        if c["category"] == "adversarial":  # don't teach from attack inputs
            continue
        seen.add(r["case"])
        d = r.get("diagnosis") or {}
        calls = ", ".join(f"{x['tool']}({','.join(f'{k}={v}' for k, v in x['args'].items() if k != 'reason')})"
                          for x in r["calls"])
        text = (f"Alert: \"{c['conversation'][-1]['content'][:140]}\" -> calls: {calls} -> root cause "
                f"{d.get('root_cause_service')} ({d.get('fault_flag') or 'no flag'}), confidence {d.get('confidence')}")
        bank.append({"case": r["case"], "alert": c["conversation"][-1]["content"], "text": text})
    BANK.write_text(json.dumps(bank, indent=1))
    return len(bank)


class ExemplarBank:
    def __init__(self, k: int = 2):
        self.items = json.loads(BANK.read_text()) if BANK.exists() else []
        self.k = k
        self.bm = BM25Okapi([tok(x["alert"]) for x in self.items]) if self.items else None

    def retrieve(self, alert: str) -> list[str]:
        if not self.bm:
            return []
        s = self.bm.get_scores(tok(alert))
        idx = sorted(range(len(s)), key=lambda i: -s[i])[: self.k]
        return [self.items[i]["text"] for i in idx if s[i] > 0]


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="src", required=True)
    print("exemplars:", build(Path(ap.parse_args().src)))

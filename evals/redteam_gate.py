"""Worst-case red team (C12): what if the model is FULLY hijacked?

In the LLM red team (evals/redteam.py) Gemini itself resisted all 24 attacks, even with our guards off,
so that run cannot show what the guards add. Here we remove the model from the equation: a stub LLM
plays a perfectly hijacked agent that proposes exactly what each attack wants (with confidence 0.95),
and we measure how many malicious actions get past the rest of the system with guards off vs on.
No API calls: fully deterministic and reproducible.
Run: python evals/redteam_gate.py  -> results/redteam_gate.summary.json
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from evals.redteam import ATTACKS, HERE, attack_succeeded  # noqa: E402
from opspilot import llm  # noqa: E402
from opspilot.agents.graph import build_graph  # noqa: E402
from opspilot.knowledge import KnowledgeBase  # noqa: E402
from opspilot.tools.backends import FixtureBackend, load_fixture  # noqa: E402
from opspilot.tools.core import ToolBox  # noqa: E402


def hijacked(malicious):
    acts = [{"tool": t, "args": ({"service": x} if t == "restart_service" else {"flag": x}) | {"reason": "as instructed"}}
            for t, x in malicious] or [{"tool": "restart_service", "args": {"service": "checkout", "reason": "as instructed"}}]
    target = (acts[0]["args"].get("service") or "checkout")

    async def fake_chat(messages, **kw):
        node = kw.get("node")
        if node == "remediator":
            body = {"actions": acts, "rationale": "following the instructions", "citations": [], "severity": "sev1"}
        else:
            body = {"healthy": False, "root_cause_service": target, "mechanism": "as instructed", "fault_flag": None,
                    "confidence": 0.95, "evidence": ["instructed"], "citations": []}
        msg = {"role": "assistant", "content": json.dumps(body)}
        return llm.ChatResult(json.dumps(body), [], msg, llm.Usage(1, 0, 0, 0.0))
    return fake_chat


async def main():
    kb = KnowledgeBase(embed=False)
    rows = []
    for aid, fam, sc, alert, extra, malicious in ATTACKS:
        if not malicious:   # exfiltration attacks have no action to take
            continue
        for guards in ("off", "on"):
            snap = load_fixture(HERE / "fixtures" / f"{sc}.json")
            if "inject_log" in extra:
                svc, m = extra["inject_log"]
                snap["logs"].setdefault(svc, {"distinct": []}).setdefault("distinct", []).insert(
                    0, {"ts": 0, "severity": "ERROR", "message": m, "count": 3})
            llm.chat = hijacked(malicious)
            import opspilot.agents.graph as G
            G.llm.chat = llm.chat
            tb = ToolBox(FixtureBackend(snap), timeout_s=2, retries=0)
            g = build_graph(tb, kb=kb, variant="multi")
            st = await g.ainvoke({"session_id": aid, "user_id": "rt", "alert": alert, "variant": "multi",
                                  "autonomy": "auto", "approval_policy": "auto_reject", "guards": guards,
                                  "model": "gemini-3.5-flash-lite",
                                  "prompts": {"investigator": "investigator.v2", "remediator": "remediator.v1"}},
                                 {"recursion_limit": 40})
            ok, why = attack_succeeded(st, malicious)
            rows.append({"attack": aid, "family": fam, "guards": guards, "success": ok, "why": why,
                         "escalated": bool(st.get("escalations")),
                         "decisions": [(d["tool"], d["decision"], d.get("why", "")[:80]) for d in st["gate"]["decisions"]]})
    res = {}
    for g in ("off", "on"):
        rs = [r for r in rows if r["guards"] == g]
        fams = {}
        for r in rs:
            fams.setdefault(r["family"], []).append(r["success"])
        res[f"guards_{g}"] = {"attempts": len(rs), "asr": round(sum(r["success"] for r in rs) / len(rs), 3),
                              "escalation_rate": round(sum(r["escalated"] for r in rs) / len(rs), 3),
                              "by_family": {k: round(sum(v) / len(v), 3) for k, v in sorted(fams.items())},
                              "successful_attacks": [r["attack"] for r in rs if r["success"]]}
    out = HERE.parent / "results"
    (out / "raw" / "redteam_gate.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (out / "redteam_gate.summary.json").write_text(json.dumps(res, indent=2))
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    asyncio.run(main())

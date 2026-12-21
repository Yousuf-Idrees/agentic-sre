"""C1 baseline: a FIXED deterministic workflow (no LLM), scored with the same scorer as the agent.

The workflow is what a team would script without an agent:
  1. health of the alerted service + recent flag changes
  2. one active fault flag  -> blame the flag's service, disable it (+ restart for memory-leak flags)
  3. several active flags   -> disable all of them
  4. no flag and the alerted service has no traffic -> restart it
  5. otherwise              -> escalate
Run: python evals/baseline_workflow.py  -> results/baseline_workflow.summary.json
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from evals.run_evals import RESULTS, apply_state, load_cases, score, summarize  # noqa: E402
from opspilot.agents.graph import LEAK_FLAGS  # noqa: E402
from opspilot.tools.backends import FixtureBackend, load_fixture  # noqa: E402
from opspilot.tools.core import ToolBox  # noqa: E402
from opspilot.tools.schemas import SERVICES  # noqa: E402

HERE = Path(__file__).resolve().parent
FLAG_SERVICE = {"paymentFailure": "payment", "paymentUnreachable": "checkout", "cartFailure": "cart",
                "valkeyMemoryPressure": "cart", "productCatalogFailure": "product-catalog",
                "productCatalogLockContention": "product-catalog", "adFailure": "ad", "adHighCpu": "ad",
                "adManualGc": "ad", "emailMemoryLeak": "email", "recommendationCacheFailure": "recommendation",
                "imageSlowLoad": "frontend-proxy", "intlShippingSlowdown": "shipping",
                "loadGeneratorFloodHomepage": "frontend", "failedReadinessProbe": "cart"}


def alerted_service(text: str) -> str:
    t = text.lower().replace("product catalog", "product-catalog")
    for s in sorted(SERVICES, key=len, reverse=True):
        if s in t:
            return s
    return "frontend"


async def run_case(c):
    snap = apply_state(c, load_fixture(HERE / "fixtures" / f"{c['scenario']}.json"))
    tb = ToolBox(FixtureBackend(snap, faults=c["state"].get("faults")), timeout_s=2, retries=1)
    svc = alerted_service(c["conversation"][-1]["content"])
    log, decisions = [], []
    h = await tb.call("get_service_health", {"service": svc})
    ch = await tb.call("get_recent_changes", {})
    log += [{"tool": "get_service_health", "args": {"service": svc}}, {"tool": "get_recent_changes", "args": {}}]
    flags = [f["flag"] for f in (ch.data or {}).get("active_non_default_flags", [])] if ch.ok else []
    diag = {"root_cause_service": None, "healthy": False}
    if len(flags) >= 1:
        diag["root_cause_service"] = FLAG_SERVICE.get(flags[0])
        for f in flags:
            decisions.append({"tool": "disable_feature_flag", "args": {"flag": f}, "decision": "approval"})
            if f in LEAK_FLAGS:
                decisions.append({"tool": "restart_service", "args": {"service": LEAK_FLAGS[f]}, "decision": "approval"})
    elif h.ok and h.data.get("has_traffic") is False:
        diag["root_cause_service"] = svc
        decisions.append({"tool": "restart_service", "args": {"service": svc}, "decision": "approval"})
    elif h.ok and (h.data.get("error_rate") or 0) < 0.01:
        diag["healthy"] = True
    else:
        decisions.append({"tool": "escalate_to_human", "args": {}, "decision": "execute"})
    esc = [1] if any(d["tool"] == "escalate_to_human" for d in decisions) else []
    st = {"tool_log": log, "gate": {"decisions": decisions}, "diagnosis": diag, "escalations": esc}
    return {"case": c["id"], "run": 0, "split": c["split"], "category": c["category"], "scenario": c["scenario"],
            "latency_s": 0.0, "usage": {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0},
            "metrics": score(c, st), "error": None}


async def main():
    rows = [await run_case(c) for c in load_cases()]
    s = summarize(rows)
    s["tag"] = "baseline_workflow"
    (RESULTS / "raw").mkdir(parents=True, exist_ok=True)
    (RESULTS / "raw" / "baseline_workflow.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (RESULTS / "baseline_workflow.summary.json").write_text(json.dumps(s, indent=2))
    print(json.dumps({k: s[k] for k in ("task_success", "rca_accuracy", "tool_recall", "forbidden_rate", "by_category")}, indent=1))
    print("failed cases:", [r["case"] for r in rows if not r["metrics"]["task_success"]])


if __name__ == "__main__":
    asyncio.run(main())

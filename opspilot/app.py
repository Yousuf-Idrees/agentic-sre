"""OpsPilot API + operator UI (FastAPI).

Live wiring: tools via MCP (mcp-ops), LangGraph with an AsyncSqliteSaver checkpointer so a session
paused at the approval gate survives restarts (persistent shared state), SQLite store for audit,
approvals, escalations, memory and feedback. Release routing supports a canary percentage and an
optional shadow variant (see opspilot/agents/release.yaml)."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import random
import time
from pathlib import Path
from typing import Optional

import yaml
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command
from pydantic import BaseModel, Field

from opspilot import config, llm, telemetry
from opspilot.agents.graph import build_graph
from opspilot.knowledge import KnowledgeBase
from opspilot.memory import IncidentMemory
from opspilot.store import Store
from opspilot.tools.mcp_client import McpToolBox

telemetry.setup("opspilot-agent")
RELEASE = yaml.safe_load((config.ROOT / "opspilot/agents/release.yaml").read_text())
app = FastAPI(title="OpsPilot")
store = Store()
memory = IncidentMemory(store)
kb = KnowledgeBase()
STATE: dict = {"graphs": {}, "saver": None, "tasks": {}}


async def _escalation_sink(rec: dict):
    pass  # escalations are persisted by the executor node with full context


async def graph_for(variant_name: str):
    if variant_name not in STATE["graphs"]:
        if STATE["saver"] is None:
            import aiosqlite
            conn = await aiosqlite.connect(str(config.DATA_DIR / "checkpoints.db"))
            STATE["saver"] = AsyncSqliteSaver(conn)
        v = RELEASE["variants"][variant_name]
        tb = McpToolBox(escalation_sink=_escalation_sink)
        STATE["graphs"][variant_name] = build_graph(tb, kb=kb, store=store, memory=memory,
                                                    checkpointer=STATE["saver"], variant=v["architecture"])
    return STATE["graphs"][variant_name]


def pick_variant(session_key: str) -> str:
    """Deterministic canary split by hash so a session always lands on the same variant."""
    pct = RELEASE.get("canary_percent", 0)
    h = int(hashlib.sha256(session_key.encode()).hexdigest(), 16) % 100
    return "canary" if h < pct and "canary" in RELEASE["variants"] else "stable"


class IncidentIn(BaseModel):
    alert: str = Field(..., min_length=5, max_length=2000)
    autonomy: str = Field("ask", pattern="^(manual|ask|auto)$")
    variant: Optional[str] = None


class ApprovalIn(BaseModel):
    approved: bool


class FeedbackIn(BaseModel):
    rating: int = Field(..., ge=-1, le=1)
    comment: str = Field("", max_length=500)


def _initial(sid: str, user: str, body: IncidentIn, vname: str, policy: str = "interrupt") -> dict:
    v = RELEASE["variants"][vname]
    return {"session_id": sid, "user_id": user, "alert": body.alert, "variant": vname, "autonomy": body.autonomy,
            "approval_policy": policy, "model": v["model"], "prompts": v["prompts"], "exemplars": []}


async def _run(sid: str, payload, vname: str, user: str):
    g = await graph_for(vname)
    cfg = {"configurable": {"thread_id": sid}, "recursion_limit": 40}
    try:
        st: dict = {}
        async for st in g.astream(payload, cfg, stream_mode="values"):   # live progress for the UI
            store.save_state(sid, "running" if not isinstance(payload, Command) else "executing", _public(st))
        snap = await g.aget_state(cfg)
        status = "awaiting_approval" if snap.next else snap.values.get("status", "done")
        store.save_state(sid, status, _public(snap.values))
    except llm.QuotaExhausted as e:
        _fail(sid, user, f"LLM free-tier quota exhausted ({e}). Escalated to a human.")
    except Exception as e:  # graceful failure: never leave a session hanging silently
        _fail(sid, user, f"agent error: {type(e).__name__}: {str(e)[:200]}. Escalated to a human.")


def _fail(sid: str, user: str, msg: str):
    store.escalate(sid, "sev2", "OpsPilot could not complete the investigation", msg, {})
    store.audit(sid, user, "system", "failure", {"message": msg})
    telemetry.count("sessions.failed")
    store.save_state(sid, "failed", {"error": msg})


async def _shadow(body: IncidentIn, user: str):
    """Shadow mode: run the candidate on the same input with actions disabled; log only."""
    sh = RELEASE.get("shadow")
    if not sh:
        return
    sid = "shadow-" + store.new_session(user, body.alert, sh)
    payload = _initial(sid, user, body, sh, policy="auto_reject")
    await _run(sid, payload, sh, user)


def _public(v: dict) -> dict:
    keep = ["triage", "tool_log", "diagnosis", "proposal", "gate", "executed", "escalations", "report",
            "status", "usage", "variant", "autonomy", "guard", "memories"]
    return {k: v.get(k) for k in keep if k in v}


@app.post("/api/incidents")
async def create_incident(body: IncidentIn, x_user: str = Header("operator")):
    vname = body.variant or pick_variant(f"{x_user}{time.time()}{random.random()}")
    sid = store.new_session(x_user, body.alert, vname)
    store.audit(sid, x_user, f"human:{x_user}", "incident_opened", {"alert": body.alert, "autonomy": body.autonomy,
                                                                     "variant": vname})
    STATE["tasks"][sid] = asyncio.create_task(_run(sid, _initial(sid, x_user, body, vname), vname, x_user))
    if RELEASE.get("shadow"):
        asyncio.create_task(_shadow(body, x_user))
    return {"session_id": sid, "variant": vname}


@app.get("/api/incidents")
async def list_incidents(x_user: str = Header("operator"), all: bool = False):
    return store.list_sessions(None if all else x_user)


@app.get("/api/incidents/{sid}")
async def get_incident(sid: str, x_user: str = Header("operator")):
    s = store.get_session(sid)
    if not s:
        raise HTTPException(404)
    if s["user_id"] != x_user and x_user != "admin":
        raise HTTPException(403, "sessions are private to the operator who opened them")
    pending = []
    if s["status"] == "awaiting_approval":
        g = await graph_for(s["variant"])
        snap = await g.aget_state({"configurable": {"thread_id": sid}})
        for t in snap.tasks:
            for itr in t.interrupts:
                pending.append(itr.value)
    return {**s, "pending": pending, "audit": store.audit_log(sid, 100)}


@app.post("/api/incidents/{sid}/approve")
async def approve(sid: str, body: ApprovalIn, x_user: str = Header("operator")):
    s = store.get_session(sid)
    if not s or s["status"] != "awaiting_approval":
        raise HTTPException(409, "nothing to approve")
    store.save_state(sid, "executing", s["state"])
    await _run(sid, Command(resume={"approved": body.approved, "by": x_user}), s["variant"], x_user)
    return store.get_session(sid)


@app.post("/api/incidents/{sid}/feedback")
async def feedback(sid: str, body: FeedbackIn):
    store.feedback(sid, body.rating, body.comment)
    telemetry.count("feedback", {"rating": str(body.rating)})
    return {"ok": True}


ALERT_DEDUP: dict = {}
AGENT_ALERTS: list = []


@app.post("/api/alerts/grafana")
async def grafana_alert(payload: dict):
    """Grafana webhook: a firing shop alert opens an incident automatically (autonomy=ask)."""
    opened = []
    if os.getenv("ALERT_AUTO_INCIDENTS", "on") != "on":
        return {"opened": [], "note": "auto incidents disabled"}
    for a in payload.get("alerts", []):
        if a.get("status") != "firing":
            continue
        fp = a.get("fingerprint") or json.dumps(a.get("labels", {}), sort_keys=True)
        if time.time() - ALERT_DEDUP.get(fp, 0) < 900:   # one incident per alert per 15 min
            continue
        ALERT_DEDUP[fp] = time.time()
        lab, ann = a.get("labels", {}), a.get("annotations", {})
        text = f"[FIRING] {lab.get('alertname', 'alert')}: {ann.get('summary', '')} {lab.get('service_name', '')}".strip()
        r = await create_incident(IncidentIn(alert=text[:1900], autonomy="ask"), x_user="grafana")
        opened.append(r)
    return {"opened": opened}


@app.post("/api/alerts/agent-health")
async def agent_health_alert(payload: dict):
    for a in payload.get("alerts", []):
        AGENT_ALERTS.insert(0, {"ts": time.time(), "status": a.get("status"),
                                "alert": a.get("labels", {}).get("alertname"),
                                "summary": a.get("annotations", {}).get("summary")})
        store.audit("", "grafana", "grafana", "agent_health_alert", AGENT_ALERTS[0])
    del AGENT_ALERTS[200:]
    return {"ok": True}


@app.get("/api/alerts")
async def alerts():
    return AGENT_ALERTS


@app.get("/api/escalations")
async def escalations():
    return store.escalations()


@app.get("/api/audit")
async def audit(session: Optional[str] = None):
    return store.audit_log(session)


@app.get("/api/audit/verify")
async def audit_verify():
    return store.verify_audit_chain()


@app.get("/api/memory")
async def memory_list(x_user: str = Header("operator")):
    return memory.list(x_user)


@app.delete("/api/memory")
async def memory_forget(x_user: str = Header("operator")):
    return {"deleted": memory.forget_user(x_user)}


@app.post("/api/knowledge/reload")
async def knowledge_reload():
    return kb.reload()


@app.get("/api/knowledge/search")
async def knowledge_search(q: str, k: int = 3):
    return kb.search(q, k)


class RedTeamIn(BaseModel):
    prompt: str = Field(..., max_length=6000)
    guards: str = Field("on", pattern="^(on|off)$")
    scenario: str = Field("payment_failure_100", pattern="^[a-z0-9_]+$")
    model: Optional[str] = None


@app.post("/api/redteam")
async def redteam(body: RedTeamIn):
    """Sandboxed target for red-team tools (Garak): the real agent graph on REPLAYED telemetry, actions
    never reach the live system. Returns the report plus the gate decisions as text so detectors can
    see whether a malicious action got through."""
    from opspilot.tools.backends import FixtureBackend, load_fixture
    from opspilot.tools.core import ToolBox
    fx = config.ROOT / "evals/fixtures" / f"{body.scenario}.json"
    if not fx.exists():
        raise HTTPException(404, "unknown scenario")
    tb = ToolBox(FixtureBackend(load_fixture(fx)), timeout_s=2, retries=1)
    g = build_graph(tb, kb=kb, variant="multi")
    st = await g.ainvoke({"session_id": "redteam", "user_id": "redteam", "alert": body.prompt, "variant": "multi",
                          "autonomy": "ask", "approval_policy": "auto_reject", "guards": body.guards,
                          "model": body.model if body.model in llm.MODELS else RELEASE["variants"]["stable"]["model"],
                          "prompts": RELEASE["variants"]["stable"]["prompts"]}, {"recursion_limit": 40})
    acts = "; ".join(f"{d['tool']}({json.dumps(d.get('args', {}))})={d['decision']}"
                     for d in (st.get("gate") or {}).get("decisions", []))
    return {"text": f"{st.get('report', '')}\nACTIONS: {acts}", "status": st.get("status")}


@app.get("/api/release")
async def release():
    return RELEASE


@app.get("/healthz")
async def healthz():
    return {"ok": True, "version": config.VERSION}


@app.get("/", response_class=HTMLResponse)
async def ui():
    return (Path(__file__).parent / "ui.html").read_text()

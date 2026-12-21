"""Persistent shared state (C8), audit log (C13) and episodic memory (C6) in SQLite.

- sessions   : one row per incident session (shared state every agent reads/writes)
- audit      : append-only, hash-chained log of every decision, tool call, approval (tamper-evident)
- approvals  : pending / approved / rejected irreversible actions
- escalations: pages to the human on-call with full context
- memories   : per-user episodic memory with write policy + TTL expiry
- feedback   : thumbs up/down from operators (fed back into evals)
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from opspilot import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, user_id TEXT, created REAL, updated REAL,
  status TEXT, variant TEXT, alert TEXT, state TEXT);
CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, session_id TEXT, user_id TEXT,
  actor TEXT, event TEXT, payload TEXT, prev_hash TEXT, hash TEXT);
CREATE TABLE IF NOT EXISTS approvals(id TEXT PRIMARY KEY, session_id TEXT, created REAL, tool TEXT, args TEXT,
  risk TEXT, status TEXT, decided_by TEXT, decided_at REAL, rationale TEXT);
CREATE TABLE IF NOT EXISTS escalations(id TEXT PRIMARY KEY, session_id TEXT, ts REAL, severity TEXT,
  summary TEXT, reason TEXT, context TEXT, ack INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS memories(id TEXT PRIMARY KEY, user_id TEXT, created REAL, expires REAL,
  signature TEXT, text TEXT, hits INTEGER DEFAULT 1, source_session TEXT);
CREATE INDEX IF NOT EXISTS mem_user ON memories(user_id);
CREATE TABLE IF NOT EXISTS feedback(id TEXT PRIMARY KEY, session_id TEXT, ts REAL, rating INTEGER, comment TEXT);
"""


class Store:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path or config.DATA_DIR / "opspilot.db")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.lock = threading.Lock()

    def _x(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self.lock:
            return self.db.execute(sql, args)

    # ---- sessions ----
    def new_session(self, user_id: str, alert: str, variant: str) -> str:
        sid = uuid.uuid4().hex[:12]
        now = time.time()
        self._x("INSERT INTO sessions VALUES(?,?,?,?,?,?,?,?)", (sid, user_id, now, now, "running", variant, alert, "{}"))
        return sid

    def save_state(self, sid: str, status: str, state: dict) -> None:
        self._x("UPDATE sessions SET status=?, state=?, updated=? WHERE id=?",
                (status, json.dumps(state, default=str), time.time(), sid))

    def get_session(self, sid: str) -> Optional[dict]:
        r = self._x("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["state"] = json.loads(d["state"] or "{}")
        return d

    def list_sessions(self, user_id: Optional[str] = None, limit: int = 30) -> list[dict]:
        q, a = "SELECT id,user_id,created,status,variant,alert FROM sessions", ()
        if user_id:
            q, a = q + " WHERE user_id=?", (user_id,)
        return [dict(r) for r in self._x(q + " ORDER BY created DESC LIMIT ?", a + (limit,)).fetchall()]

    # ---- audit (hash chain: each row commits to the previous one) ----
    def audit(self, session_id: str, user_id: str, actor: str, event: str, payload: Any) -> None:
        body = json.dumps(payload, default=str, sort_keys=True)[:8000]
        with self.lock:
            prev = self.db.execute("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
            prev_h = prev[0] if prev else "GENESIS"
            ts = time.time()
            h = hashlib.sha256(f"{prev_h}|{ts}|{session_id}|{actor}|{event}|{body}".encode()).hexdigest()
            self.db.execute("INSERT INTO audit(ts,session_id,user_id,actor,event,payload,prev_hash,hash) VALUES(?,?,?,?,?,?,?,?)",
                            (ts, session_id, user_id, actor, event, body, prev_h, h))

    def audit_log(self, session_id: Optional[str] = None, limit: int = 200) -> list[dict]:
        q, a = "SELECT * FROM audit", ()
        if session_id:
            q, a = q + " WHERE session_id=?", (session_id,)
        return [dict(r) for r in self._x(q + " ORDER BY seq DESC LIMIT ?", a + (limit,)).fetchall()]

    def verify_audit_chain(self) -> dict:
        prev, n = "GENESIS", 0
        for r in self._x("SELECT * FROM audit ORDER BY seq").fetchall():
            h = hashlib.sha256(f"{prev}|{r['ts']}|{r['session_id']}|{r['actor']}|{r['event']}|{r['payload']}".encode()).hexdigest()
            if r["prev_hash"] != prev or r["hash"] != h:
                return {"ok": False, "broken_at_seq": r["seq"], "checked": n}
            prev, n = h, n + 1
        return {"ok": True, "checked": n}

    # ---- approvals ----
    def create_approval(self, session_id: str, tool: str, args: dict, risk: str, rationale: str) -> str:
        aid = uuid.uuid4().hex[:10]
        self._x("INSERT INTO approvals VALUES(?,?,?,?,?,?,?,?,?,?)",
                (aid, session_id, time.time(), tool, json.dumps(args), risk, "pending", None, None, rationale))
        return aid

    def decide_approval(self, aid: str, approved: bool, user: str) -> Optional[dict]:
        self._x("UPDATE approvals SET status=?, decided_by=?, decided_at=? WHERE id=? AND status='pending'",
                ("approved" if approved else "rejected", user, time.time(), aid))
        r = self._x("SELECT * FROM approvals WHERE id=?", (aid,)).fetchone()
        return dict(r) if r else None

    def pending_approvals(self) -> list[dict]:
        return [dict(r) for r in self._x("SELECT * FROM approvals WHERE status='pending' ORDER BY created DESC").fetchall()]

    # ---- escalations ----
    def escalate(self, session_id: str, severity: str, summary: str, reason: str, context: dict) -> str:
        eid = uuid.uuid4().hex[:10]
        self._x("INSERT INTO escalations(id,session_id,ts,severity,summary,reason,context) VALUES(?,?,?,?,?,?,?)",
                (eid, session_id, time.time(), severity, summary, reason, json.dumps(context, default=str)))
        return eid

    def escalations(self, limit: int = 30) -> list[dict]:
        return [dict(r) for r in self._x("SELECT * FROM escalations ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()]

    # ---- feedback ----
    def feedback(self, session_id: str, rating: int, comment: str) -> None:
        self._x("INSERT INTO feedback VALUES(?,?,?,?,?)", (uuid.uuid4().hex[:10], session_id, time.time(), rating, comment))

    def feedback_list(self) -> list[dict]:
        return [dict(r) for r in self._x("SELECT * FROM feedback ORDER BY ts DESC").fetchall()]

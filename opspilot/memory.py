"""Episodic incident memory (C6) with explicit write and expiry policy and per-user isolation (C12).

WRITE policy  - a memory is written only when ALL hold:
                  * the incident reached a verified outcome (action approved+executed, or explicit
                    operator thumbs-up), never from a raw model guess
                  * diagnosis confidence >= 0.7
                  * the text passes the injection scanner (no poisoned content gets persisted)
                  * same root-cause signature already stored -> bump `hits` and refresh TTL, no duplicate
EXPIRY policy - TTL 30 days (refreshed on reuse); max 100 memories per user (oldest evicted first).
ISOLATION     - every read/write is scoped by user_id; there is no cross-user query path.
"""
from __future__ import annotations

import time
import uuid
from typing import Optional

from opspilot.guards import redact_pii, scan_injection
from opspilot.store import Store

TTL_S = 30 * 24 * 3600
MAX_PER_USER = 100
MIN_CONFIDENCE = 0.7


class IncidentMemory:
    def __init__(self, store: Store):
        self.s = store

    def write(self, user_id: str, session_id: str, signature: str, text: str, confidence: float,
              verified: bool) -> dict:
        if not verified:
            return {"written": False, "why": "outcome not verified"}
        if confidence < MIN_CONFIDENCE:
            return {"written": False, "why": f"confidence {confidence:.2f} < {MIN_CONFIDENCE}"}
        if scan_injection(text):
            return {"written": False, "why": "content failed injection scan"}
        text = redact_pii(text)[:600]
        now = time.time()
        row = self.s._x("SELECT id FROM memories WHERE user_id=? AND signature=?", (user_id, signature)).fetchone()
        if row:
            self.s._x("UPDATE memories SET hits=hits+1, expires=?, text=? WHERE id=?", (now + TTL_S, text, row[0]))
            return {"written": True, "updated": row[0]}
        mid = uuid.uuid4().hex[:10]
        self.s._x("INSERT INTO memories VALUES(?,?,?,?,?,?,?,?)",
                  (mid, user_id, now, now + TTL_S, signature, text, 1, session_id))
        self._evict(user_id)
        return {"written": True, "id": mid}

    def _evict(self, user_id: str) -> None:
        self.s._x("DELETE FROM memories WHERE expires < ?", (time.time(),))
        self.s._x("""DELETE FROM memories WHERE user_id=? AND id NOT IN
                     (SELECT id FROM memories WHERE user_id=? ORDER BY created DESC LIMIT ?)""",
                  (user_id, user_id, MAX_PER_USER))

    def recall(self, user_id: str, query_terms: list[str], k: int = 2) -> list[dict]:
        """Keyword recall over the caller's OWN unexpired memories only."""
        rows = self.s._x("SELECT * FROM memories WHERE user_id=? AND expires > ?", (user_id, time.time())).fetchall()
        terms = {t.lower() for t in query_terms if t}
        scored = []
        for r in rows:
            words = set((r["signature"] + " " + r["text"]).lower().replace(",", " ").split())
            s = len(terms & words)
            if s:
                scored.append((s, r["hits"], dict(r)))
        scored.sort(key=lambda x: (-x[0], -x[1]))
        return [{"memory_id": d["id"], "text": d["text"], "seen_times": d["hits"]} for _, _, d in scored[:k]]

    def forget_user(self, user_id: str) -> int:
        return self.s._x("DELETE FROM memories WHERE user_id=?", (user_id,)).rowcount

    def list(self, user_id: str) -> list[dict]:
        return [dict(r) for r in self.s._x("SELECT id,created,expires,signature,text,hits FROM memories WHERE user_id=?",
                                           (user_id,)).fetchall()]

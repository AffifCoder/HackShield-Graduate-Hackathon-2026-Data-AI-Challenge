"""Review queue: claims the system did not decide alone wait for a human.

A claim routed to human or fraud review is queued with its trace, so the
claims handler can open it, then approve, refuse or ask for more documents
with a written reason. Stored in SQLite under ``results/web/`` (git-ignored).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ACTIONS = {"approve": "Approuvé", "refuse": "Refusé", "more_info": "Pièces demandées"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_id TEXT NOT NULL,
    title TEXT NOT NULL,
    route TEXT NOT NULL,
    decision TEXT,
    fraud_score REAL,
    explanation TEXT,
    reasons TEXT,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    note TEXT,
    decided_at TEXT,
    trace TEXT NOT NULL,
    paths TEXT NOT NULL
)
"""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


class ReviewQueue:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.execute(_SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def enqueue(self, title: str, trace: Dict[str, Any], paths: List[str]) -> Optional[int]:
        """Queue a claim sent to review; returns its id (None if decided automatically).
        Running the same claim again refreshes its pending entry instead of adding one."""
        d = trace.get("decision")
        route = d["route"] if d else "human_review"
        if route == "automatic":
            return None
        row = (trace["claim_id"], title, route, d["decision"] if d else None,
               trace["fraud"]["score"], d["explanation"] if d else "; ".join(trace.get("errors", [])),
               json.dumps(d["review_reasons"] if d else []), _now(),
               json.dumps(trace), json.dumps(paths))
        with self._conn() as c:
            old = c.execute("SELECT id FROM reviews WHERE claim_id=? AND title=? AND status='pending'",
                            (trace["claim_id"], title)).fetchone()
            if old:
                c.execute("UPDATE reviews SET claim_id=?, title=?, route=?, decision=?, fraud_score=?, "
                          "explanation=?, reasons=?, created_at=?, trace=?, paths=? WHERE id=?",
                          row + (old["id"],))
                return old["id"]
            cur = c.execute("INSERT INTO reviews (claim_id, title, route, decision, fraud_score, "
                            "explanation, reasons, created_at, trace, paths) VALUES (?,?,?,?,?,?,?,?,?,?)", row)
            return cur.lastrowid

    def list(self) -> List[Dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute("SELECT id, claim_id, title, route, decision, fraud_score, explanation, "
                             "reasons, created_at, status, note, decided_at FROM reviews "
                             "ORDER BY status != 'pending', id DESC").fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["reasons"] = json.loads(item["reasons"] or "[]")
            item["status_label"] = ACTIONS.get(item["status"], "En attente")
            out.append(item)
        return out

    def get(self, review_id: int) -> Optional[Dict[str, Any]]:
        with self._conn() as c:
            r = c.execute("SELECT trace, paths, title FROM reviews WHERE id=?", (review_id,)).fetchone()
        if not r:
            return None
        return {"trace": json.loads(r["trace"]), "paths": json.loads(r["paths"]), "title": r["title"]}

    def decide(self, review_id: int, action: str, note: str) -> bool:
        """Record the handler's decision; refused if already decided."""
        if action not in ACTIONS:
            raise ValueError(f"unknown action {action!r}")
        with self._conn() as c:
            cur = c.execute("UPDATE reviews SET status=?, note=?, decided_at=? WHERE id=? AND status='pending'",
                            (action, note, _now(), review_id))
            return cur.rowcount == 1

    def clear(self) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM reviews")

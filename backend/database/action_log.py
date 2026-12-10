"""
ADA Mark VII — SQLite Action Audit Log & Undo Metadata Store.
Records every routed action with execution_id, risk tier, verification status,
and serialized pre-action state for reversible actions.
"""

from contextlib import contextmanager
import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


DEFAULT_AUDIT_DB = Path.home() / ".ada" / "action_audit.db"


class ActionAuditLog:
    """Thread-safe SQLite store for ADA action auditing and undo recovery."""

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = str(db_path or os.getenv("ADA_AUDIT_DB", "") or DEFAULT_AUDIT_DB)
        parent = os.path.dirname(os.path.abspath(self.db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self):
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS action_audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    execution_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    timestamp REAL NOT NULL,
                    intent TEXT,
                    app TEXT,
                    entity TEXT,
                    risk_tier TEXT DEFAULT 'AUTO',
                    status TEXT NOT NULL,
                    verification_status TEXT DEFAULT 'PENDING',
                    output_summary TEXT,
                    undo_type TEXT,
                    undo_payload_json TEXT,
                    undone_at REAL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_audit_ts ON action_audit_log(timestamp DESC)"
            )

    def log_action(
        self,
        execution_id: str,
        task_id: str,
        intent: str,
        app: str = "",
        entity: str = "",
        risk_tier: str = "AUTO",
        status: str = "attempted",
        verification_status: str = "PENDING",
        output_summary: str = "",
        undo_type: Optional[str] = None,
        undo_payload: Optional[Dict[str, Any]] = None,
    ) -> int:
        now = time.time()
        undo_json = json.dumps(undo_payload, ensure_ascii=False) if undo_payload else None
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO action_audit_log (
                    execution_id, task_id, timestamp, intent, app, entity,
                    risk_tier, status, verification_status, output_summary,
                    undo_type, undo_payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    execution_id,
                    task_id,
                    now,
                    intent,
                    app,
                    entity[:400],
                    risk_tier,
                    status,
                    verification_status,
                    (output_summary or "")[:1000],
                    undo_type,
                    undo_json,
                ),
            )
            return int(cur.lastrowid)

    def update_action(
        self,
        row_id: int,
        status: Optional[str] = None,
        verification_status: Optional[str] = None,
        output_summary: Optional[str] = None,
        undo_type: Optional[str] = None,
        undo_payload: Optional[Dict[str, Any]] = None,
    ):
        fields = []
        vals = []
        if status is not None:
            fields.append("status = ?")
            vals.append(status)
        if verification_status is not None:
            fields.append("verification_status = ?")
            vals.append(verification_status)
        if output_summary is not None:
            fields.append("output_summary = ?")
            vals.append(output_summary[:1000])
        if undo_type is not None:
            fields.append("undo_type = ?")
            vals.append(undo_type)
        if undo_payload is not None:
            fields.append("undo_payload_json = ?")
            vals.append(json.dumps(undo_payload, ensure_ascii=False))
        if not fields:
            return
        vals.append(row_id)
        with self._lock, self._connect() as conn:
            conn.execute(
                f"UPDATE action_audit_log SET {', '.join(fields)} WHERE id = ?",
                tuple(vals),
            )

    def get_recent(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM action_audit_log ORDER BY id DESC LIMIT ?",
                (max(1, min(500, limit)),),
            ).fetchall()
            out = []
            for r in rows:
                item = dict(r)
                if item.get("undo_payload_json"):
                    try:
                        item["undo_payload"] = json.loads(item["undo_payload_json"])
                    except Exception:
                        item["undo_payload"] = None
                out.append(item)
            return out

    def get_last_undoable(self) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM action_audit_log
                WHERE undo_type IS NOT NULL
                  AND undo_payload_json IS NOT NULL
                  AND undone_at IS NULL
                  AND status IN ('completed', 'verified')
                ORDER BY id DESC LIMIT 1
                """
            ).fetchone()
            if not row:
                return None
            item = dict(row)
            try:
                item["undo_payload"] = json.loads(item["undo_payload_json"])
            except Exception:
                item["undo_payload"] = {}
            return item

    def mark_undone(self, row_id: int):
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE action_audit_log SET status = 'undone', undone_at = ? WHERE id = ?",
                (time.time(), row_id),
            )

    def get_daily_stats(self, hours: float = 24.0) -> Dict[str, Any]:
        cutoff = time.time() - hours * 3600.0
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT intent, app, status, verification_status FROM action_audit_log WHERE timestamp >= ?",
                (cutoff,),
            ).fetchall()
        total = len(rows)
        completed = sum(1 for r in rows if r["status"] in ("completed", "verified"))
        failed = sum(1 for r in rows if r["status"] == "failed")
        undone = sum(1 for r in rows if r["status"] == "undone")
        by_intent: Dict[str, int] = {}
        for r in rows:
            k = (r["intent"] or r["app"] or "action").strip()
            by_intent[k] = by_intent.get(k, 0) + 1
        top_intents = sorted(by_intent.items(), key=lambda x: -x[1])[:5]
        return {
            "total": total,
            "completed": completed,
            "failed": failed,
            "undone": undone,
            "top_intents": [{"intent": k, "count": v} for k, v in top_intents],
        }


action_audit_log = ActionAuditLog()

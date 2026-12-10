"""
ADA Mark VII — Privacy-Filtered Window Observer & Encrypted Recall Store.
Captures active window titles and throttled WinRT OCR text only on stable window changes,
excluding sensitive applications (banking, password managers, incognito, .env files).
Encrypts captured OCR text at rest via CredentialsManager (Windows DPAPI / user key).
"""

import asyncio
from contextlib import contextmanager
import hashlib
import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from backend.core.logger import app_logger


DEFAULT_RECALL_DB = Path.home() / ".ada" / "recall_encrypted.db"

EXCLUDED_PROCESS_PATTERNS = (
    "keepass", "1password", "bitwarden", "lastpass", "dashlane", "enpass",
    "credential", "auth", "keychain",
)

EXCLUDED_TITLE_PATTERNS = (
    r"\binprivate\b",
    r"\bincognito\b",
    r"\bprivate browsing\b",
    r"\.env\b",
    r"\bpassword\b",
    r"\bpasscode\b",
    r"\blogin\b.*\bbank\b",
    r"\bhdfc\b|\bsbi\b|\bicici\b|\baxis\s*bank\b|\bnetbanking\b|\bpaypal\b|\bstripe\b",
    r"\bada mark vii\b",
)


class WindowObserver:
    """Observes foreground windows cleanly and maintains encrypted, expiring Recall history."""

    def __init__(
        self,
        db_path: Optional[str] = None,
        cooldown_seconds: float = 45.0,
        retention_days: int = 14,
    ):
        self.db_path = str(db_path or os.getenv("ADA_RECALL_DB", "") or DEFAULT_RECALL_DB)
        parent = os.path.dirname(os.path.abspath(self.db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self.cooldown_seconds = cooldown_seconds
        self.retention_days = retention_days
        self.paused: bool = False
        self.enabled: bool = os.getenv("ADA_ENABLE_RECALL", "1").strip().lower() not in ("0", "false", "no")
        self._lock = threading.Lock()
        self._last_title: str = ""
        self._last_capture_ts: float = 0.0
        self._last_text_hash: str = ""
        self._running: bool = False
        self._task: Optional[asyncio.Task] = None

        from backend.services.credentials import CredentialsManager
        self._crypto = CredentialsManager()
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
                CREATE TABLE IF NOT EXISTS recall_frames (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp REAL NOT NULL,
                    process_name TEXT,
                    window_title TEXT,
                    text_hash TEXT,
                    encrypted_text TEXT NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_recall_ts ON recall_frames(timestamp DESC)")

    @staticmethod
    def is_excluded_window(process_name: str, window_title: str) -> bool:
        p = (process_name or "").lower()
        t = (window_title or "").lower()
        if not t.strip():
            return True
        if any(ep in p for ep in EXCLUDED_PROCESS_PATTERNS):
            return True
        if any(re.search(pat, t, re.IGNORECASE) for pat in EXCLUDED_TITLE_PATTERNS):
            return True
        return False

    def record_snapshot(
        self,
        process_name: str,
        window_title: str,
        ocr_text: str,
        force: bool = False,
    ) -> Optional[int]:
        if self.paused or not self.enabled:
            return None
        if self.is_excluded_window(process_name, window_title):
            return None

        clean_text = " ".join((ocr_text or "").split())[:6000]
        if not clean_text or len(clean_text) < 12:
            return None

        now = time.time()
        digest = hashlib.sha256(clean_text.encode("utf-8", errors="replace")).hexdigest()
        with self._lock:
            if not force:
                if digest == self._last_text_hash:
                    return None
                if window_title == self._last_title and (now - self._last_capture_ts) < self.cooldown_seconds:
                    return None
            self._last_title = window_title
            self._last_capture_ts = now
            self._last_text_hash = digest

        enc_text = self._crypto.encrypt(clean_text)
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO recall_frames (timestamp, process_name, window_title, text_hash, encrypted_text)
                VALUES (?, ?, ?, ?, ?)
                """,
                (now, process_name, window_title[:300], digest, enc_text),
            )
            cutoff = now - (self.retention_days * 86400.0)
            conn.execute("DELETE FROM recall_frames WHERE timestamp < ?", (cutoff,))
            return int(cur.lastrowid)

    def search_recall(self, query: str = "", limit: int = 10) -> List[Dict[str, Any]]:
        """Decrypts non-expired records in memory and returns matching entries."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, timestamp, process_name, window_title, encrypted_text FROM recall_frames ORDER BY id DESC LIMIT 250"
            ).fetchall()

        terms = [t.lower() for t in re.findall(r"[a-zA-Z0-9_./:-]{2,}", query or "")]
        results: List[Dict[str, Any]] = []
        for r in rows:
            try:
                plain = self._crypto.decrypt(r["encrypted_text"])
            except Exception:
                continue
            hay = f"{r['process_name'] or ''} {r['window_title'] or ''} {plain}".lower()
            if terms and not any(t in hay for t in terms):
                continue
            results.append({
                "id": r["id"],
                "timestamp": r["timestamp"],
                "process_name": r["process_name"],
                "window_title": r["window_title"],
                "snippet": plain[:420],
            })
            if len(results) >= limit:
                break
        return results

    def delete_record(self, record_id: Optional[int] = None) -> int:
        with self._lock, self._connect() as conn:
            if record_id is None:
                cur = conn.execute("DELETE FROM recall_frames")
                return cur.rowcount
            cur = conn.execute("DELETE FROM recall_frames WHERE id = ?", (record_id,))
            return cur.rowcount

    def pause(self, state: bool = True):
        self.paused = state

    def status(self) -> Dict[str, Any]:
        with self._lock, self._connect() as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM recall_frames").fetchone()[0]
        return {
            "enabled": self.enabled,
            "paused": self.paused,
            "running": self._running,
            "stored_records": cnt,
            "retention_days": self.retention_days,
            "last_window": self._last_title,
        }

    async def observe_once(self) -> Optional[int]:
        if self.paused or not self.enabled:
            return None
        from backend.core.focus_shield import focus_shield
        proc, title, _ = await asyncio.to_thread(focus_shield.get_foreground_info)
        if not title or self.is_excluded_window(proc, title):
            return None
        now = time.time()
        if title == self._last_title and (now - self._last_capture_ts) < self.cooldown_seconds:
            return None
        if focus_shield.mode == "gaming":
            return None

        try:
            from backend.vision.capture import ScreenCaptureManager
            from backend.vision.analysis import OCRManager
            png_bytes = await asyncio.to_thread(ScreenCaptureManager().capture_full_screen)
            ocr_res = await OCRManager().extract(png_bytes)
            text = getattr(ocr_res, "full_text", "") or ""
            row_id = await asyncio.to_thread(self.record_snapshot, proc, title, text)
            try:
                from backend.proactive.repetition_watcher import repetition_watcher
                kind = "browser_nav" if proc and any(b in proc.lower() for b in ("chrome", "msedge", "brave", "firefox")) else "window_switch"
                repetition_watcher.record_event(kind=kind, app=proc or "desktop", title=title, detail=text[:120])
            except Exception:
                pass
            return row_id
        except Exception as e:
            app_logger.debug(f"[WindowObserver] Observe notice: {e}")
            return None

    async def _loop(self, interval_seconds: float = 8.0):
        while self._running:
            try:
                await self.observe_once()
            except asyncio.CancelledError:
                break
            except Exception:
                pass
            await asyncio.sleep(interval_seconds)

    def start(self, interval_seconds: float = 8.0):
        if self._running or not self.enabled:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(interval_seconds=interval_seconds))

    async def stop(self):
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except BaseException:
                pass
        self._task = None


window_observer = WindowObserver()

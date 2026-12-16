"""Durable OCR job queue and database-backed SessionStore (Phase C — Task C4).

Replaces ephemeral in-memory _OCR_JOBS and file-backed .sessions/*.json for multi-worker
production deployments while remaining 100% compatible with local SQLite.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from notice2action.storage.backend import adapt_sql

OCR_JOB_STATUSES = frozenset({"pending", "running", "completed", "failed", "retryable"})

SQLITE_PHASE_C4_DDL: Tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS ocr_jobs (
        id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL,
        idempotency_key TEXT UNIQUE,
        filename TEXT NOT NULL,
        storage_key TEXT,
        target_lang TEXT NOT NULL DEFAULT 'auto',
        enhance_contrast INTEGER NOT NULL DEFAULT 1,
        engine TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        attempts INTEGER NOT NULL DEFAULT 0,
        max_attempts INTEGER NOT NULL DEFAULT 3,
        worker_id TEXT,
        result_json TEXT,
        error_message TEXT,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        started_at REAL,
        completed_at REAL,
        expires_at REAL
    );
    """.strip(),
    "CREATE INDEX IF NOT EXISTS idx_ocr_jobs_status_created ON ocr_jobs(status, created_at);",
    "CREATE INDEX IF NOT EXISTS idx_ocr_jobs_owner ON ocr_jobs(owner_id);",
    """
    CREATE TABLE IF NOT EXISTS analysis_sessions (
        session_id TEXT PRIMARY KEY,
        owner_id TEXT,
        state_json TEXT NOT NULL,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        expires_at REAL
    );
    """.strip(),
    "CREATE INDEX IF NOT EXISTS idx_analysis_sessions_owner ON analysis_sessions(owner_id);",
    "CREATE INDEX IF NOT EXISTS idx_analysis_sessions_expires ON analysis_sessions(expires_at);",
)

POSTGRES_PHASE_C4_DDL: Tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS ocr_jobs (
        id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL,
        idempotency_key TEXT UNIQUE,
        filename TEXT NOT NULL,
        storage_key TEXT,
        target_lang TEXT NOT NULL DEFAULT 'auto',
        enhance_contrast BOOLEAN NOT NULL DEFAULT TRUE,
        engine TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        attempts INTEGER NOT NULL DEFAULT 0,
        max_attempts INTEGER NOT NULL DEFAULT 3,
        worker_id TEXT,
        result_json JSONB,
        error_message TEXT,
        created_at DOUBLE PRECISION NOT NULL,
        updated_at DOUBLE PRECISION NOT NULL,
        started_at DOUBLE PRECISION,
        completed_at DOUBLE PRECISION,
        expires_at DOUBLE PRECISION
    );
    """.strip(),
    "CREATE INDEX IF NOT EXISTS idx_ocr_jobs_status_created ON ocr_jobs(status, created_at);",
    "CREATE INDEX IF NOT EXISTS idx_ocr_jobs_owner ON ocr_jobs(owner_id);",
    """
    CREATE TABLE IF NOT EXISTS analysis_sessions (
        session_id TEXT PRIMARY KEY,
        owner_id TEXT,
        state_json JSONB NOT NULL,
        created_at DOUBLE PRECISION NOT NULL,
        updated_at DOUBLE PRECISION NOT NULL,
        expires_at DOUBLE PRECISION
    );
    """.strip(),
    "CREATE INDEX IF NOT EXISTS idx_analysis_sessions_owner ON analysis_sessions(owner_id);",
    "CREATE INDEX IF NOT EXISTS idx_analysis_sessions_expires ON analysis_sessions(expires_at);",
)


@dataclass(frozen=True)
class DurableOCRJob:
    id: str
    owner_id: str
    filename: str
    status: str
    attempts: int
    max_attempts: int
    target_lang: str
    enhance_contrast: bool
    engine: Optional[str]
    storage_key: Optional[str]
    worker_id: Optional[str]
    result: Optional[Dict[str, Any]]
    error_message: Optional[str]
    created_at: float
    updated_at: float
    completed_at: Optional[float]


def _row_to_job(row: Any) -> DurableOCRJob:
    raw_res = row["result_json"]
    if isinstance(raw_res, str):
        parsed_res = json.loads(raw_res) if raw_res else None
    else:
        parsed_res = raw_res
    return DurableOCRJob(
        id=row["id"],
        owner_id=row["owner_id"],
        filename=row["filename"],
        status=row["status"],
        attempts=int(row["attempts"]),
        max_attempts=int(row["max_attempts"]),
        target_lang=row["target_lang"],
        enhance_contrast=bool(row["enhance_contrast"]),
        engine=row["engine"],
        storage_key=row["storage_key"],
        worker_id=row["worker_id"],
        result=parsed_res,
        error_message=row["error_message"],
        created_at=float(row["created_at"]),
        updated_at=float(row["updated_at"]),
        completed_at=float(row["completed_at"]) if row["completed_at"] is not None else None,
    )


class DurableOCRJobQueue:
    """Database-backed OCR job queue supporting crash recovery, retries, and ownership isolation."""

    def __init__(self, db_manager: Any, ttl_seconds: int = 86400) -> None:
        self.db = db_manager
        self.ttl_seconds = ttl_seconds
        self._claim_lock = threading.Lock()
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        stmts = POSTGRES_PHASE_C4_DDL if getattr(self.db, "backend", "sqlite") == "postgresql" else SQLITE_PHASE_C4_DDL
        conn = self.db.get_connection()
        with conn:
            for stmt in stmts:
                conn.execute(stmt)

    def enqueue(
        self,
        owner_id: str,
        filename: str,
        target_lang: str = "auto",
        enhance_contrast: bool = True,
        engine: Optional[str] = None,
        storage_key: Optional[str] = None,
        max_attempts: int = 3,
        idempotency_key: Optional[str] = None,
    ) -> DurableOCRJob:
        now = time.time()
        conn = self.db.get_connection()
        if idempotency_key:
            existing = conn.execute(
                "SELECT * FROM ocr_jobs WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                if existing["owner_id"] != owner_id:
                    raise PermissionError("Idempotency key belongs to another user.")
                return _row_to_job(existing)

        job_id = str(uuid.uuid4())
        expires_at = now + self.ttl_seconds
        with conn:
            conn.execute(
                """
                INSERT INTO ocr_jobs (
                    id, owner_id, idempotency_key, filename, storage_key,
                    target_lang, enhance_contrast, engine, status, attempts,
                    max_attempts, created_at, updated_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', 0, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    owner_id,
                    idempotency_key,
                    filename,
                    storage_key,
                    target_lang,
                    bool(enhance_contrast),
                    engine,
                    max(1, int(max_attempts)),
                    now,
                    now,
                    expires_at,
                ),
            )
        row = conn.execute("SELECT * FROM ocr_jobs WHERE id = ?", (job_id,)).fetchone()
        return _row_to_job(row)

    def claim_next_job(self, worker_id: str) -> Optional[DurableOCRJob]:
        """Atomically claims one pending/retryable job (FOR UPDATE SKIP LOCKED on PostgreSQL)."""
        now = time.time()
        backend = getattr(self.db, "backend", "sqlite")
        if backend == "postgresql":
            conn = self.db.get_connection()
            with conn:
                row = conn.execute(
                    adapt_sql(
                        """
                        SELECT id FROM ocr_jobs
                        WHERE status IN ('pending', 'retryable')
                        ORDER BY created_at ASC
                        LIMIT 1
                        FOR UPDATE SKIP LOCKED
                        """,
                        "postgresql",
                    )
                ).fetchone()
                if not row:
                    return None
                job_id = row["id"]
                conn.execute(
                    """
                    UPDATE ocr_jobs
                    SET status = 'running', worker_id = ?, attempts = attempts + 1,
                        started_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (worker_id, now, now, job_id),
                )
                updated = conn.execute("SELECT * FROM ocr_jobs WHERE id = ?", (job_id,)).fetchone()
                return _row_to_job(updated) if updated else None

        with self._claim_lock:
            conn = self.db.get_connection()
            with conn:
                row = conn.execute(
                    """
                    SELECT id FROM ocr_jobs
                    WHERE status IN ('pending', 'retryable')
                    ORDER BY created_at ASC
                    LIMIT 1
                    """
                ).fetchone()
                if not row:
                    return None
                job_id = row["id"]
                cur = conn.execute(
                    """
                    UPDATE ocr_jobs
                    SET status = 'running', worker_id = ?, attempts = attempts + 1,
                        started_at = ?, updated_at = ?
                    WHERE id = ? AND status IN ('pending', 'retryable')
                    """,
                    (worker_id, now, now, job_id),
                )
                if cur.rowcount == 0:
                    return None
                updated = conn.execute("SELECT * FROM ocr_jobs WHERE id = ?", (job_id,)).fetchone()
                return _row_to_job(updated) if updated else None

    def complete_job(self, job_id: str, result: Dict[str, Any]) -> bool:
        now = time.time()
        conn = self.db.get_connection()
        with conn:
            cur = conn.execute(
                """
                UPDATE ocr_jobs
                SET status = 'completed', result_json = ?, error_message = NULL,
                    completed_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (json.dumps(result, ensure_ascii=False), now, now, job_id),
            )
            return cur.rowcount > 0

    def fail_job(self, job_id: str, error_message: str, retryable: bool = False) -> Optional[str]:
        now = time.time()
        safe_err = (error_message or "OCR processing failed.")[:500]
        conn = self.db.get_connection()
        with conn:
            row = conn.execute("SELECT attempts, max_attempts FROM ocr_jobs WHERE id = ?", (job_id,)).fetchone()
            if not row:
                return None
            attempts = int(row["attempts"])
            max_attempts = int(row["max_attempts"])
            new_status = "retryable" if (retryable and attempts < max_attempts) else "failed"
            completed_at = None if new_status == "retryable" else now
            conn.execute(
                """
                UPDATE ocr_jobs
                SET status = ?, error_message = ?, worker_id = NULL,
                    completed_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_status, safe_err, completed_at, now, job_id),
            )
            return new_status

    def recover_abandoned_jobs(self, stale_after_seconds: float = 300.0, now: Optional[float] = None) -> Dict[str, int]:
        """Re-queues stale 'running' jobs after worker crash/restart (marks 'failed' once exhausted)."""
        ts = time.time() if now is None else now
        cutoff = ts - stale_after_seconds
        requeued = 0
        exhausted = 0
        conn = self.db.get_connection()
        with conn:
            rows = conn.execute(
                "SELECT id, attempts, max_attempts FROM ocr_jobs WHERE status = 'running' AND started_at <= ?",
                (cutoff,),
            ).fetchall()
            for r in rows:
                if int(r["attempts"]) < int(r["max_attempts"]):
                    conn.execute(
                        "UPDATE ocr_jobs SET status = 'retryable', worker_id = NULL, updated_at = ? WHERE id = ?",
                        (ts, r["id"]),
                    )
                    requeued += 1
                else:
                    conn.execute(
                        """
                        UPDATE ocr_jobs
                        SET status = 'failed', worker_id = NULL, error_message = 'Job abandoned after max retries.',
                            completed_at = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (ts, ts, r["id"]),
                    )
                    exhausted += 1
        return {"requeued": requeued, "exhausted": exhausted}

    def get_job_for_owner(self, job_id: str, owner_id: str) -> Optional[DurableOCRJob]:
        conn = self.db.get_connection()
        row = conn.execute("SELECT * FROM ocr_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            return None
        if row["owner_id"] != owner_id:
            raise PermissionError("Access denied: OCR job belongs to another user.")
        return _row_to_job(row)

    def cleanup_expired_jobs(self, now: Optional[float] = None) -> int:
        ts = time.time() if now is None else now
        conn = self.db.get_connection()
        with conn:
            cur = conn.execute(
                "DELETE FROM ocr_jobs WHERE expires_at IS NOT NULL AND expires_at <= ? AND status IN ('completed', 'failed')",
                (ts,),
            )
            return max(0, cur.rowcount)


class DurableSessionStore:
    """Multi-worker-safe DB-backed session store compatible with SQLite and PostgreSQL."""

    def __init__(self, db_manager: Any, ttl_seconds: int = 86400) -> None:
        self.db = db_manager
        self.ttl_seconds = ttl_seconds
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        stmts = POSTGRES_PHASE_C4_DDL if getattr(self.db, "backend", "sqlite") == "postgresql" else SQLITE_PHASE_C4_DDL
        conn = self.db.get_connection()
        with conn:
            for stmt in stmts:
                conn.execute(stmt)

    def create_session(self, initial_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        data = dict(initial_data or {})
        session_id = data.get("session_id") or str(uuid.uuid4())
        owner_id = data.get("owner_id") or (
            data.get("metadata", {}).get("owner_id") if isinstance(data.get("metadata"), dict) else None
        )
        now = time.time()
        expires_at = now + self.ttl_seconds
        data["session_id"] = session_id
        data.setdefault("created_at", now)
        data["updated_at"] = now
        conn = self.db.get_connection()
        with conn:
            conn.execute(
                """
                INSERT INTO analysis_sessions (session_id, owner_id, state_json, created_at, updated_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    state_json = excluded.state_json,
                    updated_at = excluded.updated_at,
                    expires_at = excluded.expires_at
                """,
                (session_id, owner_id, json.dumps(data, ensure_ascii=False), data["created_at"], now, expires_at),
            )
        return data

    def get_session(self, session_id: str, owner_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        if not session_id:
            return None
        now = time.time()
        conn = self.db.get_connection()
        row = conn.execute("SELECT * FROM analysis_sessions WHERE session_id = ?", (session_id,)).fetchone()
        if not row:
            return None
        if row["expires_at"] is not None and float(row["expires_at"]) <= now:
            self.delete_session(session_id)
            return None
        if owner_id is not None and row["owner_id"] != owner_id:
            raise PermissionError("Access denied: session belongs to another user.")
        raw = row["state_json"]
        return json.loads(raw) if isinstance(raw, str) else dict(raw)

    def update_session(self, session_id: str, updates: Dict[str, Any], owner_id: Optional[str] = None) -> Dict[str, Any]:
        current = self.get_session(session_id, owner_id=owner_id) or {"session_id": session_id, "owner_id": owner_id}
        current.update(updates)
        current["updated_at"] = time.time()
        return self.create_session(current)

    def delete_session(self, session_id: str) -> bool:
        conn = self.db.get_connection()
        with conn:
            cur = conn.execute("DELETE FROM analysis_sessions WHERE session_id = ?", (session_id,))
            return cur.rowcount > 0

    def cleanup_expired_sessions(self, now: Optional[float] = None) -> int:
        ts = time.time() if now is None else now
        conn = self.db.get_connection()
        with conn:
            cur = conn.execute(
                "DELETE FROM analysis_sessions WHERE expires_at IS NOT NULL AND expires_at <= ?",
                (ts,),
            )
            return max(0, cur.rowcount)

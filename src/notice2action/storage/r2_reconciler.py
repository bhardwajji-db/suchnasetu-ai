"""R2 upload retry, persistent sync tracking, and reconciliation (Phase C — Task C5).

Guarantees:
- Bounded exponential backoff for transient R2 upload failures.
- Persistent status ledger (`r2_sync_records`) compatible with SQLite & PostgreSQL.
- SHA-256 verification before upload.
- Never deletes valid local original files on success or failure.
"""

from __future__ import annotations

import hashlib
import logging
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

logger = logging.getLogger("notice2action.r2_reconciler")

SQLITE_R2_SYNC_DDL: Tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS r2_sync_records (
        remote_key TEXT PRIMARY KEY,
        local_path TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        content_type TEXT NOT NULL DEFAULT 'application/octet-stream',
        status TEXT NOT NULL DEFAULT 'pending',
        attempts INTEGER NOT NULL DEFAULT 0,
        max_attempts INTEGER NOT NULL DEFAULT 3,
        last_error TEXT,
        next_retry_at REAL,
        synced_at REAL,
        updated_at REAL NOT NULL
    );
    """.strip(),
    "CREATE INDEX IF NOT EXISTS idx_r2_sync_status ON r2_sync_records(status, next_retry_at);",
)

POSTGRES_R2_SYNC_DDL: Tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS r2_sync_records (
        remote_key TEXT PRIMARY KEY,
        local_path TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        content_type TEXT NOT NULL DEFAULT 'application/octet-stream',
        status TEXT NOT NULL DEFAULT 'pending',
        attempts INTEGER NOT NULL DEFAULT 0,
        max_attempts INTEGER NOT NULL DEFAULT 3,
        last_error TEXT,
        next_retry_at DOUBLE PRECISION,
        synced_at DOUBLE PRECISION,
        updated_at DOUBLE PRECISION NOT NULL
    );
    """.strip(),
    "CREATE INDEX IF NOT EXISTS idx_r2_sync_status ON r2_sync_records(status, next_retry_at);",
)


def compute_file_sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


class R2Reconciler:
    """Tracks R2 upload sync state, executes bounded retries, and reconciles pending files."""

    def __init__(self, db_manager: Any, storage_sync: Any, default_max_attempts: int = 3) -> None:
        self.db = db_manager
        self.storage_sync = storage_sync
        self.default_max_attempts = max(1, default_max_attempts)
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        stmts = POSTGRES_R2_SYNC_DDL if getattr(self.db, "backend", "sqlite") == "postgresql" else SQLITE_R2_SYNC_DDL
        conn = self.db.get_connection()
        with conn:
            for stmt in stmts:
                conn.execute(stmt)

    def sync_file_with_retry(
        self,
        local_path: Path,
        remote_key: str,
        content_type: str = "application/octet-stream",
        expected_sha256: Optional[str] = None,
        max_attempts: Optional[int] = None,
        base_delay_s: float = 0.05,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> Dict[str, Any]:
        """Uploads local_path to remote_key with SHA-256 verification and bounded exponential backoff.

        Never deletes local_path regardless of outcome.
        """
        path = Path(local_path)
        if not path.is_file():
            return {"status": "missing_local", "remote_key": remote_key, "attempts": 0}

        actual_sha = compute_file_sha256(path)
        if expected_sha256 and actual_sha.lower() != expected_sha256.strip().lower():
            logger.error("SHA-256 mismatch before R2 upload for %s", remote_key)
            return {"status": "sha256_mismatch", "remote_key": remote_key, "attempts": 0}

        max_tries = max(1, max_attempts or self.default_max_attempts)
        now = time.time()
        conn = self.db.get_connection()
        with conn:
            conn.execute(
                """
                INSERT INTO r2_sync_records (
                    remote_key, local_path, sha256, content_type, status,
                    attempts, max_attempts, updated_at
                ) VALUES (?, ?, ?, ?, 'pending', 0, ?, ?)
                ON CONFLICT(remote_key) DO UPDATE SET
                    local_path = excluded.local_path,
                    sha256 = excluded.sha256,
                    content_type = excluded.content_type,
                    max_attempts = excluded.max_attempts,
                    updated_at = excluded.updated_at
                """,
                (remote_key, str(path), actual_sha, content_type, max_tries, now),
            )

        last_err: Optional[str] = None
        for attempt in range(1, max_tries + 1):
            try:
                ok = bool(self.storage_sync.upload_file(path, remote_key, content_type=content_type))
                if ok:
                    done_ts = time.time()
                    with conn:
                        conn.execute(
                            """
                            UPDATE r2_sync_records
                            SET status = 'synced', attempts = ?, last_error = NULL,
                                next_retry_at = NULL, synced_at = ?, updated_at = ?
                            WHERE remote_key = ?
                            """,
                            (attempt, done_ts, done_ts, remote_key),
                        )
                    return {"status": "synced", "remote_key": remote_key, "sha256": actual_sha, "attempts": attempt}
                last_err = "R2 upload returned False"
            except Exception as exc:
                last_err = str(exc)[:300]

            if attempt < max_tries:
                delay = base_delay_s * (2 ** (attempt - 1))
                sleep_fn(delay)

        fail_ts = time.time()
        next_retry = fail_ts + max(1.0, base_delay_s * (2 ** max_tries))
        with conn:
            conn.execute(
                """
                UPDATE r2_sync_records
                SET status = 'failed', attempts = ?, last_error = ?,
                    next_retry_at = ?, updated_at = ?
                WHERE remote_key = ?
                """,
                (max_tries, last_err, next_retry, fail_ts, remote_key),
            )
        logger.warning(
            "R2 upload failed after %d attempts for %s (local file preserved): %s",
            max_tries,
            remote_key,
            last_err,
            extra={"event": "r2_reconcile_failed", "remote_key": remote_key, "attempts": max_tries},
        )
        return {"status": "failed", "remote_key": remote_key, "sha256": actual_sha, "attempts": max_tries, "error": last_err}

    def reconcile_pending(
        self,
        limit: int = 50,
        now: Optional[float] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> Dict[str, int]:
        """Retries due 'pending'/'failed' uploads and reports outcome counts."""
        ts = time.time() if now is None else now
        conn = self.db.get_connection()
        rows = conn.execute(
            """
            SELECT remote_key, local_path, sha256, content_type, max_attempts
            FROM r2_sync_records
            WHERE status IN ('pending', 'failed')
              AND (next_retry_at IS NULL OR next_retry_at <= ?)
            ORDER BY updated_at ASC
            LIMIT ?
            """,
            (ts, limit),
        ).fetchall()

        stats = {"checked": 0, "synced": 0, "failed": 0, "missing_local": 0}
        for r in rows:
            stats["checked"] += 1
            res = self.sync_file_with_retry(
                Path(r["local_path"]),
                r["remote_key"],
                content_type=r["content_type"],
                expected_sha256=r["sha256"],
                max_attempts=int(r["max_attempts"]),
                base_delay_s=0.0,
                sleep_fn=sleep_fn,
            )
            status = res["status"]
            if status in stats:
                stats[status] += 1
            else:
                stats["failed"] += 1
        return stats

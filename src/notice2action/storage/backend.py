"""Dual SQLite / PostgreSQL storage foundation for SuchnaSetu AI (Phase C — Task C1).

Provides:
- Safe backend resolution defaulting strictly to SQLite unless DATABASE_URL is postgresql:// or postgres://.
- Quote/comment-aware SQL dialect helpers (? -> %s, INSERT OR IGNORE -> ON CONFLICT DO NOTHING).
- PostgreSQL DDL mirroring all 20 existing SQLite tables and 28 indexes (plus case-insensitive email index).
- Lazy optional wrapper for psycopg_pool.ConnectionPool (does not require psycopg for local SQLite usage).

NOTE: This module does NOT alter DatabaseManager wiring or execute any migrations (see Task C2 / C3).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Literal, Optional, Tuple

StorageBackendKind = Literal["sqlite", "postgresql"]

_POSTGRES_SCHEMES = ("postgresql://", "postgres://", "postgresql+psycopg://")
_SQLITE_SCHEMES = ("sqlite://", "sqlite3://")

EXPECTED_TABLE_NAMES: Tuple[str, ...] = (
    "analyses",
    "app_settings",
    "auth_tokens",
    "checklist_items",
    "demo_registry",
    "documents",
    "human_review_items",
    "ocr_test_records",
    "qa_interactions",
    "rate_limits",
    "revision_comparisons",
    "saved_notices",
    "schema_migrations",
    "sessions",
    "user_activities",
    "user_checklist_progress",
    "user_confirmations",
    "user_notifications",
    "user_preferences",
    "users",
)


def resolve_storage_backend(database_url: Optional[str] = None) -> StorageBackendKind:
    """Resolves the active storage backend from DATABASE_URL.

    Defaults to 'sqlite' when unset, empty, or using a sqlite:// scheme so local
    development and offline test suites never depend on PostgreSQL.
    """
    raw = (os.getenv("DATABASE_URL", "") if database_url is None else database_url).strip()
    if not raw:
        return "sqlite"
    lowered = raw.lower()
    if lowered.startswith(_SQLITE_SCHEMES):
        return "sqlite"
    if lowered.startswith(_POSTGRES_SCHEMES):
        return "postgresql"
    raise ValueError(
        f"Unsupported DATABASE_URL scheme '{raw.split(':', 1)[0]}'. "
        "Expected 'sqlite://', 'postgresql://', or 'postgres://'."
    )


def translate_sql_placeholders(sql: str, backend: StorageBackendKind) -> str:
    """Translates SQLite '?' positional placeholders to PostgreSQL '%s'.

    Respects single-quoted string literals (with '' escaping), double-quoted
    identifiers, and SQL line/block comments so literal '?' characters are untouched.
    """
    if backend != "postgresql" or ("?" not in sql and "%" not in sql):
        return sql

    out: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        # Single-quoted string literal (escape literal '%' -> '%%' for psycopg)
        if ch == "'":
            out.append(ch)
            i += 1
            while i < n:
                c = sql[i]
                if c == "%":
                    out.append("%%")
                    i += 1
                    continue
                out.append(c)
                if c == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        out.append(sql[i + 1])
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        # Double-quoted identifier
        if ch == '"':
            out.append(ch)
            i += 1
            while i < n:
                c = sql[i]
                out.append(c)
                if c == '"':
                    if i + 1 < n and sql[i + 1] == '"':
                        out.append(sql[i + 1])
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        # Line comment: -- ... \n
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            end = sql.find("\n", i)
            if end == -1:
                out.append(sql[i:])
                break
            out.append(sql[i : end + 1])
            i = end + 1
            continue
        # Block comment: /* ... */
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            end = sql.find("*/", i + 2)
            if end == -1:
                out.append(sql[i:])
                break
            out.append(sql[i : end + 2])
            i = end + 2
            continue
        # Parameter placeholder outside quotes/comments
        if ch == "?":
            out.append("%s")
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def translate_insert_or_ignore(sql: str, backend: StorageBackendKind) -> str:
    """Translates SQLite 'INSERT OR IGNORE INTO' to PostgreSQL 'INSERT INTO ... ON CONFLICT DO NOTHING'."""
    if backend != "postgresql":
        return sql
    if not re.match(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\b", sql, flags=re.IGNORECASE):
        return sql
    converted = re.sub(
        r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\b",
        "INSERT INTO",
        sql,
        count=1,
        flags=re.IGNORECASE,
    )
    if re.search(r"\bON\s+CONFLICT\b", converted, flags=re.IGNORECASE):
        return converted
    stripped = converted.rstrip()
    if stripped.endswith(";"):
        return stripped[:-1].rstrip() + " ON CONFLICT DO NOTHING;"
    return stripped + " ON CONFLICT DO NOTHING"


def adapt_sql(sql: str, backend: StorageBackendKind) -> str:
    """Applies dialect translation (INSERT OR IGNORE + placeholders) for the target backend."""
    if backend == "sqlite":
        return sql
    return translate_sql_placeholders(translate_insert_or_ignore(sql, backend), backend)


# -----------------------------------------------------------------------------
# PostgreSQL DDL — Mirrors all 20 existing SQLite tables (FK-dependency order)
# -----------------------------------------------------------------------------

POSTGRES_TABLE_DDL: Tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS schema_migrations (
        version INTEGER PRIMARY KEY,
        applied_at DOUBLE PRECISION NOT NULL,
        description TEXT
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        email TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        is_verified BOOLEAN NOT NULL DEFAULT FALSE,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS auth_tokens (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        token_type TEXT NOT NULL,
        token_hash TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        max_attempts INTEGER NOT NULL DEFAULT 5,
        expires_at TEXT NOT NULL,
        used_at TEXT,
        created_at TEXT NOT NULL
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS sessions (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        session_token_hash TEXT UNIQUE NOT NULL,
        user_agent TEXT,
        ip_address TEXT,
        expires_at TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS user_preferences (
        user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        preferences_json JSONB NOT NULL,
        updated_at DOUBLE PRECISION NOT NULL
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS documents (
        id TEXT PRIMARY KEY,
        filename TEXT NOT NULL,
        file_path TEXT,
        file_hash TEXT NOT NULL,
        file_size_bytes INTEGER NOT NULL,
        mime_type TEXT NOT NULL,
        source_language TEXT NOT NULL DEFAULT 'en',
        detected_language TEXT NOT NULL DEFAULT 'en',
        language_confidence DOUBLE PRECISION NOT NULL DEFAULT 1.0,
        is_mixed_language BOOLEAN NOT NULL DEFAULT FALSE,
        raw_text TEXT NOT NULL,
        ocr_confidence DOUBLE PRECISION,
        ocr_engine TEXT,
        created_at DOUBLE PRECISION NOT NULL,
        updated_at DOUBLE PRECISION NOT NULL,
        owner_id TEXT
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS analyses (
        id TEXT PRIMARY KEY,
        document_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
        session_id TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        reading_level TEXT NOT NULL DEFAULT 'standard',
        source_language TEXT NOT NULL DEFAULT 'en',
        output_language TEXT NOT NULL DEFAULT 'en',
        structured_notice_json JSONB NOT NULL,
        six_core_fields_json JSONB NOT NULL,
        summary_json JSONB NOT NULL,
        action_checklist_json JSONB NOT NULL,
        model_used TEXT NOT NULL,
        inference_duration DOUBLE PRECISION,
        is_stale BOOLEAN NOT NULL DEFAULT FALSE,
        created_at DOUBLE PRECISION NOT NULL
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS checklist_items (
        id TEXT PRIMARY KEY,
        analysis_id TEXT REFERENCES analyses(id) ON DELETE CASCADE,
        document_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
        fingerprint TEXT NOT NULL,
        step_number INTEGER NOT NULL,
        title TEXT NOT NULL,
        action TEXT NOT NULL,
        deadline TEXT,
        mandatory BOOLEAN NOT NULL DEFAULT TRUE,
        completed BOOLEAN NOT NULL DEFAULT FALSE,
        completed_at DOUBLE PRECISION
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS human_review_items (
        id TEXT PRIMARY KEY,
        document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        page_number INTEGER NOT NULL DEFAULT 1,
        item_index INTEGER NOT NULL DEFAULT 0,
        original_text TEXT NOT NULL,
        corrected_text TEXT,
        confidence DOUBLE PRECISION NOT NULL,
        bounding_box TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        reason TEXT NOT NULL,
        field_name TEXT,
        created_at DOUBLE PRECISION NOT NULL,
        updated_at DOUBLE PRECISION NOT NULL
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS ocr_test_records (
        id TEXT PRIMARY KEY,
        document_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
        analysis_id TEXT REFERENCES analyses(id) ON DELETE SET NULL,
        original_filename TEXT NOT NULL,
        archive_path TEXT,
        file_hash TEXT,
        file_size_bytes INTEGER DEFAULT 0,
        mime_type TEXT DEFAULT 'application/octet-stream',
        selected_language TEXT DEFAULT 'auto',
        detected_language TEXT DEFAULT 'en',
        language_confidence DOUBLE PRECISION DEFAULT 1.0,
        ocr_engine TEXT,
        model_used TEXT,
        processing_time_ms DOUBLE PRECISION,
        analysis_duration_s DOUBLE PRECISION,
        status TEXT NOT NULL DEFAULT 'ingested',
        error_message TEXT,
        testing_batch TEXT NOT NULL DEFAULT 'ui_manual',
        evaluation_result_json JSONB,
        created_at DOUBLE PRECISION NOT NULL,
        updated_at DOUBLE PRECISION NOT NULL,
        owner_id TEXT
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS qa_interactions (
        id TEXT PRIMARY KEY,
        document_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
        session_id TEXT NOT NULL,
        question TEXT NOT NULL,
        answer TEXT NOT NULL,
        is_supported BOOLEAN NOT NULL DEFAULT TRUE,
        evidence_quote TEXT,
        target_lang TEXT NOT NULL DEFAULT 'en',
        created_at DOUBLE PRECISION NOT NULL
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS revision_comparisons (
        id TEXT PRIMARY KEY,
        base_doc_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
        revised_doc_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
        comparison_data_json JSONB NOT NULL,
        created_at DOUBLE PRECISION NOT NULL
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS saved_notices (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        document_id TEXT NOT NULL,
        title TEXT NOT NULL,
        authority TEXT,
        deadline TEXT,
        raw_text TEXT,
        assignment_title TEXT,
        submission_date TEXT,
        is_ambiguous_date BOOLEAN NOT NULL DEFAULT FALSE,
        created_at DOUBLE PRECISION NOT NULL,
        UNIQUE(user_id, document_id)
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS user_activities (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        activity_type TEXT NOT NULL,
        title TEXT NOT NULL,
        description TEXT NOT NULL,
        document_id TEXT,
        created_at DOUBLE PRECISION NOT NULL
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS user_checklist_progress (
        user_id TEXT NOT NULL,
        item_id TEXT NOT NULL,
        completed BOOLEAN NOT NULL DEFAULT TRUE,
        completed_at DOUBLE PRECISION NOT NULL,
        PRIMARY KEY(user_id, item_id)
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS user_confirmations (
        id TEXT PRIMARY KEY,
        document_id TEXT,
        field_name TEXT NOT NULL,
        original_value TEXT,
        confirmed_value TEXT NOT NULL,
        created_at DOUBLE PRECISION NOT NULL
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS user_notifications (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        title TEXT NOT NULL,
        message TEXT NOT NULL,
        type TEXT NOT NULL DEFAULT 'info',
        document_id TEXT,
        is_read BOOLEAN NOT NULL DEFAULT FALSE,
        is_dismissed BOOLEAN NOT NULL DEFAULT FALSE,
        created_at DOUBLE PRECISION NOT NULL
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS demo_registry (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        category TEXT NOT NULL,
        source_file TEXT NOT NULL,
        format TEXT NOT NULL,
        source_lang TEXT NOT NULL,
        target_lang TEXT NOT NULL,
        is_synthetic BOOLEAN NOT NULL DEFAULT TRUE,
        manifest_data_json JSONB NOT NULL,
        created_at DOUBLE PRECISION NOT NULL
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS app_settings (
        key TEXT PRIMARY KEY,
        value_json JSONB NOT NULL,
        updated_at DOUBLE PRECISION NOT NULL
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS rate_limits (
        key TEXT PRIMARY KEY,
        count INTEGER NOT NULL DEFAULT 1,
        window_start DOUBLE PRECISION NOT NULL
    );
    """.strip(),
)

POSTGRES_INDEX_DDL: Tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_analyses_doc ON analyses(document_id);",
    "CREATE INDEX IF NOT EXISTS idx_analyses_fingerprint ON analyses(fingerprint);",
    "CREATE INDEX IF NOT EXISTS idx_analyses_session ON analyses(session_id);",
    "CREATE INDEX IF NOT EXISTS idx_auth_tokens_lookup ON auth_tokens(token_type, token_hash);",
    "CREATE INDEX IF NOT EXISTS idx_auth_tokens_user ON auth_tokens(user_id, token_type);",
    "CREATE INDEX IF NOT EXISTS idx_checklist_analysis ON checklist_items(analysis_id);",
    "CREATE INDEX IF NOT EXISTS idx_checklist_fp ON checklist_items(fingerprint);",
    "CREATE INDEX IF NOT EXISTS idx_documents_created ON documents(created_at);",
    "CREATE INDEX IF NOT EXISTS idx_documents_hash ON documents(file_hash);",
    "CREATE INDEX IF NOT EXISTS idx_documents_owner ON documents(owner_id);",
    "CREATE INDEX IF NOT EXISTS idx_review_items_doc ON human_review_items(document_id);",
    "CREATE INDEX IF NOT EXISTS idx_review_items_status ON human_review_items(status);",
    "CREATE INDEX IF NOT EXISTS idx_ocr_test_batch ON ocr_test_records(testing_batch);",
    "CREATE INDEX IF NOT EXISTS idx_ocr_test_doc ON ocr_test_records(document_id);",
    "CREATE INDEX IF NOT EXISTS idx_ocr_test_hash ON ocr_test_records(file_hash);",
    "CREATE INDEX IF NOT EXISTS idx_ocr_test_lang ON ocr_test_records(detected_language);",
    "CREATE INDEX IF NOT EXISTS idx_ocr_test_owner ON ocr_test_records(owner_id);",
    "CREATE INDEX IF NOT EXISTS idx_qa_doc ON qa_interactions(document_id);",
    "CREATE INDEX IF NOT EXISTS idx_qa_session ON qa_interactions(session_id);",
    "CREATE INDEX IF NOT EXISTS idx_saved_notices_doc ON saved_notices(document_id);",
    "CREATE INDEX IF NOT EXISTS idx_saved_notices_user ON saved_notices(user_id);",
    "CREATE INDEX IF NOT EXISTS idx_sessions_token ON sessions(session_token_hash);",
    "CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id);",
    "CREATE INDEX IF NOT EXISTS idx_activities_user ON user_activities(user_id, created_at);",
    "CREATE INDEX IF NOT EXISTS idx_user_checklist_user ON user_checklist_progress(user_id);",
    "CREATE INDEX IF NOT EXISTS idx_confirmations_doc ON user_confirmations(document_id);",
    "CREATE INDEX IF NOT EXISTS idx_notifications_user ON user_notifications(user_id, is_dismissed);",
    "CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email_lower ON users(LOWER(email));",
)


def is_psycopg_available() -> bool:
    """Returns True if optional psycopg and psycopg_pool packages are importable."""
    try:
        import psycopg  # noqa: F401
        import psycopg_pool  # noqa: F401
        return True
    except ImportError:
        return False


class PostgresCompatRow(dict):
    """sqlite3.Row-compatible mapping supporting both row['col'] and row[index] access."""

    def __init__(self, columns: Tuple[str, ...], values: Tuple[Any, ...]) -> None:
        super().__init__(zip(columns, values))
        self._values = values

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


class PostgresCompatCursor:
    """Thin cursor wrapper exposing sqlite3-like row access over psycopg cursors."""

    def __init__(self, raw_cursor: Any) -> None:
        self._cursor = raw_cursor
        desc = getattr(raw_cursor, "description", None)
        self._columns: Tuple[str, ...] = tuple(
            col.name if hasattr(col, "name") else col[0] for col in (desc or ())
        )

    @property
    def rowcount(self) -> int:
        return int(getattr(self._cursor, "rowcount", -1))

    def _wrap_row(self, row: Any) -> Any:
        if row is None or isinstance(row, PostgresCompatRow):
            return row
        if isinstance(row, dict):
            return PostgresCompatRow(tuple(row.keys()), tuple(row.values()))
        if self._columns:
            return PostgresCompatRow(self._columns, tuple(row))
        return row

    def fetchone(self) -> Any:
        return self._wrap_row(self._cursor.fetchone())

    def fetchall(self) -> list[Any]:
        return [self._wrap_row(r) for r in self._cursor.fetchall()]

    def fetchmany(self, size: int = 100) -> list[Any]:
        return [self._wrap_row(r) for r in self._cursor.fetchmany(size)]

    def close(self) -> None:
        if hasattr(self._cursor, "close"):
            self._cursor.close()


class PostgresCompatConnection:
    """sqlite3.Connection-compatible wrapper around a psycopg connection or pool.

    Applies adapt_sql(..., 'postgresql') on every execute/executemany call and
    guarantees commit-on-exit / rollback-on-error semantics inside `with conn:`.
    When backed by a pool (lazy per-transaction mode), connections are checked
    back in immediately when `with conn:` exits so worker threads never exhaust the pool.
    """

    def __init__(self, raw_conn: Any, pool: Optional[Any] = None) -> None:
        self._conn = raw_conn
        self._pool = pool
        self._in_ctx = 0

    def execute(self, sql: str, params: Tuple[Any, ...] = ()) -> PostgresCompatCursor:
        adapted = adapt_sql(sql, "postgresql")
        cur = self._conn.cursor()
        if params:
            cur.execute(adapted, params)
        else:
            cur.execute(adapted)
        return PostgresCompatCursor(cur)

    def executemany(self, sql: str, seq_of_params: Any) -> PostgresCompatCursor:
        adapted = adapt_sql(sql, "postgresql")
        cur = self._conn.cursor()
        cur.executemany(adapted, seq_of_params)
        return PostgresCompatCursor(cur)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        if self._conn is None:
            return
        conn = self._conn
        self._conn = None
        if self._pool is not None and hasattr(self._pool, "putconn"):
            self._pool.putconn(conn)
        elif hasattr(conn, "close"):
            conn.close()

    def __enter__(self) -> "PostgresCompatConnection":
        self._in_ctx += 1
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> Literal[False]:
        self._in_ctx = max(0, self._in_ctx - 1)
        if exc_type is not None:
            try:
                self._conn.rollback()
            except Exception:
                pass
        else:
            self._conn.commit()
        return False


class _PooledPostgresSession:
    """Thread-safe pooled PostgreSQL session that borrows connections only while in use."""

    def __init__(self, pool_wrapper: "PostgresConnectionPool") -> None:
        self._pool_wrapper = pool_wrapper
        self._local = __import__("threading").local()

    def _borrow(self) -> PostgresCompatConnection:
        active = getattr(self._local, "active", None)
        if active is not None:
            return active
        return self._pool_wrapper.acquire()

    def execute(self, sql: str, params: Tuple[Any, ...] = ()) -> PostgresCompatCursor:
        active = getattr(self._local, "active", None)
        if active is not None:
            return active.execute(sql, params)
        conn = self._pool_wrapper.acquire()
        try:
            cur = conn.execute(sql, params)
            rows = cur.fetchall() if getattr(cur._cursor, "description", None) else []
            rc = cur.rowcount
            cur.close()
            conn.commit()
            return _MaterializedCursor(rows, rc)
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        finally:
            conn.close()

    def executemany(self, sql: str, seq_of_params: Any) -> PostgresCompatCursor:
        active = getattr(self._local, "active", None)
        if active is not None:
            return active.executemany(sql, seq_of_params)
        conn = self._pool_wrapper.acquire()
        try:
            cur = conn.executemany(sql, seq_of_params)
            rc = cur.rowcount
            cur.close()
            conn.commit()
            return _MaterializedCursor([], rc)
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        finally:
            conn.close()

    def commit(self) -> None:
        active = getattr(self._local, "active", None)
        if active is not None:
            active.commit()

    def rollback(self) -> None:
        active = getattr(self._local, "active", None)
        if active is not None:
            active.rollback()

    def close(self) -> None:
        active = getattr(self._local, "active", None)
        if active is not None:
            self._local.active = None
            self._local.depth = 0
            active.close()

    def __enter__(self) -> "_PooledPostgresSession":
        depth = getattr(self._local, "depth", 0)
        if depth == 0:
            self._local.active = self._pool_wrapper.acquire()
        self._local.depth = depth + 1
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> Literal[False]:
        depth = max(0, getattr(self._local, "depth", 1) - 1)
        self._local.depth = depth
        if depth == 0:
            active = getattr(self._local, "active", None)
            self._local.active = None
            if active is not None:
                try:
                    if exc_type is not None:
                        active.rollback()
                    else:
                        active.commit()
                finally:
                    active.close()
        return False


class _MaterializedCursor:
    """Cursor facade over already-fetched rows after returning a pooled PG connection."""

    def __init__(self, rows: list[Any], rowcount: int = -1) -> None:
        self._rows = list(rows)
        self._idx = 0
        self.rowcount = rowcount

    def fetchone(self) -> Any:
        if self._idx >= len(self._rows):
            return None
        row = self._rows[self._idx]
        self._idx += 1
        return row

    def fetchall(self) -> list[Any]:
        rem = self._rows[self._idx :]
        self._idx = len(self._rows)
        return rem

    def fetchmany(self, size: int = 100) -> list[Any]:
        rem = self._rows[self._idx : self._idx + size]
        self._idx += len(rem)
        return rem

    def close(self) -> None:
        pass


class PostgresConnectionPool:
    """Lazy wrapper around psycopg_pool.ConnectionPool for optional PostgreSQL runtime."""

    def __init__(self, database_url: str, min_size: int = 1, max_size: int = 32) -> None:
        if resolve_storage_backend(database_url) != "postgresql":
            raise ValueError("PostgresConnectionPool requires a postgresql:// or postgres:// DATABASE_URL.")
        self.database_url = database_url
        self.min_size = min_size
        self.max_size = max_size
        self._pool: Optional[Any] = None

    def open(self) -> Any:
        if self._pool is not None:
            return self._pool
        try:
            from psycopg_pool import ConnectionPool
        except ImportError as exc:
            raise ImportError(
                "PostgreSQL backend requires optional dependencies. "
                "Install with: pip install -e '.[postgres]'"
            ) from exc
        self._pool = ConnectionPool(
            conninfo=self.database_url,
            min_size=self.min_size,
            max_size=self.max_size,
            open=True,
        )
        return self._pool

    def acquire(self) -> PostgresCompatConnection:
        pool = self.open()
        raw_conn = pool.getconn()
        return PostgresCompatConnection(raw_conn, pool=pool)

    def initialize_schema(self) -> None:
        pool = self.open()
        with pool.connection() as conn:
            with conn.cursor() as cur:
                for stmt in POSTGRES_TABLE_DDL:
                    cur.execute(stmt)
                for idx_stmt in POSTGRES_INDEX_DDL:
                    cur.execute(idx_stmt)
            conn.commit()

    def close(self) -> None:
        if self._pool is not None:
            try:
                self._pool.close()
            finally:
                self._pool = None


@dataclass(frozen=True)
class StorageBackendInfo:
    backend: StorageBackendKind
    is_postgres: bool
    psycopg_available: bool


def get_storage_backend_info(database_url: Optional[str] = None) -> StorageBackendInfo:
    """Returns non-secret storage backend diagnostic metadata."""
    backend = resolve_storage_backend(database_url)
    return StorageBackendInfo(
        backend=backend,
        is_postgres=(backend == "postgresql"),
        psycopg_available=is_psycopg_available(),
    )

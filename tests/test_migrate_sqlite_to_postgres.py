"""Offline tests for Task C2 — SQLite-to-PostgreSQL migration tool (disposable DBs + mocked PG)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

from notice2action.storage.backend import POSTGRES_TABLE_DDL
from scripts.migrate_sqlite_to_postgres import (
    MIGRATION_TABLE_ORDER,
    coerce_row_value,
    compute_column_digest,
    run_migration,
)


def _create_disposable_sqlite(db_path: Path) -> Path:
    """Creates a small valid SQLite database with all 20 tables and representative rows."""
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at REAL NOT NULL, description TEXT)")
    conn.execute("CREATE TABLE users (id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL, password_hash TEXT NOT NULL, is_verified INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")
    conn.execute("CREATE TABLE auth_tokens (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, token_type TEXT NOT NULL, token_hash TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL DEFAULT 5, expires_at TEXT NOT NULL, used_at TEXT, created_at TEXT NOT NULL)")
    conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, session_token_hash TEXT UNIQUE NOT NULL, user_agent TEXT, ip_address TEXT, expires_at TEXT NOT NULL, created_at TEXT NOT NULL)")
    conn.execute("CREATE TABLE user_preferences (user_id TEXT PRIMARY KEY, preferences_json TEXT NOT NULL, updated_at REAL NOT NULL)")
    conn.execute("CREATE TABLE documents (id TEXT PRIMARY KEY, filename TEXT NOT NULL, file_path TEXT, file_hash TEXT NOT NULL, file_size_bytes INTEGER NOT NULL, mime_type TEXT NOT NULL, source_language TEXT NOT NULL DEFAULT 'en', detected_language TEXT NOT NULL DEFAULT 'en', language_confidence REAL NOT NULL DEFAULT 1.0, is_mixed_language INTEGER NOT NULL DEFAULT 0, raw_text TEXT NOT NULL, ocr_confidence REAL, ocr_engine TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL, owner_id TEXT)")
    conn.execute("CREATE TABLE analyses (id TEXT PRIMARY KEY, document_id TEXT, session_id TEXT NOT NULL, fingerprint TEXT NOT NULL, reading_level TEXT NOT NULL DEFAULT 'standard', source_language TEXT NOT NULL DEFAULT 'en', output_language TEXT NOT NULL DEFAULT 'en', structured_notice_json TEXT NOT NULL, six_core_fields_json TEXT NOT NULL, summary_json TEXT NOT NULL, action_checklist_json TEXT NOT NULL, model_used TEXT NOT NULL, inference_duration REAL, is_stale INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL)")
    conn.execute("CREATE TABLE checklist_items (id TEXT PRIMARY KEY, analysis_id TEXT, document_id TEXT, fingerprint TEXT NOT NULL, step_number INTEGER NOT NULL, title TEXT NOT NULL, action TEXT NOT NULL, deadline TEXT, mandatory INTEGER NOT NULL DEFAULT 1, completed INTEGER NOT NULL DEFAULT 0, completed_at REAL)")
    conn.execute("CREATE TABLE human_review_items (id TEXT PRIMARY KEY, document_id TEXT NOT NULL, page_number INTEGER NOT NULL DEFAULT 1, item_index INTEGER NOT NULL DEFAULT 0, original_text TEXT NOT NULL, corrected_text TEXT, confidence REAL NOT NULL, bounding_box TEXT, status TEXT NOT NULL DEFAULT 'pending', reason TEXT NOT NULL, field_name TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL)")
    conn.execute("CREATE TABLE ocr_test_records (id TEXT PRIMARY KEY, document_id TEXT, analysis_id TEXT, original_filename TEXT NOT NULL, archive_path TEXT, file_hash TEXT, file_size_bytes INTEGER DEFAULT 0, mime_type TEXT DEFAULT 'application/octet-stream', selected_language TEXT DEFAULT 'auto', detected_language TEXT DEFAULT 'en', language_confidence REAL DEFAULT 1.0, ocr_engine TEXT, model_used TEXT, processing_time_ms REAL, analysis_duration_s REAL, status TEXT NOT NULL DEFAULT 'ingested', error_message TEXT, testing_batch TEXT NOT NULL DEFAULT 'ui_manual', evaluation_result_json TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL, owner_id TEXT)")
    conn.execute("CREATE TABLE qa_interactions (id TEXT PRIMARY KEY, document_id TEXT, session_id TEXT NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL, is_supported INTEGER NOT NULL DEFAULT 1, evidence_quote TEXT, target_lang TEXT NOT NULL DEFAULT 'en', created_at REAL NOT NULL)")
    conn.execute("CREATE TABLE revision_comparisons (id TEXT PRIMARY KEY, base_doc_id TEXT, revised_doc_id TEXT, comparison_data_json TEXT NOT NULL, created_at REAL NOT NULL)")
    conn.execute("CREATE TABLE saved_notices (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, document_id TEXT NOT NULL, title TEXT NOT NULL, authority TEXT, deadline TEXT, raw_text TEXT, assignment_title TEXT, submission_date TEXT, is_ambiguous_date INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, UNIQUE(user_id, document_id))")
    conn.execute("CREATE TABLE user_activities (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, activity_type TEXT NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL, document_id TEXT, created_at REAL NOT NULL)")
    conn.execute("CREATE TABLE user_checklist_progress (user_id TEXT NOT NULL, item_id TEXT NOT NULL, completed INTEGER NOT NULL DEFAULT 1, completed_at REAL NOT NULL, PRIMARY KEY(user_id, item_id))")
    conn.execute("CREATE TABLE user_confirmations (id TEXT PRIMARY KEY, document_id TEXT, field_name TEXT NOT NULL, original_value TEXT, confirmed_value TEXT NOT NULL, created_at REAL NOT NULL)")
    conn.execute("CREATE TABLE user_notifications (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, title TEXT NOT NULL, message TEXT NOT NULL, type TEXT NOT NULL DEFAULT 'info', document_id TEXT, is_read INTEGER NOT NULL DEFAULT 0, is_dismissed INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL)")
    conn.execute("CREATE TABLE demo_registry (id TEXT PRIMARY KEY, title TEXT NOT NULL, category TEXT NOT NULL, source_file TEXT NOT NULL, format TEXT NOT NULL, source_lang TEXT NOT NULL, target_lang TEXT NOT NULL, is_synthetic INTEGER NOT NULL DEFAULT 1, manifest_data_json TEXT NOT NULL, created_at REAL NOT NULL)")
    conn.execute("CREATE TABLE app_settings (key TEXT PRIMARY KEY, value_json TEXT NOT NULL, updated_at REAL NOT NULL)")
    conn.execute("CREATE TABLE rate_limits (key TEXT PRIMARY KEY, count INTEGER NOT NULL DEFAULT 1, window_start REAL NOT NULL)")

    conn.execute("INSERT INTO users VALUES ('u1', 'alice@example.com', 'Alice', 'hash1', 1, '2026-01-01', '2026-01-01')")
    conn.execute("INSERT INTO documents VALUES ('d1', 'a.pdf', NULL, 'h1', 10, 'application/pdf', 'en', 'en', 1.0, 0, 'Notice text A', 99.0, 'tesseract', 1.0, 1.0, 'u1')")
    conn.execute("INSERT INTO documents VALUES ('d2', 'legacy.pdf', NULL, 'h2', 10, 'application/pdf', 'hi', 'hi', 0.9, 1, 'सूचना पाठ', 95.0, 'tesseract', 2.0, 2.0, NULL)")
    conn.execute("INSERT INTO ocr_test_records VALUES ('r1', 'd2', NULL, 'legacy.pdf', NULL, 'h2', 10, 'application/pdf', 'auto', 'hi', 0.9, 'tesseract', NULL, 10.0, NULL, 'ingested', NULL, 'ui_manual', '{\"ok\": true}', 2.0, 2.0, NULL)")
    conn.execute("INSERT INTO app_settings VALUES ('theme', '{\"mode\": \"dark\"}', 3.0)")
    conn.commit()
    conn.close()
    return db_path


class _MockPgCursor:
    def __init__(self, conn: "_MockPgConnection") -> None:
        self._conn = conn
        self._last_rows: List[Tuple[Any, ...]] = []

    def execute(self, sql: str, params: Optional[Tuple[Any, ...]] = None) -> None:
        self._conn.executed.append((sql, params))
        if self._conn.fail_on_table and f"INSERT INTO {self._conn.fail_on_table} " in sql:
            raise RuntimeError(f"Simulated failure on {self._conn.fail_on_table}")
        if sql.startswith("SELECT COUNT(*) FROM "):
            rest = sql[len("SELECT COUNT(*) FROM ") :]
            tbl = rest.split()[0]
            rows = self._conn.tables.get(tbl, [])
            if "WHERE owner_id IS NULL" in sql:
                cols = self._conn.columns.get(tbl, [])
                if not rows or "owner_id" not in cols:
                    self._last_rows = [(0,)]
                else:
                    idx = cols.index("owner_id")
                    self._last_rows = [(sum(1 for r in rows if r[idx] is None),)]
            else:
                self._last_rows = [(len(rows),)]
        elif sql == "SELECT raw_text FROM documents":
            idx = self._conn.columns["documents"].index("raw_text")
            self._last_rows = [(r[idx],) for r in self._conn.tables.get("documents", [])]
        elif sql == "SELECT email FROM users":
            idx = self._conn.columns["users"].index("email")
            self._last_rows = [(r[idx],) for r in self._conn.tables.get("users", [])]
        elif sql.startswith("INSERT INTO "):
            tbl = sql.split()[2]
            cols = [c.strip() for c in sql[sql.index("(") + 1 : sql.index(")")].split(",")]
            self._conn.columns[tbl] = cols
            self._conn.tables.setdefault(tbl, []).append(tuple(params or ()))
        else:
            self._last_rows = []

    def executemany(self, sql: str, seq: List[Tuple[Any, ...]]) -> None:
        for params in seq:
            self.execute(sql, params)

    def fetchone(self) -> Tuple[Any, ...]:
        return self._last_rows[0]

    def fetchall(self) -> List[Tuple[Any, ...]]:
        return list(self._last_rows)

    def close(self) -> None:
        pass


class _MockPgConnection:
    def __init__(self, fail_on_table: Optional[str] = None) -> None:
        self.fail_on_table = fail_on_table
        self.tables: Dict[str, List[Tuple[Any, ...]]] = {t: [] for t in MIGRATION_TABLE_ORDER}
        self.columns: Dict[str, List[str]] = {}
        self.executed: List[Tuple[str, Optional[Tuple[Any, ...]]]] = []
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def cursor(self) -> _MockPgCursor:
        return _MockPgCursor(self)

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True

    def close(self) -> None:
        self.closed = True


def test_migration_table_order_matches_all_20_pg_tables():
    assert len(MIGRATION_TABLE_ORDER) == len(POSTGRES_TABLE_DDL) == 20
    assert MIGRATION_TABLE_ORDER.index("users") < MIGRATION_TABLE_ORDER.index("sessions")
    assert MIGRATION_TABLE_ORDER.index("documents") < MIGRATION_TABLE_ORDER.index("analyses")
    assert MIGRATION_TABLE_ORDER.index("analyses") < MIGRATION_TABLE_ORDER.index("checklist_items")


def test_dry_run_is_readonly_and_reports_null_owners_and_digests(tmp_path):
    db_path = _create_disposable_sqlite(tmp_path / "source.db")
    res = run_migration(source_path=db_path, dry_run=True)
    assert res.ok is True
    assert res.mode == "dry-run"
    assert res.rows_migrated["users"] == 1
    assert res.rows_migrated["documents"] == 2
    assert res.null_owner_counts["documents"] == 1
    assert res.null_owner_counts["ocr_test_records"] == 1
    assert "documents.raw_text" in res.digests
    assert "users.email" in res.digests


def test_full_migration_preserves_null_owners_coerces_types_and_passes_parity(tmp_path):
    db_path = _create_disposable_sqlite(tmp_path / "source.db")
    backup_dir = tmp_path / "backups"
    pg = _MockPgConnection()

    res = run_migration(
        source_path=db_path,
        target_url="postgresql://user:pass@localhost:5432/suchnasetu",
        backup_dir=backup_dir,
        pg_conn_factory=lambda _url: pg,
    )
    assert res.ok is True
    assert pg.committed is True
    assert pg.rolled_back is False
    assert res.backup_path is not None and Path(res.backup_path).is_file()
    assert res.parity is not None and res.parity.ok is True
    assert res.parity.null_owner_postgres["documents"] == 1
    assert res.parity.null_owner_postgres["ocr_test_records"] == 1

    # Verify boolean coercion happened for users.is_verified and documents.is_mixed_language
    user_row = pg.tables["users"][0]
    assert user_row[pg.columns["users"].index("is_verified")] is True
    doc_owner_idx = pg.columns["documents"].index("owner_id")
    assert sorted(str(r[doc_owner_idx]) for r in pg.tables["documents"]) == ["None", "u1"]

    # Verify verify-only passes against the same target
    verify_res = run_migration(
        source_path=db_path,
        target_url="postgresql://user:pass@localhost:5432/suchnasetu",
        verify_only=True,
        pg_conn_factory=lambda _url: pg,
    )
    assert verify_res.ok is True


def test_migration_failure_triggers_rollback_and_clear_error(tmp_path):
    db_path = _create_disposable_sqlite(tmp_path / "source.db")
    backup_dir = tmp_path / "backups"
    pg = _MockPgConnection(fail_on_table="documents")

    res = run_migration(
        source_path=db_path,
        target_url="postgresql://user:pass@localhost:5432/suchnasetu",
        backup_dir=backup_dir,
        pg_conn_factory=lambda _url: pg,
    )
    assert res.ok is False
    assert res.rolled_back is True
    assert pg.rolled_back is True
    assert pg.committed is False
    assert "Simulated failure on documents" in (res.error or "")


def test_verify_only_detects_row_count_and_digest_mismatch(tmp_path):
    db_path = _create_disposable_sqlite(tmp_path / "source.db")
    pg = _MockPgConnection()
    pg.columns["documents"] = ["id", "raw_text", "owner_id"]
    pg.columns["users"] = ["id", "email"]
    pg.tables["documents"] = [("d1", "CORRUPTED", "u1")]
    pg.tables["users"] = [("u1", "wrong@example.com")]

    res = run_migration(
        source_path=db_path,
        target_url="postgresql://user:pass@localhost:5432/suchnasetu",
        verify_only=True,
        pg_conn_factory=lambda _url: pg,
    )
    assert res.ok is False
    assert res.parity is not None
    assert any("row_count:documents" in m for m in res.parity.mismatches)
    assert any("sha256:documents.raw_text" in m for m in res.parity.mismatches)
    assert any("sha256:users.email" in m for m in res.parity.mismatches)


def test_coerce_row_value_rejects_bad_json_and_preserves_none():
    assert coerce_row_value("documents", "owner_id", None) is None
    assert coerce_row_value("users", "is_verified", 1) is True
    assert coerce_row_value("app_settings", "value_json", json.dumps({"k": "v"})) == '{"k": "v"}'
    with pytest.raises(json.JSONDecodeError):
        coerce_row_value("app_settings", "value_json", "{not-valid-json")
    assert compute_column_digest(["b", "a"]) == compute_column_digest(["a", "b"])

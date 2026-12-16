"""Offline unit tests for Task C1 — Dual SQLite/PostgreSQL storage foundation."""

from __future__ import annotations

import re
import sqlite3
import sys
from pathlib import Path

import pytest

from notice2action.storage.backend import (
    EXPECTED_TABLE_NAMES,
    POSTGRES_INDEX_DDL,
    POSTGRES_TABLE_DDL,
    PostgresCompatConnection,
    PostgresCompatRow,
    PostgresConnectionPool,
    adapt_sql,
    get_storage_backend_info,
    resolve_storage_backend,
    translate_insert_or_ignore,
    translate_sql_placeholders,
)


def test_sqlite_is_default_backend(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert resolve_storage_backend() == "sqlite"
    assert resolve_storage_backend("") == "sqlite"
    assert resolve_storage_backend("   ") == "sqlite"
    assert resolve_storage_backend("sqlite:///data/suchnasetu.db") == "sqlite"
    assert resolve_storage_backend("sqlite3:///tmp/test.db") == "sqlite"
    info = get_storage_backend_info()
    assert info.backend == "sqlite"
    assert info.is_postgres is False


def test_postgresql_url_detection_and_rejection():
    assert resolve_storage_backend("postgresql://user:pass@localhost:5432/suchnasetu") == "postgresql"
    assert resolve_storage_backend("postgres://user:pass@localhost:5432/suchnasetu") == "postgresql"
    assert resolve_storage_backend("postgresql+psycopg://user:pass@db/app") == "postgresql"

    with pytest.raises(ValueError, match="Unsupported DATABASE_URL scheme"):
        resolve_storage_backend("mysql://user:pass@localhost:3306/app")


def test_sql_placeholder_translation_respects_quotes_and_comments():
    sql = (
        "SELECT id, 'what?' AS label, \"col?name\" "
        "FROM documents -- ignore ? comment\n"
        "WHERE owner_id = ? /* block ? comment */ AND title = ? AND note = 'it''s?'"
    )
    assert translate_sql_placeholders(sql, "sqlite") == sql
    pg_sql = translate_sql_placeholders(sql, "postgresql")
    assert "'what?'" in pg_sql
    assert '"col?name"' in pg_sql
    assert "-- ignore ? comment" in pg_sql
    assert "/* block ? comment */" in pg_sql
    assert "'it''s?'" in pg_sql
    assert "WHERE owner_id = %s" in pg_sql
    assert "AND title = %s" in pg_sql


def test_insert_or_ignore_and_adapt_sql():
    sqlite_sql = "INSERT OR IGNORE INTO rate_limits (key, count, window_start) VALUES (?, ?, ?);"
    assert adapt_sql(sqlite_sql, "sqlite") == sqlite_sql
    assert translate_insert_or_ignore(sqlite_sql, "sqlite") == sqlite_sql

    pg_sql = adapt_sql(sqlite_sql, "postgresql")
    assert pg_sql == "INSERT INTO rate_limits (key, count, window_start) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING;"


def _parse_pg_table_columns(ddl: str) -> tuple[str, list[str]]:
    header = re.search(r"CREATE TABLE IF NOT EXISTS (\w+)\s*\(", ddl)
    assert header is not None, f"Invalid DDL header: {ddl[:60]}"
    table_name = header.group(1)
    body = ddl[header.end() : ddl.rfind(")")]
    cols: list[str] = []
    for raw_line in body.splitlines():
        line = raw_line.strip().rstrip(",")
        if not line:
            continue
        upper = line.upper()
        if upper.startswith(("PRIMARY KEY", "UNIQUE", "FOREIGN KEY", "CHECK", "CONSTRAINT")):
            continue
        cols.append(line.split()[0])
    return table_name, cols


def test_postgresql_ddl_matches_all_20_sqlite_tables_and_columns():
    pg_tables = dict(_parse_pg_table_columns(stmt) for stmt in POSTGRES_TABLE_DDL)
    assert len(pg_tables) == 20
    assert set(pg_tables.keys()) == set(EXPECTED_TABLE_NAMES)

    db_path = Path("data/suchnasetu.db")
    if not db_path.is_file():
        pytest.skip("Local SQLite database not present for read-only parity inspection.")

    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        phase_c4_runtime_tables = {"ocr_jobs", "analysis_sessions", "r2_sync_records"}
        sqlite_tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        core_sqlite_tables = [t for t in sqlite_tables if t not in phase_c4_runtime_tables]
        assert set(pg_tables.keys()) == set(core_sqlite_tables), "Table set mismatch vs live SQLite schema"

        for tbl in core_sqlite_tables:
            sqlite_cols = [r[1] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()]
            assert set(pg_tables[tbl]) == set(sqlite_cols), f"Column mismatch on table '{tbl}'"

        sqlite_idx_names = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND sql IS NOT NULL"
            ).fetchall()
            if not row[0].startswith(("idx_ocr_jobs_", "idx_analysis_sessions_", "idx_r2_sync_"))
        }
        pg_idx_names = {
            re.search(r"IF NOT EXISTS (\w+)", stmt).group(1)
            for stmt in POSTGRES_INDEX_DDL
        }
        missing = sqlite_idx_names - pg_idx_names
        assert not missing, f"Missing PostgreSQL indexes: {sorted(missing)}"
        assert "idx_users_email_lower" in pg_idx_names
    finally:
        conn.close()


def test_postgres_pool_requires_optional_psycopg_and_valid_url(monkeypatch):
    with pytest.raises(ValueError, match="requires a postgresql://"):
        PostgresConnectionPool("sqlite:///tmp/local.db")

    monkeypatch.setitem(sys.modules, "psycopg_pool", None)
    pool = PostgresConnectionPool("postgresql://user:pass@localhost:5432/suchnasetu")
    with pytest.raises(ImportError, match=r"pip install -e '\.\[postgres\]'"):
        pool.open()


def test_postgres_compat_row_and_transaction_commit_rollback():
    row = PostgresCompatRow(("id", "email"), ("u1", "alice@example.com"))
    assert row["id"] == "u1"
    assert row[0] == "u1"
    assert row["email"] == "alice@example.com"
    assert row[1] == "alice@example.com"

    events: list[str] = []

    class _FakeRawCursor:
        description = (("id",), ("email",))
        rowcount = 1

        def execute(self, sql, params=None):
            events.append(f"exec:{sql}:{params}")

        def executemany(self, sql, seq):
            events.append(f"execmany:{sql}:{len(list(seq))}")

        def fetchone(self):
            return ("u1", "alice@example.com")

        def fetchall(self):
            return [("u1", "alice@example.com")]

        def close(self):
            pass

    class _FakeRawConn:
        def cursor(self):
            return _FakeRawCursor()

        def commit(self):
            events.append("commit")

        def rollback(self):
            events.append("rollback")

        def close(self):
            events.append("close")

    class _FakePool:
        def __init__(self):
            self.returned = 0

        def putconn(self, _c):
            self.returned += 1

    pool = _FakePool()
    compat = PostgresCompatConnection(_FakeRawConn(), pool=pool)
    with compat:
        cur = compat.execute("SELECT id, email FROM users WHERE id = ?", ("u1",))
        fetched = cur.fetchone()
        assert fetched["email"] == "alice@example.com"
        assert fetched[0] == "u1"
    assert "exec:SELECT id, email FROM users WHERE id = %s:('u1',)" in events
    assert "commit" in events

    with pytest.raises(RuntimeError, match="boom"):
        with compat:
            compat.execute("INSERT OR IGNORE INTO rate_limits (key, count, window_start) VALUES (?, ?, ?)", ("k", 1, 0.0))
            raise RuntimeError("boom")
    assert "rollback" in events
    assert any("ON CONFLICT DO NOTHING" in e for e in events)

    compat.close()
    assert pool.returned == 1


def test_database_manager_dual_backend_wires_pg_pool_and_skips_sqlite_ddl(tmp_path):
    from notice2action.storage.db import DatabaseManager

    state = {"schema_init": 0, "acquired": 0, "closed": 0}

    class _FakeCursor:
        description = (("id",),)
        rowcount = 1

        def execute(self, sql, params=None):
            pass

        def fetchone(self):
            return (1,)

        def fetchall(self):
            return [(1,)]

        def close(self):
            pass

    class _FakeRawConn:
        def cursor(self):
            return _FakeCursor()

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    class _FakePgPool:
        def initialize_schema(self):
            state["schema_init"] += 1

        def acquire(self):
            state["acquired"] += 1
            return PostgresCompatConnection(_FakeRawConn(), pool=self)

        def putconn(self, _c):
            pass

        def close(self):
            state["closed"] += 1

    fake_pool = _FakePgPool()
    db = DatabaseManager(
        db_path=tmp_path / "should_not_exist.db",
        uploads_dir=tmp_path / "uploads",
        database_url="postgresql://user:pass@localhost:5432/suchnasetu",
        pg_pool=fake_pool,
    )
    assert db.backend == "postgresql"
    assert state["schema_init"] == 1
    assert not (tmp_path / "should_not_exist.db").exists()
    assert db.backup_to_remote_storage() is False
    assert db.restore_from_remote_storage() is False

    rec = db.save_document(raw_text="hello pg", filename="pg.txt", owner_id="u1")
    assert rec.id
    assert db.document_exists(rec.id) is True
    assert state["acquired"] == 2
    db.close()
    assert state["closed"] == 1

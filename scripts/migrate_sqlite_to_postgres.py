"""Idempotent SQLite -> PostgreSQL migration and parity verifier (Phase C — Task C2).

Reuses:
- scripts/backup_db.py (`backup_sqlite`) for fresh pre-flight online backups.
- notice2action.storage.backend (`POSTGRES_TABLE_DDL`, `POSTGRES_INDEX_DDL`, `resolve_storage_backend`).

Modes:
- --dry-run       : Read-only inventory of source SQLite (row counts, NULL owner counts, SHA-256 digests).
- --verify-only   : Read-only parity check between source SQLite and target PostgreSQL.
- (default)       : Verified backup pre-flight -> DDL init -> FK-ordered idempotent load -> parity verify.

SAFEGUARDS:
- Never modifies the source SQLite database (always opens read-only via mode=ro).
- Never auto-assigns ambiguous owner_id=NULL rows (preserves NULL verbatim).
- Rolls back target PostgreSQL transaction on any error and reports clearly.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from notice2action.storage.backend import (  # noqa: E402
    POSTGRES_INDEX_DDL,
    POSTGRES_TABLE_DDL,
    resolve_storage_backend,
)
from scripts.backup_db import backup_sqlite  # noqa: E402

# Strict FK-dependency order matching POSTGRES_TABLE_DDL (20 tables)
MIGRATION_TABLE_ORDER: Tuple[str, ...] = (
    "schema_migrations",
    "users",
    "auth_tokens",
    "sessions",
    "user_preferences",
    "documents",
    "analyses",
    "checklist_items",
    "human_review_items",
    "ocr_test_records",
    "qa_interactions",
    "revision_comparisons",
    "saved_notices",
    "user_activities",
    "user_checklist_progress",
    "user_confirmations",
    "user_notifications",
    "demo_registry",
    "app_settings",
    "rate_limits",
)

BOOLEAN_COLUMNS: Dict[str, frozenset[str]] = {
    "users": frozenset({"is_verified"}),
    "documents": frozenset({"is_mixed_language"}),
    "analyses": frozenset({"is_stale"}),
    "checklist_items": frozenset({"mandatory", "completed"}),
    "qa_interactions": frozenset({"is_supported"}),
    "saved_notices": frozenset({"is_ambiguous_date"}),
    "user_checklist_progress": frozenset({"completed"}),
    "user_notifications": frozenset({"is_read", "is_dismissed"}),
    "demo_registry": frozenset({"is_synthetic"}),
}

JSONB_COLUMNS: Dict[str, frozenset[str]] = {
    "user_preferences": frozenset({"preferences_json"}),
    "analyses": frozenset(
        {
            "structured_notice_json",
            "six_core_fields_json",
            "summary_json",
            "action_checklist_json",
        }
    ),
    "ocr_test_records": frozenset({"evaluation_result_json"}),
    "revision_comparisons": frozenset({"comparison_data_json"}),
    "demo_registry": frozenset({"manifest_data_json"}),
    "app_settings": frozenset({"value_json"}),
}

OWNER_NULLABLE_TABLES: Tuple[str, ...] = ("documents", "ocr_test_records")


def open_sqlite_readonly(db_path: Path) -> sqlite3.Connection:
    """Opens a SQLite database strictly read-only."""
    resolved = db_path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Source SQLite database not found: {resolved}")
    conn = sqlite3.connect(f"file:{resolved.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def coerce_row_value(table: str, column: str, value: Any) -> Any:
    """Coerces SQLite values cleanly for PostgreSQL while preserving None verbatim."""
    if value is None:
        return None
    if column in BOOLEAN_COLUMNS.get(table, ()):
        return bool(value)
    if column in JSONB_COLUMNS.get(table, ()):
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)
        if isinstance(value, str):
            # Validate JSON before sending to JSONB column
            json.loads(value)
            return value
        raise ValueError(f"Invalid JSON value for {table}.{column}: {type(value).__name__}")
    return value


def compute_column_digest(values: Iterable[Optional[str]]) -> str:
    """Computes a deterministic order-independent SHA-256 digest over column values."""
    normalized = sorted("__NULL__" if v is None else str(v) for v in values)
    hasher = hashlib.sha256()
    for item in normalized:
        encoded = item.encode("utf-8")
        hasher.update(len(encoded).to_bytes(8, "big"))
        hasher.update(encoded)
    return hasher.hexdigest()


@dataclass
class ParityReport:
    ok: bool = True
    row_counts_sqlite: Dict[str, int] = field(default_factory=dict)
    row_counts_postgres: Dict[str, int] = field(default_factory=dict)
    null_owner_sqlite: Dict[str, int] = field(default_factory=dict)
    null_owner_postgres: Dict[str, int] = field(default_factory=dict)
    digests_sqlite: Dict[str, str] = field(default_factory=dict)
    digests_postgres: Dict[str, str] = field(default_factory=dict)
    mismatches: List[str] = field(default_factory=list)


@dataclass
class MigrationResult:
    mode: str
    ok: bool
    backup_path: Optional[str] = None
    rows_migrated: Dict[str, int] = field(default_factory=dict)
    null_owner_counts: Dict[str, int] = field(default_factory=dict)
    digests: Dict[str, str] = field(default_factory=dict)
    parity: Optional[ParityReport] = None
    error: Optional[str] = None
    rolled_back: bool = False


def collect_sqlite_snapshot(conn: sqlite3.Connection) -> Tuple[Dict[str, int], Dict[str, int], Dict[str, str]]:
    """Collects per-table row counts, NULL owner_id counts, and critical SHA-256 digests from SQLite."""
    row_counts: Dict[str, int] = {}
    null_owners: Dict[str, int] = {}
    existing_tables = {
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
    }
    for tbl in MIGRATION_TABLE_ORDER:
        if tbl not in existing_tables:
            row_counts[tbl] = 0
            continue
        row_counts[tbl] = int(conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])

    for tbl in OWNER_NULLABLE_TABLES:
        if tbl not in existing_tables:
            null_owners[tbl] = 0
            continue
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
        if "owner_id" in cols:
            null_owners[tbl] = int(
                conn.execute(f"SELECT COUNT(*) FROM {tbl} WHERE owner_id IS NULL").fetchone()[0]
            )
        else:
            null_owners[tbl] = 0

    digests: Dict[str, str] = {}
    if "documents" in existing_tables:
        raw_texts = (r[0] for r in conn.execute("SELECT raw_text FROM documents").fetchall())
        digests["documents.raw_text"] = compute_column_digest(raw_texts)
    if "users" in existing_tables:
        emails = (r[0] for r in conn.execute("SELECT email FROM users").fetchall())
        digests["users.email"] = compute_column_digest(emails)
    return row_counts, null_owners, digests


def verify_parity(sqlite_conn: sqlite3.Connection, pg_conn: Any) -> ParityReport:
    """Compares source SQLite against target PostgreSQL (row counts, NULL owners, SHA-256 digests)."""
    report = ParityReport()
    sq_counts, sq_nulls, sq_digests = collect_sqlite_snapshot(sqlite_conn)
    report.row_counts_sqlite = sq_counts
    report.null_owner_sqlite = sq_nulls
    report.digests_sqlite = sq_digests

    cur = pg_conn.cursor()
    try:
        for tbl in MIGRATION_TABLE_ORDER:
            cur.execute(f"SELECT COUNT(*) FROM {tbl}")
            pg_count = int(cur.fetchone()[0])
            report.row_counts_postgres[tbl] = pg_count
            if pg_count != sq_counts[tbl]:
                report.mismatches.append(f"row_count:{tbl}: sqlite={sq_counts[tbl]} postgres={pg_count}")

        for tbl in OWNER_NULLABLE_TABLES:
            cur.execute(f"SELECT COUNT(*) FROM {tbl} WHERE owner_id IS NULL")
            pg_null = int(cur.fetchone()[0])
            report.null_owner_postgres[tbl] = pg_null
            if pg_null != sq_nulls[tbl]:
                report.mismatches.append(f"null_owner:{tbl}: sqlite={sq_nulls[tbl]} postgres={pg_null}")

        if "documents.raw_text" in sq_digests:
            cur.execute("SELECT raw_text FROM documents")
            pg_doc_digest = compute_column_digest(r[0] for r in cur.fetchall())
            report.digests_postgres["documents.raw_text"] = pg_doc_digest
            if pg_doc_digest != sq_digests["documents.raw_text"]:
                report.mismatches.append("sha256:documents.raw_text mismatch")

        if "users.email" in sq_digests:
            cur.execute("SELECT email FROM users")
            pg_user_digest = compute_column_digest(r[0] for r in cur.fetchall())
            report.digests_postgres["users.email"] = pg_user_digest
            if pg_user_digest != sq_digests["users.email"]:
                report.mismatches.append("sha256:users.email mismatch")
    finally:
        try:
            cur.close()
        except Exception:
            pass

    report.ok = len(report.mismatches) == 0
    return report


def _default_pg_conn_factory(target_url: str) -> Any:
    try:
        import psycopg
    except ImportError as exc:
        raise ImportError(
            "PostgreSQL migration requires psycopg. Install with: pip install -e '.[postgres]'"
        ) from exc
    return psycopg.connect(target_url)


def run_migration(
    source_path: Path,
    target_url: Optional[str] = None,
    backup_dir: Optional[Path] = None,
    dry_run: bool = False,
    verify_only: bool = False,
    batch_size: int = 500,
    pg_conn_factory: Optional[Callable[[str], Any]] = None,
) -> MigrationResult:
    """Runs dry-run, verify-only, or transactional FK-ordered migration from SQLite to PostgreSQL."""
    if dry_run and verify_only:
        raise ValueError("Cannot combine --dry-run and --verify-only.")

    sq_conn = open_sqlite_readonly(source_path)
    pg_conn: Any = None
    try:
        sq_counts, sq_nulls, sq_digests = collect_sqlite_snapshot(sq_conn)

        if dry_run:
            return MigrationResult(
                mode="dry-run",
                ok=True,
                rows_migrated=sq_counts,
                null_owner_counts=sq_nulls,
                digests=sq_digests,
            )

        if not target_url or resolve_storage_backend(target_url) != "postgresql":
            raise ValueError("A valid postgresql:// or postgres:// --target-url is required.")

        factory = pg_conn_factory or _default_pg_conn_factory
        if verify_only:
            pg_conn = factory(target_url)
            parity = verify_parity(sq_conn, pg_conn)
            return MigrationResult(
                mode="verify-only",
                ok=parity.ok,
                rows_migrated=sq_counts,
                null_owner_counts=sq_nulls,
                digests=sq_digests,
                parity=parity,
                error=None if parity.ok else "; ".join(parity.mismatches),
            )

        # Full migration: fresh verified online SQLite backup pre-flight
        backup_out = backup_sqlite(source_path, backup_dir or (source_path.parent / "backups"))
        pg_conn = factory(target_url)

        rows_written: Dict[str, int] = {t: 0 for t in MIGRATION_TABLE_ORDER}
        cur = pg_conn.cursor()
        try:
            for ddl in POSTGRES_TABLE_DDL:
                cur.execute(ddl)
            for idx_ddl in POSTGRES_INDEX_DDL:
                cur.execute(idx_ddl)

            existing_tables = {
                r[0]
                for r in sq_conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            }

            for tbl in MIGRATION_TABLE_ORDER:
                if tbl not in existing_tables:
                    continue
                cols = [r[1] for r in sq_conn.execute(f"PRAGMA table_info({tbl})").fetchall()]
                if not cols:
                    continue
                col_list = ", ".join(cols)
                placeholders = ", ".join(["%s"] * len(cols))
                insert_sql = f"INSERT INTO {tbl} ({col_list}) VALUES ({placeholders}) ON CONFLICT DO NOTHING"

                select_cur = sq_conn.execute(f"SELECT {col_list} FROM {tbl}")
                while True:
                    batch = select_cur.fetchmany(batch_size)
                    if not batch:
                        break
                    payload = [
                        tuple(coerce_row_value(tbl, col, row[idx]) for idx, col in enumerate(cols))
                        for row in batch
                    ]
                    if hasattr(cur, "executemany"):
                        cur.executemany(insert_sql, payload)
                    else:
                        for tup in payload:
                            cur.execute(insert_sql, tup)
                    rows_written[tbl] += len(payload)

            pg_conn.commit()
        except Exception as exc:
            try:
                pg_conn.rollback()
            except Exception:
                pass
            return MigrationResult(
                mode="migrate",
                ok=False,
                backup_path=str(backup_out),
                rows_migrated=rows_written,
                null_owner_counts=sq_nulls,
                digests=sq_digests,
                error=str(exc),
                rolled_back=True,
            )
        finally:
            try:
                cur.close()
            except Exception:
                pass

        parity = verify_parity(sq_conn, pg_conn)
        return MigrationResult(
            mode="migrate",
            ok=parity.ok,
            backup_path=str(backup_out),
            rows_migrated=rows_written,
            null_owner_counts=sq_nulls,
            digests=sq_digests,
            parity=parity,
            error=None if parity.ok else "; ".join(parity.mismatches),
        )
    finally:
        sq_conn.close()
        if pg_conn is not None:
            try:
                pg_conn.close()
            except Exception:
                pass


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Migrate SuchnaSetu AI SQLite DB to PostgreSQL safely.")
    parser.add_argument("--source", default="data/suchnasetu.db", help="Source SQLite database path")
    parser.add_argument("--target-url", default=None, help="Target postgresql:// connection URL")
    parser.add_argument("--backup-dir", default="data/backups", help="Pre-flight SQLite backup directory")
    parser.add_argument("--dry-run", action="store_true", help="Inspect source DB read-only without connecting to Postgres")
    parser.add_argument("--verify-only", action="store_true", help="Compare source SQLite against target Postgres read-only")
    parser.add_argument("--batch-size", type=int, default=500, help="Insert batch size")
    args = parser.parse_args(argv)

    result = run_migration(
        source_path=Path(args.source),
        target_url=args.target_url,
        backup_dir=Path(args.backup_dir),
        dry_run=args.dry_run,
        verify_only=args.verify_only,
        batch_size=args.batch_size,
    )
    print(json.dumps(
        {
            "mode": result.mode,
            "ok": result.ok,
            "backup_path": result.backup_path,
            "total_rows": sum(result.rows_migrated.values()),
            "null_owner_counts": result.null_owner_counts,
            "digests": result.digests,
            "rolled_back": result.rolled_back,
            "error": result.error,
        },
        indent=2,
    ))
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

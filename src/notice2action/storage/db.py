"""

SQLite Database and Local File Storage Engine for SuchnaSetu AI.

Provides local-first, zero-cloud, ACID-compliant persistence for:

1. Uploaded/ingested notice documents & original binary files.

2. OCR and text extraction results with confidence & language telemetry.

3. Decoupled Document Source Language and User Target/Output Language.

4. Grounded structured notice facts and six core canonical fields.

5. Action checklist steps and persistence of completion status across restarts.

6. User verification and confirmations for uncertain extracted facts.

7. Follow-up Q&A interactions and source citations.

8. Notice revision diffing and corrigendum comparison records.

9. Persistent Demo Library registry and metadata.

10. Application settings and accessibility preferences.

"""



from __future__ import annotations



import os

import logging

import json

import time

import uuid

import hashlib

import sqlite3

import threading

from pathlib import Path

from dataclasses import dataclass, field, asdict

from typing import Dict, Any, List, Optional, Tuple

logger = logging.getLogger("notice2action.storage.db")



from notice2action.config import PROJECT_ROOT





DEFAULT_DB_PATH = Path(os.getenv("DATABASE_PATH", str(PROJECT_ROOT / "data" / "suchnasetu.db")))

DEFAULT_UPLOADS_DIR = Path(os.getenv("UPLOADS_DIR", str(PROJECT_ROOT / "data" / "uploads")))

SCHEMA_VERSION = 7





@dataclass

class DocumentRecord:

    id: str

    filename: str

    file_path: Optional[str]

    file_hash: str

    file_size_bytes: int

    mime_type: str

    source_language: str

    detected_language: str

    language_confidence: float

    is_mixed_language: bool

    raw_text: str

    ocr_confidence: Optional[float]

    ocr_engine: Optional[str]

    created_at: float

    updated_at: float



    def to_dict(self) -> Dict[str, Any]:

        return asdict(self)





@dataclass

class AnalysisRecord:

    id: str

    document_id: Optional[str]

    session_id: str

    fingerprint: str

    reading_level: str

    source_language: str

    output_language: str

    structured_notice: Dict[str, Any]

    six_core_fields: Dict[str, Any]

    summary: Dict[str, Any]

    action_checklist: Dict[str, Any]

    model_used: str

    inference_duration: Optional[float]

    is_stale: bool

    created_at: float



    def to_dict(self) -> Dict[str, Any]:

        return asdict(self)





@dataclass

class ChecklistItemRecord:

    id: str

    analysis_id: str

    document_id: Optional[str]

    fingerprint: str

    step_number: int

    title: str

    action: str

    deadline: Optional[str]

    mandatory: bool

    completed: bool

    completed_at: Optional[float]



    def to_dict(self) -> Dict[str, Any]:

        return asdict(self)





class DatabaseManager:

    """Thread-safe dual-backend database manager (SQLite default; optional PostgreSQL)."""



    def __init__(

        self,

        db_path: Optional[Path] = None,

        uploads_dir: Optional[Path] = None,

        database_url: Optional[str] = None,

        pg_pool: Optional[Any] = None,

    ):

        from notice2action.storage.backend import (
            PostgresConnectionPool,
            resolve_storage_backend,
        )

        self.db_path = Path(db_path or DEFAULT_DB_PATH)

        self.uploads_dir = Path(uploads_dir or DEFAULT_UPLOADS_DIR)

        self.database_url = database_url if database_url is not None else os.getenv("DATABASE_URL", "")

        self.backend = resolve_storage_backend(self.database_url)

        self._pg_pool: Optional[Any] = None

        self._lock = threading.RLock()

        self._local = threading.local()



        # Ensure uploads directory always exists

        self.uploads_dir.mkdir(parents=True, exist_ok=True)



        if self.backend == "postgresql":

            from notice2action.storage.backend import _PooledPostgresSession

            self._pg_pool = pg_pool if pg_pool is not None else PostgresConnectionPool(self.database_url)

            self._pg_pool.initialize_schema()

            self._pg_session = _PooledPostgresSession(self._pg_pool)

        else:

            self._pg_session = None

            self.db_path.parent.mkdir(parents=True, exist_ok=True)

            # Attempt durable restore from R2/S3 if local database is missing
            try:
                from notice2action.storage.storage_sync import storage_sync
                storage_sync.restore_database_if_missing(self.db_path)
            except Exception:
                pass

            # Initialize SQLite schema
            self._initialize_schema()



    def close(self) -> None:
        """Closes thread-local database connection and PostgreSQL pool (if active)."""
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
            self._local.conn = None
        if self._pg_pool is not None:
            try:
                self._pg_pool.close()
            except Exception:
                pass

    def backup_to_remote_storage(self, force: bool = False) -> bool:
        """Triggers a serialized, throttled atomic backup to R2/S3 (SQLite staging backend only)."""
        if self.backend == "postgresql":
            return False
        try:
            from notice2action.storage.storage_sync import storage_sync
            return storage_sync.backup_database_throttled(self.db_path, force=force)
        except Exception:
            return False

    def restore_from_remote_storage(self, force: bool = False) -> bool:
        """Triggers an integrity-verified atomic restore from R2/S3 (SQLite staging backend only).
        Refuses to overwrite an existing valid local SQLite database unless force=True."""
        if self.backend == "postgresql":
            return False
        try:
            from notice2action.storage.storage_sync import storage_sync
            if not storage_sync.is_configured:
                return False
            if (
                not force
                and self.db_path.is_file()
                and self.db_path.stat().st_size > 0
                and storage_sync._verify_sqlite_integrity(self.db_path)
            ):
                logger.info("Local database is valid; refusing to overwrite with remote snapshot (use force=True).")
                return False
            return storage_sync.download_file("suchnasetu.db", self.db_path, verify_sqlite=True)
        except Exception:
            return False

    def ensure_local_file(self, local_path: Path, expected_sha256: Optional[str] = None) -> bool:
        """Ensures an uploaded file exists locally, restoring from R2 with SHA-256 verification if missing.
        Never deletes local originals and restricts restores to self.uploads_dir."""
        target = Path(local_path)
        if target.is_file():
            return True
        try:
            uploads_root = self.uploads_dir.resolve()
            resolved = target.resolve()
            if uploads_root not in resolved.parents:
                return False
            from notice2action.storage.storage_sync import storage_sync
            if not storage_sync.is_configured:
                return False
            remote_key = f"uploads/{resolved.name}"
            return storage_sync.download_file(remote_key, resolved, expected_sha256=expected_sha256)
        except Exception as exc:
            logger.warning("Failed to restore uploaded file %s from R2: %s", target.name, exc)
            return False

    def get_connection(self) -> Any:

        """Returns a thread-local SQLite connection (default) or pooled PostgreSQL compat connection."""

        if self.backend == "postgresql" and self._pg_session is not None:

            return self._pg_session

        conn = getattr(self._local, "conn", None)

        if conn is None:

            conn = sqlite3.connect(

                str(self.db_path),

                timeout=30.0,

                check_same_thread=False,

            )

            conn.row_factory = sqlite3.Row

            conn.execute("PRAGMA busy_timeout=30000;")

            conn.execute("PRAGMA synchronous=NORMAL;")

            conn.execute("PRAGMA foreign_keys=ON;")

            self._local.conn = conn

        return conn



    def _initialize_schema(self) -> None:

        """Applies database schema migrations safely and idempotently."""

        with self._lock:

            conn = self.get_connection()

            with conn:

                try:
                    conn.execute("PRAGMA journal_mode=WAL;")
                except Exception:
                    pass

                conn.execute(

                    """

                    CREATE TABLE IF NOT EXISTS schema_migrations (

                        version INTEGER PRIMARY KEY,

                        applied_at REAL NOT NULL,

                        description TEXT

                    );

                    """

                )

                cur = conn.execute("SELECT version FROM schema_migrations;")

                applied_versions = {row[0] for row in cur.fetchall()}



                if 1 not in applied_versions:

                    conn.executescript(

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

                            language_confidence REAL NOT NULL DEFAULT 1.0,

                            is_mixed_language INTEGER NOT NULL DEFAULT 0,

                            raw_text TEXT NOT NULL,

                            ocr_confidence REAL,

                            ocr_engine TEXT,

                            created_at REAL NOT NULL,

                            updated_at REAL NOT NULL

                        );



                        CREATE INDEX IF NOT EXISTS idx_documents_hash ON documents(file_hash);

                        CREATE INDEX IF NOT EXISTS idx_documents_created ON documents(created_at);



                        CREATE TABLE IF NOT EXISTS analyses (

                            id TEXT PRIMARY KEY,

                            document_id TEXT REFERENCES documents(id) ON DELETE SET NULL,

                            session_id TEXT NOT NULL,

                            fingerprint TEXT NOT NULL,

                            reading_level TEXT NOT NULL DEFAULT 'standard',

                            source_language TEXT NOT NULL DEFAULT 'en',

                            output_language TEXT NOT NULL DEFAULT 'en',

                            structured_notice_json TEXT NOT NULL,

                            six_core_fields_json TEXT NOT NULL,

                            summary_json TEXT NOT NULL,

                            action_checklist_json TEXT NOT NULL,

                            model_used TEXT NOT NULL,

                            inference_duration REAL,

                            is_stale INTEGER NOT NULL DEFAULT 0,

                            created_at REAL NOT NULL

                        );



                        CREATE INDEX IF NOT EXISTS idx_analyses_fingerprint ON analyses(fingerprint);

                        CREATE INDEX IF NOT EXISTS idx_analyses_doc ON analyses(document_id);

                        CREATE INDEX IF NOT EXISTS idx_analyses_session ON analyses(session_id);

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
                            language_confidence REAL DEFAULT 1.0,
                            ocr_engine TEXT,
                            model_used TEXT,
                            processing_time_ms REAL,
                            analysis_duration_s REAL,
                            status TEXT NOT NULL DEFAULT 'ingested',
                            error_message TEXT,
                            testing_batch TEXT NOT NULL DEFAULT 'ui_manual',
                            evaluation_result_json TEXT,
                            created_at REAL NOT NULL,
                            updated_at REAL NOT NULL
                        );

                        CREATE INDEX IF NOT EXISTS idx_ocr_test_doc ON ocr_test_records(document_id);
                        CREATE INDEX IF NOT EXISTS idx_ocr_test_lang ON ocr_test_records(detected_language);
                        CREATE INDEX IF NOT EXISTS idx_ocr_test_batch ON ocr_test_records(testing_batch);
                        CREATE INDEX IF NOT EXISTS idx_ocr_test_hash ON ocr_test_records(file_hash);



                        CREATE TABLE IF NOT EXISTS checklist_items (

                            id TEXT PRIMARY KEY,

                            analysis_id TEXT REFERENCES analyses(id) ON DELETE CASCADE,

                            document_id TEXT REFERENCES documents(id) ON DELETE SET NULL,

                            fingerprint TEXT NOT NULL,

                            step_number INTEGER NOT NULL,

                            title TEXT NOT NULL,

                            action TEXT NOT NULL,

                            deadline TEXT,

                            mandatory INTEGER NOT NULL DEFAULT 1,

                            completed INTEGER NOT NULL DEFAULT 0,

                            completed_at REAL

                        );



                        CREATE INDEX IF NOT EXISTS idx_checklist_fp ON checklist_items(fingerprint);

                        CREATE INDEX IF NOT EXISTS idx_checklist_analysis ON checklist_items(analysis_id);



                        CREATE TABLE IF NOT EXISTS user_confirmations (

                            id TEXT PRIMARY KEY,

                            document_id TEXT,

                            field_name TEXT NOT NULL,

                            original_value TEXT,

                            confirmed_value TEXT NOT NULL,

                            created_at REAL NOT NULL

                        );



                        CREATE INDEX IF NOT EXISTS idx_confirmations_doc ON user_confirmations(document_id);



                        CREATE TABLE IF NOT EXISTS qa_interactions (

                            id TEXT PRIMARY KEY,

                            document_id TEXT REFERENCES documents(id) ON DELETE SET NULL,

                            session_id TEXT NOT NULL,

                            question TEXT NOT NULL,

                            answer TEXT NOT NULL,

                            is_supported INTEGER NOT NULL DEFAULT 1,

                            evidence_quote TEXT,

                            target_lang TEXT NOT NULL DEFAULT 'en',

                            created_at REAL NOT NULL

                        );



                        CREATE INDEX IF NOT EXISTS idx_qa_session ON qa_interactions(session_id);

                        CREATE INDEX IF NOT EXISTS idx_qa_doc ON qa_interactions(document_id);



                        CREATE TABLE IF NOT EXISTS revision_comparisons (

                            id TEXT PRIMARY KEY,

                            base_doc_id TEXT REFERENCES documents(id) ON DELETE SET NULL,

                            revised_doc_id TEXT REFERENCES documents(id) ON DELETE SET NULL,

                            comparison_data_json TEXT NOT NULL,

                            created_at REAL NOT NULL

                        );



                        CREATE TABLE IF NOT EXISTS demo_registry (

                            id TEXT PRIMARY KEY,

                            title TEXT NOT NULL,

                            category TEXT NOT NULL,

                            source_file TEXT NOT NULL,

                            format TEXT NOT NULL,

                            source_lang TEXT NOT NULL,

                            target_lang TEXT NOT NULL,

                            is_synthetic INTEGER NOT NULL DEFAULT 1,

                            manifest_data_json TEXT NOT NULL,

                            created_at REAL NOT NULL

                        );



                        CREATE TABLE IF NOT EXISTS app_settings (

                            key TEXT PRIMARY KEY,

                            value_json TEXT NOT NULL,

                            updated_at REAL NOT NULL

                        );



                        INSERT INTO schema_migrations (version, applied_at, description)

                        VALUES (1, strftime('%s', 'now'), 'Initial SuchnaSetu AI production schema');

                        """

                    )



                if 2 not in applied_versions:

                    conn.executescript(

                        """

                        CREATE TABLE IF NOT EXISTS users (

                            id TEXT PRIMARY KEY,

                            email TEXT UNIQUE NOT NULL,

                            name TEXT NOT NULL,

                            password_hash TEXT NOT NULL,

                            is_verified INTEGER NOT NULL DEFAULT 0,

                            created_at TEXT NOT NULL,

                            updated_at TEXT NOT NULL

                        );



                        CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);



                        CREATE TABLE IF NOT EXISTS sessions (

                            id TEXT PRIMARY KEY,

                            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,

                            session_token_hash TEXT UNIQUE NOT NULL,

                            user_agent TEXT,

                            ip_address TEXT,

                            expires_at TEXT NOT NULL,

                            created_at TEXT NOT NULL

                        );



                        CREATE INDEX IF NOT EXISTS idx_sessions_token ON sessions(session_token_hash);

                        CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id);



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



                        CREATE INDEX IF NOT EXISTS idx_auth_tokens_lookup ON auth_tokens(token_type, token_hash);

                        CREATE INDEX IF NOT EXISTS idx_auth_tokens_user ON auth_tokens(user_id, token_type);



                        CREATE TABLE IF NOT EXISTS rate_limits (

                            key TEXT PRIMARY KEY,

                            count INTEGER NOT NULL DEFAULT 1,

                            window_start REAL NOT NULL

                        );



                        INSERT INTO schema_migrations (version, applied_at, description)

                        VALUES (2, strftime('%s', 'now'), 'Add authentication, sessions, tokens, and rate limits');

                        """

                    )



                if 3 not in applied_versions:

                    conn.executescript(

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

                            is_ambiguous_date INTEGER NOT NULL DEFAULT 0,

                            created_at REAL NOT NULL,

                            UNIQUE(user_id, document_id)

                        );



                        CREATE INDEX IF NOT EXISTS idx_saved_notices_user ON saved_notices(user_id);

                        CREATE INDEX IF NOT EXISTS idx_saved_notices_doc ON saved_notices(document_id);



                        INSERT INTO schema_migrations (version, applied_at, description)

                        VALUES (3, strftime('%s', 'now'), 'Add user-isolated saved notices and weekly action planner');

                        """

                    )



                if 4 not in applied_versions:

                    conn.executescript(

                        """

                        CREATE TABLE IF NOT EXISTS user_notifications (

                            id TEXT PRIMARY KEY,

                            user_id TEXT NOT NULL,

                            title TEXT NOT NULL,

                            message TEXT NOT NULL,

                            type TEXT NOT NULL DEFAULT 'info',

                            document_id TEXT,

                            is_read INTEGER NOT NULL DEFAULT 0,

                            is_dismissed INTEGER NOT NULL DEFAULT 0,

                            created_at REAL NOT NULL

                        );



                        CREATE INDEX IF NOT EXISTS idx_notifications_user ON user_notifications(user_id, is_dismissed);



                        CREATE TABLE IF NOT EXISTS user_activities (

                            id TEXT PRIMARY KEY,

                            user_id TEXT NOT NULL,

                            activity_type TEXT NOT NULL,

                            title TEXT NOT NULL,

                            description TEXT NOT NULL,

                            document_id TEXT,

                            created_at REAL NOT NULL

                        );



                        CREATE INDEX IF NOT EXISTS idx_activities_user ON user_activities(user_id, created_at);



                        INSERT INTO schema_migrations (version, applied_at, description)

                        VALUES (4, strftime('%s', 'now'), 'Add user notifications and activity timeline');

                        """

                    )


                if 5 not in applied_versions:
                    conn.executescript(
                        """
                        CREATE TABLE IF NOT EXISTS user_preferences (
                            user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                            preferences_json TEXT NOT NULL,
                            updated_at REAL NOT NULL
                        );

                        CREATE TABLE IF NOT EXISTS user_checklist_progress (
                            user_id TEXT NOT NULL,
                            item_id TEXT NOT NULL,
                            completed INTEGER NOT NULL DEFAULT 1,
                            completed_at REAL NOT NULL,
                            PRIMARY KEY(user_id, item_id)
                        );

                        CREATE INDEX IF NOT EXISTS idx_user_checklist_user ON user_checklist_progress(user_id);

                        INSERT INTO schema_migrations (version, applied_at, description)
                        VALUES (5, strftime('%s', 'now'), 'Add user preferences and persistent checklist progress');
                        """
                    )

                if 6 not in applied_versions:
                    conn.executescript(
                        """
                        CREATE TABLE IF NOT EXISTS human_review_items (
                            id TEXT PRIMARY KEY,
                            document_id TEXT NOT NULL,
                            page_number INTEGER NOT NULL DEFAULT 1,
                            item_index INTEGER NOT NULL DEFAULT 0,
                            original_text TEXT NOT NULL,
                            corrected_text TEXT,
                            confidence REAL NOT NULL,
                            bounding_box TEXT,
                            status TEXT NOT NULL DEFAULT 'pending',
                            reason TEXT NOT NULL,
                            field_name TEXT,
                            created_at REAL NOT NULL,
                            updated_at REAL NOT NULL,
                            FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE
                        );

                        CREATE INDEX IF NOT EXISTS idx_review_items_doc ON human_review_items(document_id);
                        CREATE INDEX IF NOT EXISTS idx_review_items_status ON human_review_items(status);

                        INSERT INTO schema_migrations (version, applied_at, description)
                        VALUES (6, strftime('%s', 'now'), 'Add persistent human review items table for uncertain OCR text and corrections');
                        """
                    )

                if 7 not in applied_versions:
                    conn.executescript(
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
                            language_confidence REAL DEFAULT 1.0,
                            ocr_engine TEXT,
                            model_used TEXT,
                            processing_time_ms REAL,
                            analysis_duration_s REAL,
                            status TEXT NOT NULL DEFAULT 'ingested',
                            error_message TEXT,
                            testing_batch TEXT NOT NULL DEFAULT 'ui_manual',
                            evaluation_result_json TEXT,
                            created_at REAL NOT NULL,
                            updated_at REAL NOT NULL
                        );

                        CREATE INDEX IF NOT EXISTS idx_ocr_test_doc ON ocr_test_records(document_id);
                        CREATE INDEX IF NOT EXISTS idx_ocr_test_lang ON ocr_test_records(detected_language);
                        CREATE INDEX IF NOT EXISTS idx_ocr_test_batch ON ocr_test_records(testing_batch);
                        CREATE INDEX IF NOT EXISTS idx_ocr_test_hash ON ocr_test_records(file_hash);

                        INSERT INTO schema_migrations (version, applied_at, description)
                        VALUES (7, strftime('%s', 'now'), 'Add persistent ocr_test_records table for archived test notices and evaluations');
                        """
                    )

            # Non-destructive backward-compatible owner_id columns (legacy rows stay NULL)
            doc_cols = {r[1] for r in conn.execute("PRAGMA table_info(documents)").fetchall()}
            if "owner_id" not in doc_cols:
                conn.execute("ALTER TABLE documents ADD COLUMN owner_id TEXT;")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_owner ON documents(owner_id);")
            ocr_cols = {r[1] for r in conn.execute("PRAGMA table_info(ocr_test_records)").fetchall()}
            if "owner_id" not in ocr_cols:
                conn.execute("ALTER TABLE ocr_test_records ADD COLUMN owner_id TEXT;")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_ocr_test_owner ON ocr_test_records(owner_id);")

            # Seed demo library notices if available

            self.seed_demo_library()

            # Ensure single default citizen exists in background
            self._ensure_default_citizen()



    # -------------------------------------------------------------------------

    # File Storage Helpers

    # -------------------------------------------------------------------------



    def _get_r2_reconciler(self, storage_sync_inst: Any):
        from notice2action.storage.r2_reconciler import R2Reconciler

        reconciler = getattr(self, "_r2_reconciler", None)
        if reconciler is None or getattr(reconciler, "_storage_sync", None) is not storage_sync_inst:
            reconciler = R2Reconciler(self, storage_sync_inst)
            self._r2_reconciler = reconciler
        return reconciler

    def _sync_file_to_remote(
        self,
        target_path: Path,
        safe_filename: str,
        content_type: str = "application/octet-stream",
    ) -> bool:
        """Best-effort R2 upload helper meant to be called OUTSIDE self._lock.
        Records durable sync state via R2Reconciler and never deletes the local original."""
        remote_key = f"uploads/{safe_filename}"
        try:
            from notice2action.storage.storage_sync import storage_sync
            if not storage_sync.is_configured:
                return False
            reconciler = self._get_r2_reconciler(storage_sync)
            outcome = reconciler.sync_file_with_retry(
                target_path,
                remote_key=remote_key,
                content_type=content_type,
                max_attempts=1,
            )
            synced = outcome.get("status") == "synced"
            if not synced:
                logger.warning(
                    "R2 sync failed for uploaded file %s (local copy preserved): %s",
                    safe_filename,
                    outcome.get("error") or "upload returned false",
                    extra={
                        "event": "r2_upload_sync_failed",
                        "r2_sync_status": outcome.get("status") or "failed",
                        "remote_key": remote_key,
                        "local_file": safe_filename,
                    },
                )
            return synced
        except Exception as exc:
            logger.warning(
                "R2 sync exception for uploaded file %s (local copy preserved): %s",
                safe_filename,
                exc,
                extra={
                    "event": "r2_upload_sync_error",
                    "r2_sync_status": "error",
                    "remote_key": remote_key,
                    "local_file": safe_filename,
                    "error": str(exc),
                },
            )
            return False

    def store_file(
        self,
        content_bytes: bytes,
        original_filename: str,
        sync_remote: bool = True,
        content_type: str = "application/octet-stream",
    ) -> Tuple[Path, str]:

        """

        Stores binary document bytes atomically in managed directory named by SHA-256.

        Prevents path traversal, partial writes, and filename collisions.

        """

        file_hash = hashlib.sha256(content_bytes).hexdigest()

        ext = Path(original_filename).suffix.lower()

        if not ext or len(ext) > 10:

            ext = ".bin"

        safe_filename = f"{file_hash[:16]}_{int(time.time())}{ext}"

        target_path = self.uploads_dir / safe_filename

        # Atomic temp-file write + os.replace so concurrent writes never corrupt files
        tmp_path = self.uploads_dir / f".{safe_filename}.{uuid.uuid4().hex[:8]}.tmp"
        try:
            tmp_path.write_bytes(content_bytes)
            os.replace(str(tmp_path), str(target_path))
        except Exception:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except Exception:
                pass
            raise

        if sync_remote:
            self._sync_file_to_remote(target_path, safe_filename, content_type=content_type)

        return target_path, file_hash



    # -------------------------------------------------------------------------

    # Document Operations

    # -------------------------------------------------------------------------



    def save_document(

        self,

        raw_text: str,

        filename: str = "notice.txt",

        content_bytes: Optional[bytes] = None,

        mime_type: str = "text/plain",

        source_language: str = "en",

        detected_language: str = "en",

        language_confidence: float = 1.0,

        is_mixed_language: bool = False,

        ocr_confidence: Optional[float] = None,

        ocr_engine: Optional[str] = None,

        doc_id: Optional[str] = None,

        owner_id: Optional[str] = None,

    ) -> DocumentRecord:

        """Saves a document and its raw extracted text persistently.

        Local file writes and remote R2 sync run strictly OUTSIDE self._lock so
        slow or failing network uploads never block SQLite operations.
        """

        doc_id = doc_id or str(uuid.uuid4())
        stored_path: Optional[Path] = None
        stored_path_str: Optional[str] = None

        if content_bytes is not None:
            stored_path, f_hash = self.store_file(
                content_bytes,
                filename,
                sync_remote=False,
                content_type=mime_type,
            )
            try:
                stored_path_str = str(stored_path.relative_to(PROJECT_ROOT))
            except Exception:
                stored_path_str = str(stored_path)
            file_size = len(content_bytes)
        else:
            raw_bytes = raw_text.encode("utf-8")
            f_hash = hashlib.sha256(raw_bytes).hexdigest()
            file_size = len(raw_bytes)

        now = time.time()

        record = DocumentRecord(
            id=doc_id,
            filename=filename,
            file_path=stored_path_str,
            file_hash=f_hash,
            file_size_bytes=file_size,
            mime_type=mime_type,
            source_language=source_language,
            detected_language=detected_language,
            language_confidence=language_confidence,
            is_mixed_language=is_mixed_language,
            raw_text=raw_text,
            ocr_confidence=ocr_confidence,
            ocr_engine=ocr_engine,
            created_at=now,
            updated_at=now,
        )

        with self._lock:
            conn = self.get_connection()

            with conn:

                conn.execute(

                    """

                    INSERT INTO documents (

                        id, filename, file_path, file_hash, file_size_bytes,

                        mime_type, source_language, detected_language, language_confidence,

                        is_mixed_language, raw_text, ocr_confidence, ocr_engine,

                        created_at, updated_at, owner_id

                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)

                    ON CONFLICT(id) DO UPDATE SET

                        filename=excluded.filename,

                        raw_text=excluded.raw_text,

                        source_language=excluded.source_language,

                        detected_language=excluded.detected_language,

                        language_confidence=excluded.language_confidence,

                        is_mixed_language=excluded.is_mixed_language,

                        ocr_confidence=excluded.ocr_confidence,

                        updated_at=excluded.updated_at,

                        owner_id=COALESCE(documents.owner_id, excluded.owner_id);

                    """,

                    (

                        record.id,

                        record.filename,

                        record.file_path,

                        record.file_hash,

                        record.file_size_bytes,

                        record.mime_type,

                        record.source_language,

                        record.detected_language,

                        record.language_confidence,

                        bool(record.is_mixed_language),

                        record.raw_text,

                        record.ocr_confidence,

                        record.ocr_engine,

                        record.created_at,

                        record.updated_at,

                        owner_id,

                    ),

                )

        # Remote R2 upload executes strictly after releasing self._lock.
        if stored_path is not None:
            self._sync_file_to_remote(stored_path, stored_path.name, content_type=mime_type)

        return record

    def update_document_text(self, doc_id: str, raw_text: str) -> bool:
        """Updates the raw_text and updated_at timestamp of an existing document."""
        with self._lock:
            conn = self.get_connection()
            now = time.time()
            with conn:
                cur = conn.execute(
                    "UPDATE documents SET raw_text = ?, updated_at = ? WHERE id = ?;",
                    (raw_text, now, doc_id),
                )
                return cur.rowcount > 0



    def get_document(self, doc_id: str) -> Optional[DocumentRecord]:

        """Retrieves a document by ID."""

        conn = self.get_connection()

        cur = conn.execute("SELECT * FROM documents WHERE id = ?;", (doc_id,))

        row = cur.fetchone()

        if not row:

            return None

        return DocumentRecord(

            id=row["id"],

            filename=row["filename"],

            file_path=row["file_path"],

            file_hash=row["file_hash"],

            file_size_bytes=row["file_size_bytes"],

            mime_type=row["mime_type"],

            source_language=row["source_language"],

            detected_language=row["detected_language"],

            language_confidence=row["language_confidence"],

            is_mixed_language=bool(row["is_mixed_language"]),

            raw_text=row["raw_text"],

            ocr_confidence=row["ocr_confidence"],

            ocr_engine=row["ocr_engine"],

            created_at=row["created_at"],

            updated_at=row["updated_at"],

        )



    def list_documents(self, limit: int = 50, offset: int = 0) -> List[DocumentRecord]:

        """Lists saved documents ordered by most recent."""

        conn = self.get_connection()

        cur = conn.execute(

            "SELECT * FROM documents ORDER BY created_at DESC LIMIT ? OFFSET ?;",

            (limit, offset),

        )

        records = []

        for row in cur.fetchall():

            records.append(

                DocumentRecord(

                    id=row["id"],

                    filename=row["filename"],

                    file_path=row["file_path"],

                    file_hash=row["file_hash"],

                    file_size_bytes=row["file_size_bytes"],

                    mime_type=row["mime_type"],

                    source_language=row["source_language"],

                    detected_language=row["detected_language"],

                    language_confidence=row["language_confidence"],

                    is_mixed_language=bool(row["is_mixed_language"]),

                    raw_text=row["raw_text"],

                    ocr_confidence=row["ocr_confidence"],

                    ocr_engine=row["ocr_engine"],

                    created_at=row["created_at"],

                    updated_at=row["updated_at"],

                )

            )

        return records



    # -------------------------------------------------------------------------

    # Analysis & Grounded Facts Operations

    # -------------------------------------------------------------------------



    def save_analysis(

        self,

        session_id: str,

        fingerprint: str,

        structured_notice: Dict[str, Any],

        six_core_fields: Dict[str, Any],

        summary: Dict[str, Any],

        action_checklist: Dict[str, Any],

        document_id: Optional[str] = None,

        reading_level: str = "standard",

        source_language: str = "en",

        output_language: str = "en",

        model_used: str = "gemma4:latest",

        inference_duration: Optional[float] = None,

        analysis_id: Optional[str] = None,

    ) -> AnalysisRecord:

        """Saves a complete grounded analysis, extracted fields, and checklist steps."""

        with self._lock:

            analysis_id = analysis_id or str(uuid.uuid4())

            now = time.time()



            record = AnalysisRecord(

                id=analysis_id,

                document_id=document_id,

                session_id=session_id,

                fingerprint=fingerprint,

                reading_level=reading_level,

                source_language=source_language,

                output_language=output_language,

                structured_notice=structured_notice,

                six_core_fields=six_core_fields,

                summary=summary,

                action_checklist=action_checklist,

                model_used=model_used,

                inference_duration=inference_duration,

                is_stale=False,

                created_at=now,

            )



            conn = self.get_connection()

            with conn:

                conn.execute(

                    """

                    INSERT INTO analyses (

                        id, document_id, session_id, fingerprint, reading_level,

                        source_language, output_language, structured_notice_json,

                        six_core_fields_json, summary_json, action_checklist_json,

                        model_used, inference_duration, is_stale, created_at

                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);

                    """,

                    (

                        record.id,

                        record.document_id,

                        record.session_id,

                        record.fingerprint,

                        record.reading_level,

                        record.source_language,

                        record.output_language,

                        json.dumps(record.structured_notice, ensure_ascii=False),

                        json.dumps(record.six_core_fields, ensure_ascii=False),

                        json.dumps(record.summary, ensure_ascii=False),

                        json.dumps(record.action_checklist, ensure_ascii=False),

                        record.model_used,

                        record.inference_duration,

                        False,

                        record.created_at,

                    ),

                )



                # Persist individual checklist items into checklist_items table

                items = action_checklist.get("items", [])

                for idx, item in enumerate(items, 1):

                    item_id = item.get("id") or f"{analysis_id}_step_{idx}"

                    title = item.get("title") or f"Step {idx}"

                    action = item.get("action") or ""

                    deadline = item.get("deadline")

                    mandatory = bool(item.get("is_mandatory", True))



                    conn.execute(

                        """

                        INSERT INTO checklist_items (

                            id, analysis_id, document_id, fingerprint, step_number,

                            title, action, deadline, mandatory, completed, completed_at

                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)

                        ON CONFLICT(id) DO UPDATE SET

                            title=excluded.title,

                            action=excluded.action,

                            deadline=excluded.deadline;

                        """,

                        (

                            item_id,

                            record.id,

                            record.document_id,

                            record.fingerprint,

                            idx,

                            title,

                            action,

                            deadline,

                            mandatory,

                            False,

                            None,

                        ),

                    )



            return record

    def update_document_text(self, doc_id: str, raw_text: str) -> bool:
        """Updates the raw_text and updated_at timestamp of an existing document."""
        with self._lock:
            conn = self.get_connection()
            now = time.time()
            with conn:
                cur = conn.execute(
                    "UPDATE documents SET raw_text = ?, updated_at = ? WHERE id = ?;",
                    (raw_text, now, doc_id),
                )
                return cur.rowcount > 0



    def get_analysis_by_fingerprint(self, fingerprint: str) -> Optional[AnalysisRecord]:

        """Retrieves the latest analysis matching the notice text fingerprint."""

        conn = self.get_connection()

        cur = conn.execute(

            """

            SELECT * FROM analyses

            WHERE fingerprint = ?

            ORDER BY created_at DESC LIMIT 1;

            """,

            (fingerprint,),

        )

        row = cur.fetchone()

        if not row:

            return None

        return self._row_to_analysis_record(row)



    def get_analysis(self, analysis_id: str) -> Optional[AnalysisRecord]:

        """Retrieves an analysis by ID."""

        conn = self.get_connection()

        cur = conn.execute("SELECT * FROM analyses WHERE id = ?;", (analysis_id,))

        row = cur.fetchone()

        if not row:

            return None

        return self._row_to_analysis_record(row)



    def _row_to_analysis_record(self, row: sqlite3.Row) -> AnalysisRecord:

        return AnalysisRecord(

            id=row["id"],

            document_id=row["document_id"],

            session_id=row["session_id"],

            fingerprint=row["fingerprint"],

            reading_level=row["reading_level"],

            source_language=row["source_language"],

            output_language=row["output_language"],

            structured_notice=json.loads(row["structured_notice_json"]),

            six_core_fields=json.loads(row["six_core_fields_json"]),

            summary=json.loads(row["summary_json"]),

            action_checklist=json.loads(row["action_checklist_json"]),

            model_used=row["model_used"],

            inference_duration=row["inference_duration"],

            is_stale=bool(row["is_stale"]),

            created_at=row["created_at"],

        )



    # -------------------------------------------------------------------------

    # Checklist Item State Persistence

    # -------------------------------------------------------------------------



    def set_checklist_item_completed(self, item_id: str, completed: bool) -> bool:

        """Updates the completion state of a checklist item persistently."""

        with self._lock:

            conn = self.get_connection()

            now = time.time() if completed else None

            with conn:

                cur = conn.execute(

                    """

                    UPDATE checklist_items

                    SET completed = ?, completed_at = ?

                    WHERE id = ?;

                    """,

                    (bool(completed), now, item_id),

                )

                return cur.rowcount > 0



    def get_checklist_items_for_fingerprint(self, fingerprint: str) -> List[ChecklistItemRecord]:

        """Gets all persisted checklist items for a given notice fingerprint."""

        conn = self.get_connection()

        cur = conn.execute(

            """

            SELECT * FROM checklist_items

            WHERE fingerprint = ?

            ORDER BY step_number ASC;

            """,

            (fingerprint,),

        )

        items = []

        for row in cur.fetchall():

            items.append(

                ChecklistItemRecord(

                    id=row["id"],

                    analysis_id=row["analysis_id"],

                    document_id=row["document_id"],

                    fingerprint=row["fingerprint"],

                    step_number=row["step_number"],

                    title=row["title"],

                    action=row["action"],

                    deadline=row["deadline"],

                    mandatory=bool(row["mandatory"]),

                    completed=bool(row["completed"]),

                    completed_at=row["completed_at"],

                )

            )

        return items



    # -------------------------------------------------------------------------

    # User Confirmations & Follow-up Q&A

    # -------------------------------------------------------------------------



    def save_user_confirmation(

        self,

        field_name: str,

        confirmed_value: str,

        original_value: Optional[str] = None,

        document_id: Optional[str] = None,

    ) -> str:

        """Stores user corrections/confirmations for ambiguous fields."""

        with self._lock:

            conf_id = str(uuid.uuid4())

            conn = self.get_connection()

            with conn:

                conn.execute(

                    """

                    INSERT INTO user_confirmations (

                        id, document_id, field_name, original_value, confirmed_value, created_at

                    ) VALUES (?, ?, ?, ?, ?, ?);

                    """,

                    (conf_id, document_id, field_name, original_value, confirmed_value, time.time()),

                )

            return conf_id



    def save_qa_interaction(

        self,

        session_id: str,

        question: str,

        answer: str,

        is_supported: bool,

        evidence_quote: Optional[str] = None,

        target_lang: str = "en",

        document_id: Optional[str] = None,

    ) -> str:

        """Persists a grounded Q&A interaction."""

        with self._lock:

            qa_id = str(uuid.uuid4())

            conn = self.get_connection()

            with conn:

                conn.execute(

                    """

                    INSERT INTO qa_interactions (

                        id, document_id, session_id, question, answer,

                        is_supported, evidence_quote, target_lang, created_at

                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);

                    """,

                    (

                        qa_id,

                        document_id,

                        session_id,

                        question,

                        answer,

                        bool(is_supported),

                        evidence_quote,

                        target_lang,

                        time.time(),

                    ),

                )

            return qa_id



    def get_qa_history(self, session_id: str) -> List[Dict[str, Any]]:

        """Retrieves Q&A history for a session."""

        conn = self.get_connection()

        cur = conn.execute(

            """

            SELECT * FROM qa_interactions

            WHERE session_id = ?

            ORDER BY created_at ASC;

            """,

            (session_id,),

        )

        res = []

        for r in cur.fetchall():

            res.append({

                "id": r["id"],

                "question": r["question"],

                "answer": r["answer"],

                "is_supported": bool(r["is_supported"]),

                "evidence_quote": r["evidence_quote"],

                "target_lang": r["target_lang"],

                "created_at": r["created_at"],

            })

        return res



    # -------------------------------------------------------------------------

    # Demo Library Registry

    # -------------------------------------------------------------------------



    def register_demo(

        self,

        demo_id: str,

        title: str,

        category: str,

        source_file: str,

        format_type: str,

        source_lang: str,

        target_lang: str,

        manifest_data: Dict[str, Any],

        is_synthetic: bool = True,

    ) -> None:

        """Registers a sample demo notice in the persistent registry."""

        with self._lock:

            conn = self.get_connection()

            with conn:

                conn.execute(

                    """

                    INSERT INTO demo_registry (

                        id, title, category, source_file, format,

                        source_lang, target_lang, is_synthetic, manifest_data_json, created_at

                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)

                    ON CONFLICT(id) DO UPDATE SET

                        title=excluded.title,

                        category=excluded.category,

                        source_file=excluded.source_file,

                        format=excluded.format,

                        source_lang=excluded.source_lang,

                        target_lang=excluded.target_lang,

                        manifest_data_json=excluded.manifest_data_json;

                    """,

                    (

                        demo_id,

                        title,

                        category,

                        source_file,

                        format_type,

                        source_lang,

                        target_lang,

                        bool(is_synthetic),

                        json.dumps(manifest_data, ensure_ascii=False),

                        time.time(),

                    ),

                )



    def list_demos(

        self,

        category: Optional[str] = None,

        source_lang: Optional[str] = None,

        format_type: Optional[str] = None,

        search_query: Optional[str] = None,

    ) -> List[Dict[str, Any]]:

        """Searches and filters registered demo library notices."""

        conn = self.get_connection()

        query = "SELECT * FROM demo_registry WHERE 1=1"

        params: List[Any] = []



        if category:

            query += " AND category = ?"

            params.append(category)

        if source_lang:

            query += " AND source_lang = ?"

            params.append(source_lang)

        if format_type:

            query += " AND format = ?"

            params.append(format_type)

        if search_query:

            query += " AND (title LIKE ? OR manifest_data_json LIKE ?)"

            term = f"%{search_query}%"

            params.extend([term, term])



        query += " ORDER BY id ASC;"

        cur = conn.execute(query, params)

        demos = []

        for r in cur.fetchall():
            m_data = json.loads(r["manifest_data_json"]) if r["manifest_data_json"] else {}
            demos.append({

                "id": r["id"],

                "title": r["title"],

                "category": r["category"],

                "source_file": r["source_file"],

                "format": r["format"],

                "source_lang": r["source_lang"],

                "target_lang": r["target_lang"],

                "is_synthetic": bool(r["is_synthetic"]),

                "manifest_data": m_data,

                "word_count": m_data.get("word_count", 0),

                "created_at": r["created_at"],

            })

        return demos



    def seed_demo_library(self, manifest_path: Optional[Path] = None) -> int:

        """Reads demo library manifest.json and registers all notices into SQLite."""

        target_manifest = manifest_path or (PROJECT_ROOT / "tests" / "fixtures" / "demo_library" / "manifest.json")

        if not target_manifest.is_file():

            return 0

        try:

            items = json.loads(target_manifest.read_text(encoding="utf-8"))

            count = 0

            for item in items:

                self.register_demo(

                    demo_id=item["id"],

                    title=item["title"],

                    category=item["category"],

                    source_file=item["file_path"],

                    format_type=item["format"],

                    source_lang=item["source_language"],

                    target_lang=item["suggested_output_language"],

                    manifest_data=item,

                    is_synthetic=item.get("is_synthetic", True),

                )

                count += 1

            return count

        except Exception:

            return 0



    # -------------------------------------------------------------------------

    def _ensure_default_citizen(self) -> None:
        """
        Ensures the local development default citizen user exists in non-production environments only
        when explicitly configured via DEV_DEFAULT_CITIZEN_PASSWORD.
        Disabled in APP_ENV=production to prevent seeding development credentials.
        """
        if os.getenv("APP_ENV", "development").lower() == "production":
            return
        raw_password = (os.getenv("DEV_DEFAULT_CITIZEN_PASSWORD") or "").strip()
        if not raw_password:
            return
        email = (os.getenv("DEV_DEFAULT_CITIZEN_EMAIL") or "dev.citizen@local.invalid").strip()
        name = (os.getenv("DEV_DEFAULT_CITIZEN_NAME") or "Local Dev Citizen").strip()
        citizen_id = "e60d74f2-f629-4753-9272-6fa3e65cb61a"

        try:
            from notice2action.auth.security import hash_password, verify_password
            conn = self.get_connection()
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id, password_hash, is_verified FROM users WHERE lower(email) = lower(?)",
                (email,)
            )
            existing = cursor.fetchone()
            now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            now_epoch = time.time()

            with conn:
                if not existing:
                    pwd_hash = hash_password(raw_password)
                    conn.execute(
                        """
                        INSERT INTO users (id, email, name, password_hash, is_verified, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (citizen_id, email, name, pwd_hash, True, now_iso, now_iso),
                    )
                    prefs_json = '{"theme": "dark", "language": "en", "reading_level": "standard", "high_contrast": false}'
                    conn.execute(
                        """
                        INSERT INTO user_preferences (user_id, preferences_json, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT (user_id) DO NOTHING
                        """,
                        (citizen_id, prefs_json, now_epoch),
                    )
                else:
                    user_id = existing["id"] if hasattr(existing, "keys") else existing[0]
                    pwd_hash = existing["password_hash"] if hasattr(existing, "keys") else existing[1]
                    is_verified = existing["is_verified"] if hasattr(existing, "keys") else existing[2]

                    if not is_verified or not verify_password(raw_password, pwd_hash):
                        new_pwd_hash = hash_password(raw_password)
                        conn.execute(
                            """
                            UPDATE users SET password_hash = ?, is_verified = TRUE, updated_at = ? WHERE id = ?
                            """,
                            (new_pwd_hash, now_iso, user_id),
                        )
        except Exception:
            pass

        # App Settings & Preferences

    # -------------------------------------------------------------------------



    def set_setting(self, key: str, value: Any) -> None:

        """Sets an application setting."""

        with self._lock:

            conn = self.get_connection()

            with conn:

                conn.execute(

                    """

                    INSERT INTO app_settings (key, value_json, updated_at)

                    VALUES (?, ?, ?)

                    ON CONFLICT(key) DO UPDATE SET

                        value_json=excluded.value_json,

                        updated_at=excluded.updated_at;

                    """,

                    (key, json.dumps(value, ensure_ascii=False), time.time()),

                )



    def get_setting(self, key: str, default: Any = None) -> Any:

        """Gets an application setting."""

        conn = self.get_connection()

        cur = conn.execute("SELECT value_json FROM app_settings WHERE key = ?;", (key,))

        row = cur.fetchone()

        if not row:

            return default

        try:

            return json.loads(row["value_json"])

        except Exception:

            return default



    # -------------------------------------------------------------------------

    # Saved Notices & Weekly Action Planner Operations

    # -------------------------------------------------------------------------



    def save_notice_for_user(

        self,

        user_id: str,

        document_id: str,

        title: str,

        authority: Optional[str] = None,

        deadline: Optional[str] = None,

        raw_text: Optional[str] = None,

        assignment_title: Optional[str] = None,

        submission_date: Optional[str] = None,

        is_ambiguous_date: bool = False,

    ) -> Dict[str, Any]:

        """Saves a notice for a specific user with deduplication and metadata extraction."""

        with self._lock:

            conn = self.get_connection()

            rec_id = f"sn_{uuid.uuid4().hex[:12]}"

            now = time.time()

            with conn:

                conn.execute(

                    """

                    INSERT INTO saved_notices (

                        id, user_id, document_id, title, authority, deadline,

                        raw_text, assignment_title, submission_date, is_ambiguous_date, created_at

                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)

                    ON CONFLICT(user_id, document_id) DO UPDATE SET

                        title=excluded.title,

                        authority=excluded.authority,

                        deadline=excluded.deadline,

                        raw_text=excluded.raw_text,

                        assignment_title=excluded.assignment_title,

                        submission_date=excluded.submission_date,

                        is_ambiguous_date=excluded.is_ambiguous_date;

                    """,

                    (

                        rec_id,

                        user_id,

                        document_id,

                        title,

                        authority or "",

                        deadline or "",

                        raw_text or "",

                        assignment_title or "",

                        submission_date or "",

                        bool(is_ambiguous_date),

                        now,

                    ),

                )

            return {

                "id": rec_id,

                "user_id": user_id,

                "document_id": document_id,

                "title": title,

                "authority": authority or "",

                "deadline": deadline or "",

                "assignment_title": assignment_title or "",

                "submission_date": submission_date or "",

                "is_ambiguous_date": is_ambiguous_date,

                "created_at": now,

            }



    def unsave_notice_for_user(self, user_id: str, document_id: str) -> bool:

        """Removes a saved notice strictly for the specified user."""

        with self._lock:

            conn = self.get_connection()

            with conn:

                cur = conn.execute(

                    "DELETE FROM saved_notices WHERE user_id = ? AND document_id = ?;",

                    (user_id, document_id),

                )

                return cur.rowcount > 0



    def list_saved_notices_for_user(

        self, user_id: str, search_query: Optional[str] = None

    ) -> List[Dict[str, Any]]:

        """Retrieves all saved notices belonging strictly to the specified user."""

        with self._lock:

            conn = self.get_connection()

            if search_query and search_query.strip():

                pattern = f"%{search_query.strip().lower()}%"

                cur = conn.execute(

                    """

                    SELECT id, user_id, document_id, title, authority, deadline,

                           assignment_title, submission_date, is_ambiguous_date, created_at

                    FROM saved_notices

                    WHERE user_id = ? AND (

                        lower(title) LIKE ? OR

                        lower(authority) LIKE ? OR

                        lower(deadline) LIKE ? OR

                        lower(assignment_title) LIKE ? OR

                        lower(raw_text) LIKE ?

                    )

                    ORDER BY created_at DESC;

                    """,

                    (user_id, pattern, pattern, pattern, pattern, pattern),

                )

            else:

                cur = conn.execute(

                    """

                    SELECT id, user_id, document_id, title, authority, deadline,

                           assignment_title, submission_date, is_ambiguous_date, created_at

                    FROM saved_notices

                    WHERE user_id = ?

                    ORDER BY created_at DESC;

                    """,

                    (user_id,),

                )

            rows = cur.fetchall()

            return [

                {

                    "id": row["id"],

                    "user_id": row["user_id"],

                    "document_id": row["document_id"],

                    "title": row["title"],

                    "authority": row["authority"],

                    "deadline": row["deadline"],

                    "assignment_title": row["assignment_title"],

                    "submission_date": row["submission_date"],

                    "is_ambiguous_date": bool(row["is_ambiguous_date"]),

                    "created_at": row["created_at"],

                }

                for row in rows

            ]



    def is_notice_saved_for_user(self, user_id: str, document_id: str) -> bool:

        """Checks if a document is saved for a specific user."""

        with self._lock:

            conn = self.get_connection()

            cur = conn.execute(

                "SELECT 1 FROM saved_notices WHERE user_id = ? AND document_id = ? LIMIT 1;",

                (user_id, document_id),

            )

            return cur.fetchone() is not None



    # -------------------------------------------------------------------------

    # Data Purge & Reset

    # -------------------------------------------------------------------------



    # -------------------------------------------------------------------------

    # Notification Operations

    # -------------------------------------------------------------------------



    def create_notification(

        self,

        user_id: str,

        title: str,

        message: str,

        type: str = "info",

        document_id: Optional[str] = None,

    ) -> Dict[str, Any]:

        """Creates a persistent user notification."""

        with self._lock:

            conn = self.get_connection()

            notif_id = f"notif_{uuid.uuid4().hex[:12]}"

            now = time.time()

            with conn:

                conn.execute(

                    """

                    INSERT INTO user_notifications (

                        id, user_id, title, message, type, document_id, is_read, is_dismissed, created_at

                    ) VALUES (?, ?, ?, ?, ?, ?, 0, 0, ?);

                    """,

                    (notif_id, user_id, title, message, type, document_id, now),

                )

            return {

                "id": notif_id,

                "user_id": user_id,

                "title": title,

                "message": message,

                "type": type,

                "document_id": document_id,

                "is_read": False,

                "is_dismissed": False,

                "created_at": now,

            }



    def list_notifications_for_user(

        self, user_id: str, include_dismissed: bool = False

    ) -> List[Dict[str, Any]]:

        """Lists notifications for a user, sorted newest first."""

        with self._lock:

            conn = self.get_connection()

            query = """

                SELECT id, user_id, title, message, type, document_id, is_read, is_dismissed, created_at

                FROM user_notifications

                WHERE user_id = ?

            """

            params: List[Any] = [user_id]

            if not include_dismissed:

                query += " AND is_dismissed = 0"

            query += " ORDER BY created_at DESC LIMIT 50;"

            cur = conn.execute(query, params)

            return [

                {

                    "id": row["id"],

                    "user_id": row["user_id"],

                    "title": row["title"],

                    "message": row["message"],

                    "type": row["type"],

                    "document_id": row["document_id"],

                    "is_read": bool(row["is_read"]),

                    "is_dismissed": bool(row["is_dismissed"]),

                    "created_at": row["created_at"],

                }

                for row in cur.fetchall()

            ]



    def mark_notification_read(self, user_id: str, notification_id: str) -> bool:

        """Marks a notification as read."""

        with self._lock:

            conn = self.get_connection()

            with conn:

                cur = conn.execute(

                    "UPDATE user_notifications SET is_read = 1 WHERE id = ? AND user_id = ?;",

                    (notification_id, user_id),

                )

                return cur.rowcount > 0



    def mark_all_notifications_read(self, user_id: str) -> int:

        """Marks all active notifications as read for a user."""

        with self._lock:

            conn = self.get_connection()

            with conn:

                cur = conn.execute(

                    "UPDATE user_notifications SET is_read = 1 WHERE user_id = ? AND is_dismissed = 0;",

                    (user_id,),

                )

                return cur.rowcount



    def dismiss_notification(self, user_id: str, notification_id: str) -> bool:

        """Dismisses a notification (soft delete)."""

        with self._lock:

            conn = self.get_connection()

            with conn:

                cur = conn.execute(

                    "UPDATE user_notifications SET is_dismissed = 1 WHERE id = ? AND user_id = ?;",

                    (notification_id, user_id),

                )

                return cur.rowcount > 0



    # -------------------------------------------------------------------------

    # Activity Timeline Operations

    # -------------------------------------------------------------------------



    def record_activity(

        self,

        user_id: str,

        activity_type: str,

        title: str,

        description: str,

        document_id: Optional[str] = None,

    ) -> Dict[str, Any]:

        """Records an audit event in the user activity timeline."""

        with self._lock:

            conn = self.get_connection()

            act_id = f"act_{uuid.uuid4().hex[:12]}"

            now = time.time()

            with conn:

                conn.execute(

                    """

                    INSERT INTO user_activities (

                        id, user_id, activity_type, title, description, document_id, created_at

                    ) VALUES (?, ?, ?, ?, ?, ?, ?);

                    """,

                    (act_id, user_id, activity_type, title, description, document_id, now),

                )

            return {

                "id": act_id,

                "user_id": user_id,

                "activity_type": activity_type,

                "title": title,

                "description": description,

                "document_id": document_id,

                "created_at": now,

            }



    def list_activities_for_user(

        self, user_id: str, limit: int = 20

    ) -> List[Dict[str, Any]]:

        """Lists chronological activities for a user, newest first."""

        with self._lock:

            conn = self.get_connection()

            cur = conn.execute(

                """

                SELECT id, user_id, activity_type, title, description, document_id, created_at

                FROM user_activities

                WHERE user_id = ?

                ORDER BY created_at DESC

                LIMIT ?;

                """,

                (user_id, limit),

            )

            return [

                {

                    "id": row["id"],

                    "user_id": row["user_id"],

                    "activity_type": row["activity_type"],

                    "title": row["title"],

                    "description": row["description"],

                    "document_id": row["document_id"],

                    "created_at": row["created_at"],

                }

                for row in cur.fetchall()

            ]



    def purge_all_data(self) -> None:

        """Purges all user documents, analyses, checklists, Q&A, keeping migrations and demo registry."""

        with self._lock:

            conn = self.get_connection()

            with conn:

                conn.execute("DELETE FROM checklist_items;")

                conn.execute("DELETE FROM user_confirmations;")

                conn.execute("DELETE FROM qa_interactions;")

                conn.execute("DELETE FROM revision_comparisons;")

                conn.execute("DELETE FROM analyses;")

                conn.execute("DELETE FROM documents;")

                conn.execute("VACUUM;")



    # -------------------------------------------------------------------------
    # User Preferences & Checklist Progress (Migration 5)
    # -------------------------------------------------------------------------

    def get_user_preferences(self, user_id: str) -> Dict[str, Any]:
        """Returns persisted user preferences (language, accessibility, theme) or empty dict."""
        with self._lock:
            conn = self.get_connection()
            cur = conn.execute("SELECT preferences_json FROM user_preferences WHERE user_id = ?;", (user_id,))
            row = cur.fetchone()
            if row and row["preferences_json"]:
                try:
                    return json.loads(row["preferences_json"])
                except Exception:
                    return {}
            return {}

    def set_user_preferences(self, user_id: str, preferences: Dict[str, Any]) -> bool:
        """Upserts user preferences for an authenticated citizen."""
        with self._lock:
            conn = self.get_connection()
            now = time.time()
            pref_json = json.dumps(preferences)
            with conn:
                conn.execute(
                    """
                    INSERT INTO user_preferences (user_id, preferences_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET
                        preferences_json = excluded.preferences_json,
                        updated_at = excluded.updated_at;
                    """,
                    (user_id, pref_json, now),
                )
            return True

    def get_user_checklist_progress(self, user_id: str) -> Dict[str, bool]:
        """Returns a map of {item_id: completed_boolean} for the current user."""
        with self._lock:
            conn = self.get_connection()
            cur = conn.execute(
                "SELECT item_id, completed FROM user_checklist_progress WHERE user_id = ?;",
                (user_id,),
            )
            return {row["item_id"]: bool(row["completed"]) for row in cur.fetchall()}

    def set_user_checklist_progress(self, user_id: str, item_id: str, completed: bool) -> bool:
        """Persists the completion state of a checklist task for a specific user."""
        with self._lock:
            conn = self.get_connection()
            now = time.time()
            with conn:
                conn.execute(
                    """
                    INSERT INTO user_checklist_progress (user_id, item_id, completed, completed_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(user_id, item_id) DO UPDATE SET
                        completed = excluded.completed,
                        completed_at = excluded.completed_at;
                    """,
                    (user_id, item_id, bool(completed), now),
                )
            return True


    # -------------------------------------------------------------------------
    # Persistent Human Review System Methods
    # -------------------------------------------------------------------------

    def save_human_review_items(self, document_id: str, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Persists human review items for a document.
        Upserts review items preserving existing user corrections and statuses.
        """
        with self._lock:
            conn = self.get_connection()
            now = time.time()
            saved_items = []
            with conn:
                for idx, item in enumerate(items):
                    item_id = item.get("id") or str(uuid.uuid4())
                    page_num = item.get("page_number", 1)
                    orig_text = item.get("original_text") or item.get("text", "")
                    corrected = item.get("corrected_text") or item.get("suggested_text")
                    conf = float(item.get("confidence", 0.0))
                    box_json = json.dumps(item.get("box") or item.get("bounding_box") or [])
                    status = item.get("status", "pending")
                    if status in ("unresolved", "flagged_uncertain", "flagged"):
                        status = "pending"
                    reason = item.get("reason", "low_confidence")
                    field_name = item.get("field_name")

                    conn.execute(
                        """
                        INSERT INTO human_review_items (
                            id, document_id, page_number, item_index,
                            original_text, corrected_text, confidence,
                            bounding_box, status, reason, field_name,
                            created_at, updated_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            corrected_text = COALESCE(excluded.corrected_text, human_review_items.corrected_text),
                            status = excluded.status,
                            updated_at = excluded.updated_at;
                        """,
                        (
                            item_id, document_id, page_num, idx,
                            orig_text, corrected, conf,
                            box_json, status, reason, field_name,
                            now, now
                        ),
                    )
                    saved_items.append({
                        "id": item_id,
                        "document_id": document_id,
                        "page_number": page_num,
                        "item_index": idx,
                        "original_text": orig_text,
                        "corrected_text": corrected,
                        "confidence": conf,
                        "box": json.loads(box_json) if box_json else [],
                        "status": status,
                        "reason": reason,
                        "field_name": field_name,
                    })
            return saved_items

    def get_human_review_items(self, document_id: str, status: Optional[str] = None) -> Dict[str, Any]:
        """
        Fetches all persistent human review items for a document with count metrics.
        """
        with self._lock:
            conn = self.get_connection()
            cur_counts = conn.execute(
                """
                SELECT status, COUNT(*) as cnt
                FROM human_review_items
                WHERE document_id = ?
                GROUP BY status
                """,
                (document_id,),
            )
            counts = {row["status"]: row["cnt"] for row in cur_counts.fetchall()}
            total = sum(counts.values())
            pending = counts.get("pending", 0)
            corrected = counts.get("corrected", 0)
            verified = counts.get("verified", 0)
            ignored = counts.get("ignored", 0)

            query = "SELECT * FROM human_review_items WHERE document_id = ?"
            params: list[Any] = [document_id]
            if status:
                query += " AND status = ?"
                params.append(status)
            query += " ORDER BY page_number ASC, item_index ASC, created_at ASC"

            cur_items = conn.execute(query, tuple(params))
            items = []
            for row in cur_items.fetchall():
                box = []
                if row["bounding_box"]:
                    try:
                        box = json.loads(row["bounding_box"])
                    except Exception:
                        box = []
                items.append({
                    "id": row["id"],
                    "document_id": row["document_id"],
                    "page_number": row["page_number"],
                    "item_index": row["item_index"],
                    "original_text": row["original_text"],
                    "corrected_text": row["corrected_text"],
                    "confidence": row["confidence"],
                    "box": box,
                    "status": row["status"],
                    "reason": row["reason"],
                    "field_name": row["field_name"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                })

            return {
                "document_id": document_id,
                "total": total,
                "pending": pending,
                "corrected": corrected,
                "verified": verified,
                "ignored": ignored,
                "items": items,
            }

    def update_human_review_item(
        self,
        item_id: str,
        status: str,
        corrected_text: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Updates status and corrected text of a single review item.
        """
        with self._lock:
            conn = self.get_connection()
            now = time.time()
            with conn:
                cur = conn.execute("SELECT * FROM human_review_items WHERE id = ?", (item_id,))
                row = cur.fetchone()
                if not row:
                    return None
                corr = corrected_text if corrected_text is not None else row["corrected_text"]
                if status == "verified" and not corr:
                    fallback_text = (
                        row["suggested_text"]
                        if "suggested_text" in row.keys() and row["suggested_text"]
                        else row["original_text"]
                    )
                    if fallback_text:
                        corr = fallback_text
                conn.execute(
                    """
                    UPDATE human_review_items
                    SET status = ?, corrected_text = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (status, corr, now, item_id),
                )
            return self.get_human_review_items(row["document_id"])

    def apply_review_corrections(self, document_id: str) -> Dict[str, Any]:
        """
        Applies all corrected and verified review items to the canonical document text,
        preserving the raw original OCR text for auditability.
        """
        with self._lock:
            conn = self.get_connection()
            now = time.time()
            with conn:
                doc_cur = conn.execute("SELECT raw_text FROM documents WHERE id = ?", (document_id,))
                doc_row = doc_cur.fetchone()
                if not doc_row:
                    return {"document_id": document_id, "applied_count": 0, "error": "Document not found"}

                text = doc_row["raw_text"] or ""
                items_cur = conn.execute(
                    """
                    SELECT * FROM human_review_items 
                    WHERE document_id = ? 
                      AND status IN ('corrected', 'verified')
                      AND corrected_text IS NOT NULL
                    """,
                    (document_id,),
                )
                corrected_items = items_cur.fetchall()
                applied_count = 0

                for item in corrected_items:
                    orig = item["original_text"]
                    corr = item["corrected_text"]
                    if orig and corr and orig != corr and orig in text:
                        text = text.replace(orig, corr)
                        applied_count += 1

                conn.execute(
                    "UPDATE documents SET raw_text = ?, updated_at = ? WHERE id = ?",
                    (text, now, document_id),
                )

            return {
                "document_id": document_id,
                "applied_count": applied_count,
                "raw_text": text,
            }


    def backup_database(self, destination_path: Path) -> None:

        """Creates a hot, online backup of the SQLite database."""

        with self._lock:

            conn = self.get_connection()

            dest_conn = sqlite3.connect(str(destination_path))

            with dest_conn:

                conn.backup(dest_conn)

            dest_conn.close()

    def cleanup_stale_records(self) -> Dict[str, int]:
        """
        Purges expired sessions, expired/used auth tokens, and stale rate limit records.
        Returns a dictionary of deleted row counts for maintenance logging.
        """
        stats = {"expired_sessions": 0, "expired_tokens": 0, "stale_rate_limits": 0}
        try:
            now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            now_ts = time.time()
            with self._lock:
                conn = self.get_connection()
                with conn:
                    # 1. Expired sessions
                    cur = conn.execute("DELETE FROM sessions WHERE expires_at < ?;", (now_iso,))
                    stats["expired_sessions"] = cur.rowcount

                    # 2. Expired or used auth tokens
                    cur = conn.execute(
                        "DELETE FROM auth_tokens WHERE (used_at IS NOT NULL) OR (expires_at < ?);",
                        (now_iso,),
                    )
                    stats["expired_tokens"] = cur.rowcount

                    # 3. Stale rate limit windows older than 1 hour (3600 seconds)
                    cur = conn.execute("DELETE FROM rate_limits WHERE window_start < ?;", (now_ts - 3600.0,))
                    stats["stale_rate_limits"] = cur.rowcount
        except Exception:
            pass
        return stats

    def archive_test_file(
        self,
        content_bytes: bytes,
        filename: str,
        language: str = "en",
        batch: str = "ui_manual",
    ) -> Tuple[str, str]:
        """
        Permanently archives an uploaded PDF/image into an organized local directory:
        <db_dir>/ocr_test_archive/<lang>/<batch>/<sha16>_<safe_filename>.
        Never overwrites or deletes existing archived files.
        Returns (relative_or_abs_path_str, sha256_hex).
        """
        import re as _re

        file_hash = hashlib.sha256(content_bytes).hexdigest()
        safe_lang = _re.sub(r"[^a-zA-Z0-9_-]", "_", (language or "unknown").strip().lower()) or "unknown"
        safe_batch = _re.sub(r"[^a-zA-Z0-9_-]", "_", (batch or "ui_manual").strip().lower()) or "ui_manual"
        base_name = Path(filename or "notice.bin").name
        safe_name = _re.sub(r"[^a-zA-Z0-9._-]", "_", base_name) or "notice.bin"
        if len(safe_name) > 100:
            stem = Path(safe_name).stem[:80]
            ext = Path(safe_name).suffix[:16]
            safe_name = f"{stem}{ext}"

        archive_root = self.db_path.parent / "ocr_test_archive" / safe_lang / safe_batch
        archive_root.mkdir(parents=True, exist_ok=True)
        target = archive_root / f"{file_hash[:16]}_{safe_name}"
        if not target.exists():
            target.write_bytes(content_bytes)
        return str(target), file_hash

    def upsert_ocr_test_record(
        self,
        *,
        document_id: Optional[str] = None,
        analysis_id: Optional[str] = None,
        original_filename: str = "notice.bin",
        archive_path: Optional[str] = None,
        file_hash: Optional[str] = None,
        file_size_bytes: int = 0,
        mime_type: str = "application/octet-stream",
        selected_language: str = "auto",
        detected_language: str = "en",
        language_confidence: float = 1.0,
        ocr_engine: Optional[str] = None,
        model_used: Optional[str] = None,
        processing_time_ms: Optional[float] = None,
        analysis_duration_s: Optional[float] = None,
        status: str = "ingested",
        error_message: Optional[str] = None,
        testing_batch: str = "ui_manual",
        evaluation_result: Optional[Dict[str, Any]] = None,
        record_id: Optional[str] = None,
        owner_id: Optional[str] = None,
    ) -> str:
        """Creates or updates a persistent OCR test archive record linked to documents and analyses."""
        with self._lock:
            conn = self.get_connection()
            now = time.time()
            existing_id = record_id
            if not existing_id and document_id:
                row = conn.execute(
                    "SELECT id FROM ocr_test_records WHERE document_id = ? ORDER BY created_at DESC LIMIT 1",
                    (document_id,),
                ).fetchone()
                if row:
                    existing_id = row["id"]

            eval_json = json.dumps(evaluation_result, ensure_ascii=False) if evaluation_result is not None else None
            with conn:
                if existing_id:
                    conn.execute(
                        """
                        UPDATE ocr_test_records
                        SET analysis_id = COALESCE(?, analysis_id),
                            archive_path = COALESCE(?, archive_path),
                            file_hash = COALESCE(?, file_hash),
                            file_size_bytes = CASE WHEN ? > 0 THEN ? ELSE file_size_bytes END,
                            selected_language = COALESCE(NULLIF(?, ''), selected_language),
                            detected_language = COALESCE(NULLIF(?, ''), detected_language),
                            language_confidence = COALESCE(?, language_confidence),
                            ocr_engine = COALESCE(?, ocr_engine),
                            model_used = COALESCE(?, model_used),
                            processing_time_ms = COALESCE(?, processing_time_ms),
                            analysis_duration_s = COALESCE(?, analysis_duration_s),
                            status = ?,
                            error_message = COALESCE(?, error_message),
                            testing_batch = COALESCE(NULLIF(?, ''), testing_batch),
                            evaluation_result_json = COALESCE(?, evaluation_result_json),
                            owner_id = COALESCE(owner_id, ?),
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            analysis_id,
                            archive_path,
                            file_hash,
                            file_size_bytes,
                            file_size_bytes,
                            selected_language,
                            detected_language,
                            language_confidence,
                            ocr_engine,
                            model_used,
                            processing_time_ms,
                            analysis_duration_s,
                            status,
                            error_message,
                            testing_batch,
                            eval_json,
                            owner_id,
                            now,
                            existing_id,
                        ),
                    )
                    return existing_id
                else:
                    rec_id = str(uuid.uuid4())
                    conn.execute(
                        """
                        INSERT INTO ocr_test_records (
                            id, document_id, analysis_id, original_filename, archive_path,
                            file_hash, file_size_bytes, mime_type, selected_language,
                            detected_language, language_confidence, ocr_engine, model_used,
                            processing_time_ms, analysis_duration_s, status, error_message,
                            testing_batch, evaluation_result_json, owner_id, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            rec_id,
                            document_id,
                            analysis_id,
                            original_filename,
                            archive_path,
                            file_hash,
                            file_size_bytes,
                            mime_type,
                            selected_language or "auto",
                            detected_language or "en",
                            language_confidence,
                            ocr_engine,
                            model_used,
                            processing_time_ms,
                            analysis_duration_s,
                            status,
                            error_message,
                            testing_batch or "ui_manual",
                            eval_json,
                            owner_id,
                            now,
                            now,
                        ),
                    )
                    return rec_id

    def document_exists(self, document_id: str) -> bool:
        """Returns True if a document row exists."""
        conn = self.get_connection()
        row = conn.execute("SELECT 1 FROM documents WHERE id = ? LIMIT 1", (document_id,)).fetchone()
        return bool(row)

    def checklist_item_exists(self, item_id: str) -> bool:
        """Returns True if a checklist_items row exists."""
        conn = self.get_connection()
        row = conn.execute("SELECT 1 FROM checklist_items WHERE id = ? LIMIT 1", (item_id,)).fetchone()
        return bool(row)

    def get_document_owner(self, document_id: str) -> Optional[str]:
        """Returns unambiguous owner_id for a document, or None if legacy/ambiguous."""
        conn = self.get_connection()
        row = conn.execute("SELECT owner_id FROM documents WHERE id = ? LIMIT 1", (document_id,)).fetchone()
        if row and row["owner_id"]:
            return row["owner_id"]
        saved_rows = conn.execute(
            "SELECT DISTINCT user_id FROM saved_notices WHERE document_id = ? AND user_id IS NOT NULL",
            (document_id,),
        ).fetchall()
        if len(saved_rows) == 1:
            return saved_rows[0]["user_id"]
        if len(saved_rows) == 0:
            act_rows = conn.execute(
                "SELECT DISTINCT user_id FROM user_activities WHERE document_id = ? AND user_id IS NOT NULL AND user_id NOT LIKE 'guest_%'",
                (document_id,),
            ).fetchall()
            if len(act_rows) == 1:
                return act_rows[0]["user_id"]
        return None

    def backfill_unambiguous_document_owners(self) -> Dict[str, int]:
        """Safely backfills documents.owner_id ONLY when a single unambiguous non-guest user exists."""
        conn = self.get_connection()
        with self._lock:
            rows = conn.execute("SELECT id FROM documents WHERE owner_id IS NULL").fetchall()
            backfilled = 0
            for r in rows:
                doc_id = r["id"]
                saved_rows = conn.execute(
                    "SELECT DISTINCT user_id FROM saved_notices WHERE document_id = ? AND user_id IS NOT NULL",
                    (doc_id,),
                ).fetchall()
                inferred_owner = None
                if len(saved_rows) == 1:
                    inferred_owner = saved_rows[0]["user_id"]
                elif len(saved_rows) == 0:
                    act_rows = conn.execute(
                        "SELECT DISTINCT user_id FROM user_activities WHERE document_id = ? AND user_id IS NOT NULL AND user_id NOT LIKE 'guest_%'",
                        (doc_id,),
                    ).fetchall()
                    if len(act_rows) == 1:
                        inferred_owner = act_rows[0]["user_id"]
                if inferred_owner:
                    conn.execute(
                        "UPDATE documents SET owner_id = ? WHERE id = ? AND owner_id IS NULL",
                        (inferred_owner, doc_id),
                    )
                    backfilled += 1
            conn.commit()
            remaining = conn.execute("SELECT count(*) FROM documents WHERE owner_id IS NULL").fetchone()[0]
            return {"backfilled": backfilled, "remaining_unowned": remaining}

    def get_checklist_item_owner(self, item_id: str) -> Optional[str]:
        """Returns owner_id for the document linked to a checklist item, if any."""
        conn = self.get_connection()
        row = conn.execute("SELECT document_id FROM checklist_items WHERE id = ? LIMIT 1", (item_id,)).fetchone()
        if row and row["document_id"]:
            return self.get_document_owner(row["document_id"])
        return None

    def list_ocr_test_records(
        self,
        language: Optional[str] = None,
        batch: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
        owner_id: Optional[str] = None,
        include_all: bool = False,
    ) -> List[Dict[str, Any]]:
        """Lists permanently archived OCR test records scoped by ownership and curated demos."""
        conn = self.get_connection()
        clauses = []
        params: List[Any] = []
        if not include_all:
            if owner_id:
                clauses.append("(r.testing_batch = 'language_validation' OR r.owner_id = ?)")
                params.append(owner_id)
            else:
                clauses.append("r.testing_batch = 'language_validation'")
        if language:
            clauses.append("(r.detected_language = ? OR r.selected_language = ?)")
            params.extend([language, language])
        if batch:
            clauses.append("r.testing_batch = ?")
            params.append(batch)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([limit, offset])
        rows = conn.execute(
            f"""
            SELECT r.*, d.raw_text AS ocr_text
            FROM ocr_test_records r
            LEFT JOIN documents d ON r.document_id = d.id
            {where}
            ORDER BY r.created_at DESC
            LIMIT ? OFFSET ?
            """,
            tuple(params),
        ).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            if item.get("evaluation_result_json"):
                try:
                    item["evaluation_result"] = json.loads(item["evaluation_result_json"])
                except Exception:
                    item["evaluation_result"] = None
            else:
                item["evaluation_result"] = None
            out.append(item)
        return out

    def get_ocr_test_record(self, record_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves a single archived OCR test record with full OCR text and linked AI analysis."""
        conn = self.get_connection()
        row = conn.execute(
            """
            SELECT r.*, d.raw_text AS ocr_text, d.file_path AS document_file_path
            FROM ocr_test_records r
            LEFT JOIN documents d ON r.document_id = d.id
            WHERE r.id = ? OR r.document_id = ?
            LIMIT 1
            """,
            (record_id, record_id),
        ).fetchone()
        if not row:
            return None
        item = dict(row)
        if item.get("evaluation_result_json"):
            try:
                item["evaluation_result"] = json.loads(item["evaluation_result_json"])
            except Exception:
                item["evaluation_result"] = None
        else:
            item["evaluation_result"] = None

        analysis_data = None
        if item.get("analysis_id"):
            arow = conn.execute("SELECT * FROM analyses WHERE id = ?", (item["analysis_id"],)).fetchone()
            if arow:
                analysis_data = dict(arow)
        elif item.get("document_id"):
            arow = conn.execute(
                "SELECT * FROM analyses WHERE document_id = ? ORDER BY created_at DESC LIMIT 1",
                (item["document_id"],),
            ).fetchone()
            if arow:
                analysis_data = dict(arow)

        if analysis_data:
            for k in ("structured_notice_json", "six_core_fields_json", "summary_json", "action_checklist_json"):
                if analysis_data.get(k):
                    try:
                        analysis_data[k.replace("_json", "")] = json.loads(analysis_data[k])
                    except Exception:
                        pass
        item["analysis"] = analysis_data
        return item





# Global Singleton instance

_db_manager_instance: Optional[DatabaseManager] = None

_db_lock = threading.Lock()





def get_db() -> DatabaseManager:

    """Returns the global singleton DatabaseManager instance."""

    global _db_manager_instance

    if _db_manager_instance is None:

        with _db_lock:

            if _db_manager_instance is None:

                _db_manager_instance = DatabaseManager()

    return _db_manager_instance


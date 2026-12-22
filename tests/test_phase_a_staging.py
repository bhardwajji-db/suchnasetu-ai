"""Phase A staging deployment verification tests (Render, R2, async OCR jobs, external AI consent)."""

from __future__ import annotations

import io
import time
from pathlib import Path

import yaml
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw


def test_render_yaml_phase_a_staging_contract():
    data = yaml.safe_load(Path("render.yaml").read_text(encoding="utf-8"))
    services = {s["name"]: s for s in data["services"]}
    api = services["sochnasetu-api"]
    env = {e["key"]: e for e in api["envVars"]}

    assert api["healthCheckPath"] == "/healthz"
    assert env["APP_ENV"]["value"] == "production"
    assert env["LLM_PROVIDER"]["value"] == "openrouter"
    assert env["ALLOW_EXTERNAL_AI_CONSENT_REQUIRED"]["value"] == "true"
    assert env["ENABLE_API_DOCS"]["value"] == "false"
    assert env["CORS_ALLOW_PAGES_DEV"]["value"] == "false"
    assert env["AUTH_COOKIE_SECURE"]["value"] == "true"
    assert env["SESSION_STORAGE_DIR"]["value"] == "/app/data/sessions"

    fe = services["sochnasetu-frontend"]
    fe_env = {e["key"]: e for e in fe["envVars"]}
    assert fe_env["VITE_API_BASE_URL"].get("sync") is False


def test_external_ai_requires_explicit_consent(monkeypatch):
    from notice2action.api.server import app

    monkeypatch.setenv("ALLOW_EXTERNAL_AI_CONSENT_REQUIRED", "true")
    client = TestClient(app)
    resp = client.post(
        "/api/analyze",
        json={"notice_text": "Official notice text", "provider": "openrouter"},
    )
    assert resp.status_code == 403
    assert "consent" in resp.json()["detail"].lower()


def test_async_ocr_job_lifecycle_and_owner_isolation():
    from notice2action.api.server import app
    from notice2action.api.auth_routes import get_current_user_or_guest

    img = Image.new("RGB", (400, 100), color="white")
    draw = ImageDraw.Draw(img)
    draw.text((10, 30), "TEST NOTICE 2026", fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    img_bytes = buf.getvalue()

    user_a = {"id": "ocr-job-user-a", "email": "oa@example.com", "is_guest": False}
    user_b = {"id": "ocr-job-user-b", "email": "ob@example.com", "is_guest": False}

    app.dependency_overrides[get_current_user_or_guest] = lambda: user_a
    try:
        client = TestClient(app)
        submit = client.post(
            "/api/ocr/jobs",
            files={"file": ("notice.png", img_bytes, "image/png")},
            data={"target_lang": "en"},
        )
        assert submit.status_code == 202
        body = submit.json()
        job_id = body["job_id"]
        assert body["status"] == "pending"

        # Poll until done (or failed)
        status_data = None
        for _ in range(40):
            poll = client.get(f"/api/ocr/jobs/{job_id}")
            assert poll.status_code == 200
            status_data = poll.json()
            if status_data["status"] in ("done", "failed"):
                break
            time.sleep(0.25)
        assert status_data is not None
        assert status_data["status"] in ("done", "failed")
        assert "owner_id" not in status_data

        # Cross-user access must be denied (403)
        app.dependency_overrides[get_current_user_or_guest] = lambda: user_b
        other_poll = client.get(f"/api/ocr/jobs/{job_id}")
        assert other_poll.status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user_or_guest, None)


def test_r2_storage_sync_graceful_when_unconfigured():
    from notice2action.storage.storage_sync import R2StorageSync

    sync = R2StorageSync(bucket_name="", account_id="", access_key_id="", secret_access_key="")
    assert sync.is_configured is False


def test_staging_healthz_fast_liveness():
    from notice2action.api.server import app

    client = TestClient(app)
    resp = client.get("/healthz")
    assert resp.status_code == 200


# ---------------------------------------------------------
# Negative Regression Tests (PA-AUD-001 .. PA-AUD-008)
# ---------------------------------------------------------


def test_external_ai_consent_blocks_all_llm_endpoints(monkeypatch):
    """PA-AUD-001: With ALLOW_EXTERNAL_AI_CONSENT_REQUIRED=true and LLM_PROVIDER=openrouter,
    every LLM-calling route must fail closed with 403 when external_ai_consent is absent."""
    from notice2action.api import server

    monkeypatch.setenv("ALLOW_EXTERNAL_AI_CONSENT_REQUIRED", "true")
    monkeypatch.setattr(server.config, "llm_provider", "openrouter")
    client = TestClient(server.app)

    # /api/analyze
    r_analyze = client.post("/api/analyze", json={"notice_text": "Private tax notice"})
    assert r_analyze.status_code == 403

    # /api/followup
    r_followup = client.post(
        "/api/followup",
        json={"question": "What is the deadline?", "notice_text": "Private tax notice"},
    )
    assert r_followup.status_code == 403

    # /api/revision-ledger/compare
    r_compare = client.post(
        "/api/revision-ledger/compare",
        json={"source_text": "Notice v1", "target_text": "Notice v2"},
    )
    assert r_compare.status_code == 403

    # /api/eligibility/extract-criteria
    r_extract = client.post(
        "/api/eligibility/extract-criteria",
        json={"notice_text": "Unique uncached notice text for PA-AUD-001"},
    )
    assert r_extract.status_code == 403

    # /api/eligibility/evaluate
    r_eval = client.post(
        "/api/eligibility/evaluate",
        json={
            "notice_text": "Unique uncached notice text for eligibility PA-AUD-001",
            "applicant_profile": {"age": 25},
        },
    )
    assert r_eval.status_code == 403

    # /api/translate-notice (with valid PlainLanguageSummary / ActionChecklist payload)
    summary_payload = {
        "about": "Test notice",
        "eligible": "All citizens",
        "actions": "Submit form",
        "documents": "ID proof",
        "deadline": "31 Dec 2026",
        "help_contact": "Helpdesk",
        "missing": "None",
    }
    checklist_payload = {"items": []}
    r_translate = client.post(
        "/api/translate-notice",
        json={
            "target_language": "hi",
            "summary_en": summary_payload,
            "checklist_en": checklist_payload,
        },
    )
    assert r_translate.status_code == 403


def test_translate_notice_enforces_session_ownership():
    """PA-AUD-002: /api/translate-notice must reject cross-user session_id access (403)."""
    from notice2action.api import server
    from notice2action.api.auth_routes import get_current_user_or_guest

    sess = server.session_store.create_session(
        {
            "raw_notice_text": "Confidential notice owned by User A",
            "owner_id": "translate-owner-a",
        }
    )
    user_b = {"id": "translate-owner-b", "email": "tb@example.com", "is_guest": False}
    server.app.dependency_overrides[get_current_user_or_guest] = lambda: user_b
    try:
        client = TestClient(server.app)
        resp = client.post(
            "/api/translate-notice",
            json={"session_id": sess.session_id, "target_language": "hi"},
        )
        assert resp.status_code == 403
    finally:
        server.app.dependency_overrides.pop(get_current_user_or_guest, None)
        try:
            server.session_store.delete_session(sess.session_id)
        except Exception:
            pass


def test_ocr_queue_never_evicts_active_jobs_and_prunes_expired():
    """PA-AUD-004: _prune_ocr_jobs_locked must expire old finished jobs and never evict active jobs."""
    from notice2action.api import server

    now = time.time()
    with server._OCR_JOBS_LOCK:
        original = dict(server._OCR_JOBS)
        try:
            server._OCR_JOBS.clear()
            server._OCR_JOBS["active-1"] = {
                "job_id": "active-1",
                "owner_id": "u1",
                "status": "processing",
                "created_at": now - 99999,
                "completed_at": None,
            }
            server._OCR_JOBS["expired-1"] = {
                "job_id": "expired-1",
                "owner_id": "u1",
                "status": "done",
                "created_at": now - 9999,
                "completed_at": now - (server._OCR_JOB_TTL_SECONDS + 10),
            }
            server._prune_ocr_jobs_locked(now)
            assert "active-1" in server._OCR_JOBS
            assert "expired-1" not in server._OCR_JOBS
        finally:
            server._OCR_JOBS.clear()
            server._OCR_JOBS.update(original)


def test_ocr_queue_enforces_per_owner_active_limit():
    """PA-AUD-004: A single owner cannot exceed _OCR_MAX_JOBS_PER_OWNER active jobs (429)."""
    from notice2action.api import server
    from notice2action.api.auth_routes import get_current_user_or_guest

    img = Image.new("RGB", (60, 40), color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    img_bytes = buf.getvalue()

    owner = {"id": "ocr-quota-owner", "email": "qo@example.com", "is_guest": False}
    server.app.dependency_overrides[get_current_user_or_guest] = lambda: owner
    with server._OCR_JOBS_LOCK:
        original = dict(server._OCR_JOBS)
        for i in range(server._OCR_MAX_JOBS_PER_OWNER):
            server._OCR_JOBS[f"seed-active-{i}"] = {
                "job_id": f"seed-active-{i}",
                "owner_id": "ocr-quota-owner",
                "status": "processing",
                "created_at": time.time(),
                "completed_at": None,
            }
    try:
        client = TestClient(server.app)
        resp = client.post(
            "/api/ocr/jobs",
            files={"file": ("limit.png", img_bytes, "image/png")},
        )
        assert resp.status_code == 429
    finally:
        server.app.dependency_overrides.pop(get_current_user_or_guest, None)
        with server._OCR_JOBS_LOCK:
            server._OCR_JOBS.clear()
            server._OCR_JOBS.update(original)


def test_r2_download_rejects_corrupt_sqlite_and_preserves_existing(tmp_path, monkeypatch):
    """PA-AUD-005: restore/download with verify_sqlite=True must reject corrupt data without touching target."""
    from notice2action.storage.storage_sync import R2StorageSync
    import requests

    target_db = tmp_path / "live.db"
    target_db.write_bytes(b"ORIGINAL_VALID_MARKER")

    class _FakeResp:
        status_code = 200
        text = ""

        def iter_content(self, chunk_size=65536):
            yield b"NOT A SQLITE DATABASE AT ALL"

    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: _FakeResp())
    sync = R2StorageSync(
        bucket_name="test-bucket",
        account_id="test-acct",
        access_key_id="ak",
        secret_access_key="sk",
    )
    ok = sync.download_file("suchnasetu.db", target_db, verify_sqlite=True)
    assert ok is False
    assert target_db.read_bytes() == b"ORIGINAL_VALID_MARKER"


def test_r2_backup_throttling(tmp_path, monkeypatch):
    """PA-AUD-003/PA-AUD-005: backup_database_throttled skips rapid repeated backups unless force=True."""
    import sqlite3
    from notice2action.storage.storage_sync import R2StorageSync

    db_file = tmp_path / "test.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()

    sync = R2StorageSync(
        bucket_name="test-bucket",
        account_id="test-acct",
        access_key_id="ak",
        secret_access_key="sk",
    )
    sync.backup_min_interval_seconds = 60.0
    calls = {"count": 0}

    def _fake_upload(local_path, remote_key, content_type="application/octet-stream"):
        calls["count"] += 1
        return True

    monkeypatch.setattr(sync, "upload_file", _fake_upload)
    assert sync.backup_database_throttled(db_file, force=False) is True
    assert sync.backup_database_throttled(db_file, force=False) is False
    assert sync.backup_database_throttled(db_file, force=True) is True
    assert calls["count"] == 2


def test_ci_workflow_includes_docker_build_job():
    """PA-AUD-008: GitHub Actions CI includes a Docker image build verification job (no push)."""
    ci_data = yaml.safe_load(Path(".github/workflows/ci.yml").read_text(encoding="utf-8"))
    assert "docker-build" in ci_data["jobs"]
    steps_text = " ".join(str(s.get("run", "")) for s in ci_data["jobs"]["docker-build"]["steps"])
    assert "docker build" in steps_text
    assert "docker push" not in steps_text


def test_store_file_syncs_to_r2_and_preserves_local_on_failure(tmp_path, monkeypatch):
    """Uploaded binary files are synced to R2 uploads/<name> and local copies are never deleted on failure."""
    from notice2action.storage.db import DatabaseManager
    from notice2action.storage import storage_sync as sync_mod

    db = DatabaseManager(db_path=tmp_path / "app.db", uploads_dir=tmp_path / "uploads")
    calls = []

    monkeypatch.setattr(sync_mod.storage_sync, "bucket_name", "test-bucket")
    monkeypatch.setattr(sync_mod.storage_sync, "access_key_id", "ak")
    monkeypatch.setattr(sync_mod.storage_sync, "secret_access_key", "sk")
    monkeypatch.setattr(sync_mod.storage_sync, "endpoint_url", "https://acct.r2.cloudflarestorage.com")

    def _failing_upload(local_path, remote_key, content_type="application/octet-stream"):
        calls.append((Path(local_path), remote_key))
        raise RuntimeError("Simulated R2 outage")

    monkeypatch.setattr(sync_mod.storage_sync, "upload_file", _failing_upload)

    data = b"%PDF-1.4 sample notice bytes"
    target_path, file_hash = db.store_file(data, "notice.pdf")
    db.close()

    assert target_path.is_file()
    assert target_path.read_bytes() == data
    assert len(calls) == 1
    assert calls[0][1] == f"uploads/{target_path.name}"
    assert len(file_hash) == 64


def test_ensure_local_file_verifies_sha256_and_blocks_traversal(tmp_path, monkeypatch):
    """Missing uploaded files restore only inside uploads_dir and reject SHA-256 mismatches."""
    import hashlib
    import requests
    from notice2action.storage.db import DatabaseManager
    from notice2action.storage import storage_sync as sync_mod

    uploads_dir = tmp_path / "uploads"
    db = DatabaseManager(db_path=tmp_path / "app.db", uploads_dir=uploads_dir)

    monkeypatch.setattr(sync_mod.storage_sync, "bucket_name", "test-bucket")
    monkeypatch.setattr(sync_mod.storage_sync, "access_key_id", "ak")
    monkeypatch.setattr(sync_mod.storage_sync, "secret_access_key", "sk")
    monkeypatch.setattr(sync_mod.storage_sync, "endpoint_url", "https://acct.r2.cloudflarestorage.com")

    good_bytes = b"VERIFIED_NOTICE_PAYLOAD_2026"
    good_sha = hashlib.sha256(good_bytes).hexdigest()

    class _FakeResp:
        status_code = 200
        text = ""

        def iter_content(self, chunk_size=65536):
            yield good_bytes

    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: _FakeResp())

    # Path traversal outside uploads_dir must be refused
    outside = tmp_path / "outside.pdf"
    assert db.ensure_local_file(outside, expected_sha256=good_sha) is False
    assert not outside.exists()

    # Tampered SHA-256 must be rejected
    bad_target = uploads_dir / "tampered.pdf"
    assert db.ensure_local_file(bad_target, expected_sha256="0" * 64) is False
    assert not bad_target.exists()

    # Valid SHA-256 restores atomically
    good_target = uploads_dir / "valid.pdf"
    assert db.ensure_local_file(good_target, expected_sha256=good_sha) is True
    assert good_target.read_bytes() == good_bytes
    db.close()


def test_restore_from_remote_refuses_to_overwrite_valid_db(tmp_path, monkeypatch):
    """restore_from_remote_storage(force=False) must never overwrite an existing valid SQLite DB."""
    from notice2action.storage.db import DatabaseManager
    from notice2action.storage import storage_sync as sync_mod

    db = DatabaseManager(db_path=tmp_path / "valid.db", uploads_dir=tmp_path / "uploads")
    monkeypatch.setattr(sync_mod.storage_sync, "bucket_name", "test-bucket")
    monkeypatch.setattr(sync_mod.storage_sync, "access_key_id", "ak")
    monkeypatch.setattr(sync_mod.storage_sync, "secret_access_key", "sk")
    monkeypatch.setattr(sync_mod.storage_sync, "endpoint_url", "https://acct.r2.cloudflarestorage.com")

    called = {"download": False}

    def _unexpected_download(*args, **kwargs):
        called["download"] = True
        return True

    monkeypatch.setattr(sync_mod.storage_sync, "download_file", _unexpected_download)
    assert db.restore_from_remote_storage(force=False) is False
    assert called["download"] is False
    db.close()


def test_save_document_uploads_to_r2_outside_db_lock(tmp_path, monkeypatch):
    """R2 upload in save_document() must execute strictly after releasing DatabaseManager._lock."""
    import threading
    from notice2action.storage.db import DatabaseManager
    from notice2action.storage import storage_sync as sync_mod

    db = DatabaseManager(db_path=tmp_path / "lock_test.db", uploads_dir=tmp_path / "uploads")
    monkeypatch.setattr(sync_mod.storage_sync, "bucket_name", "test-bucket")
    monkeypatch.setattr(sync_mod.storage_sync, "access_key_id", "ak")
    monkeypatch.setattr(sync_mod.storage_sync, "secret_access_key", "sk")
    monkeypatch.setattr(sync_mod.storage_sync, "endpoint_url", "https://acct.r2.cloudflarestorage.com")

    lock_was_free = {"ok": False, "content_type": None}

    def _probe_upload(local_path, remote_key, content_type="application/octet-stream"):
        lock_was_free["content_type"] = content_type
        probe_done = threading.Event()

        def _try_lock():
            acquired = db._lock.acquire(blocking=False)
            lock_was_free["ok"] = acquired
            if acquired:
                db._lock.release()
            probe_done.set()

        t = threading.Thread(target=_try_lock)
        t.start()
        probe_done.wait(timeout=2.0)
        t.join(timeout=2.0)
        return True

    monkeypatch.setattr(sync_mod.storage_sync, "upload_file", _probe_upload)
    rec = db.save_document(
        raw_text="Lock check notice",
        filename="notice.pdf",
        content_bytes=b"%PDF-1.4 lock check",
        mime_type="application/pdf",
        owner_id="user-lock-check",
    )
    db.close()

    assert rec.id
    assert lock_was_free["ok"] is True
    assert lock_was_free["content_type"] == "application/pdf"


def test_slow_r2_upload_does_not_block_unrelated_sqlite_ops(tmp_path, monkeypatch):
    """A stalled R2 upload on one thread must not block unrelated SQLite reads/writes on another thread."""
    import threading
    from notice2action.storage.db import DatabaseManager
    from notice2action.storage import storage_sync as sync_mod

    db = DatabaseManager(db_path=tmp_path / "slow_r2.db", uploads_dir=tmp_path / "uploads")
    monkeypatch.setattr(sync_mod.storage_sync, "bucket_name", "test-bucket")
    monkeypatch.setattr(sync_mod.storage_sync, "access_key_id", "ak")
    monkeypatch.setattr(sync_mod.storage_sync, "secret_access_key", "sk")
    monkeypatch.setattr(sync_mod.storage_sync, "endpoint_url", "https://acct.r2.cloudflarestorage.com")

    upload_started = threading.Event()
    release_upload = threading.Event()

    def _slow_upload(local_path, remote_key, content_type="application/octet-stream"):
        if "slow.pdf" in remote_key or upload_started.is_set() is False:
            upload_started.set()
            release_upload.wait(timeout=5.0)
        return True

    monkeypatch.setattr(sync_mod.storage_sync, "upload_file", _slow_upload)

    writer_errors = []
    writer_result = {}

    def _slow_writer():
        try:
            writer_result["rec"] = db.save_document(
                raw_text="Slow notice",
                filename="slow.pdf",
                content_bytes=b"%PDF-1.4 slow upload bytes",
                mime_type="application/pdf",
                owner_id="user-slow",
            )
        except Exception as exc:
            writer_errors.append(exc)

    t = threading.Thread(target=_slow_writer)
    t.start()
    assert upload_started.wait(timeout=2.0)

    # Unrelated SQLite write & read must finish immediately while R2 is still blocked
    fast_rec = db.save_document(
        raw_text="Fast unrelated notice",
        filename="fast.txt",
        content_bytes=None,
        owner_id="user-fast",
    )
    assert db.document_exists(fast_rec.id) is True

    release_upload.set()
    t.join(timeout=3.0)
    assert not writer_errors
    assert db.document_exists(writer_result["rec"].id) is True
    db.close()


def test_save_document_preserves_local_doc_and_logs_r2_failure(tmp_path, monkeypatch, caplog):
    """When R2 upload returns False, local file + DB record persist and a structured failure warning is logged."""
    import logging
    from notice2action.storage.db import DatabaseManager
    from notice2action.storage import storage_sync as sync_mod

    uploads_dir = tmp_path / "uploads"
    db = DatabaseManager(db_path=tmp_path / "fail_r2.db", uploads_dir=uploads_dir)
    monkeypatch.setattr(sync_mod.storage_sync, "bucket_name", "test-bucket")
    monkeypatch.setattr(sync_mod.storage_sync, "access_key_id", "ak")
    monkeypatch.setattr(sync_mod.storage_sync, "secret_access_key", "sk")
    monkeypatch.setattr(sync_mod.storage_sync, "endpoint_url", "https://acct.r2.cloudflarestorage.com")
    monkeypatch.setattr(sync_mod.storage_sync, "upload_file", lambda *args, **kwargs: False)

    payload = b"%PDF-1.4 keep local copy on false"
    with caplog.at_level(logging.WARNING, logger="notice2action.storage.db"):
        rec = db.save_document(
            raw_text="Resilient notice",
            filename="keep.pdf",
            content_bytes=payload,
            mime_type="application/pdf",
            owner_id="user-resilient",
        )

    assert db.document_exists(rec.id) is True
    local_file = Path(rec.file_path)
    assert local_file.is_file()
    assert local_file.read_bytes() == payload
    assert any(
        getattr(r, "r2_sync_status", None) == "failed" and "local copy preserved" in r.getMessage()
        for r in caplog.records
    )
    db.close()


def test_concurrent_document_uploads_preserve_file_integrity(tmp_path, monkeypatch):
    """Concurrent save_document() uploads must persist exact bytes/SHA-256 with no corrupt files or leftover .tmp."""
    import hashlib
    from concurrent.futures import ThreadPoolExecutor
    from notice2action.storage.db import DatabaseManager
    from notice2action.storage import storage_sync as sync_mod

    uploads_dir = tmp_path / "uploads"
    db = DatabaseManager(db_path=tmp_path / "concurrent.db", uploads_dir=uploads_dir)
    monkeypatch.setattr(sync_mod.storage_sync, "bucket_name", "test-bucket")
    monkeypatch.setattr(sync_mod.storage_sync, "access_key_id", "ak")
    monkeypatch.setattr(sync_mod.storage_sync, "secret_access_key", "sk")
    monkeypatch.setattr(sync_mod.storage_sync, "endpoint_url", "https://acct.r2.cloudflarestorage.com")
    monkeypatch.setattr(sync_mod.storage_sync, "upload_file", lambda *args, **kwargs: True)

    def _upload_one(idx: int):
        payload = f"%PDF-1.4 concurrent payload #{idx} ".encode("utf-8") * 64
        expected_sha = hashlib.sha256(payload).hexdigest()
        rec = db.save_document(
            raw_text=f"Concurrent notice {idx}",
            filename=f"doc_{idx}.pdf",
            content_bytes=payload,
            mime_type="application/pdf",
            owner_id=f"user-{idx}",
        )
        return rec, payload, expected_sha

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(_upload_one, range(6)))

    for rec, payload, expected_sha in results:
        assert db.document_exists(rec.id) is True
        assert rec.file_hash == expected_sha
        saved_file = Path(rec.file_path)
        assert saved_file.is_file()
        assert saved_file.read_bytes() == payload

    tmp_leftovers = list(uploads_dir.glob("*.tmp"))
    assert tmp_leftovers == []
    db.close()

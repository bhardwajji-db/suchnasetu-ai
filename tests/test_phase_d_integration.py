import io
import time
from PIL import Image, ImageDraw
from fastapi.testclient import TestClient


def test_async_ocr_job_persists_across_in_memory_cache_clear(tmp_path, monkeypatch):
    """Phase D1: /api/ocr/jobs writes to DurableOCRJobQueue and survives _OCR_JOBS cache clear."""
    from notice2action.api import server
    from notice2action.api.auth_routes import get_current_user_or_guest
    from notice2action.storage import db as db_mod

    test_db = db_mod.DatabaseManager(db_path=tmp_path / "ocr_jobs.db", uploads_dir=tmp_path / "uploads")
    monkeypatch.setattr(db_mod, "get_db", lambda: test_db)

    img = Image.new("RGB", (320, 80), color="white")
    draw = ImageDraw.Draw(img)
    draw.text((10, 20), "PHASE D DURABLE OCR", fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    img_bytes = buf.getvalue()

    user_a = {"id": "phase-d-user-a", "email": "da@example.com", "is_guest": False}
    user_b = {"id": "phase-d-user-b", "email": "db@example.com", "is_guest": False}
    idem_key = f"phase-d-idem-{time.time_ns()}"

    server.app.dependency_overrides[get_current_user_or_guest] = lambda: user_a
    try:
        client = TestClient(server.app)
        resp1 = client.post(
            "/api/ocr/jobs",
            files={"file": ("notice.png", img_bytes, "image/png")},
            data={"target_lang": "en"},
            headers={"Idempotency-Key": idem_key},
        )
        assert resp1.status_code == 202
        job_id = resp1.json()["job_id"]

        # Idempotent retry returns same job_id
        resp2 = client.post(
            "/api/ocr/jobs",
            files={"file": ("notice.png", img_bytes, "image/png")},
            data={"target_lang": "en"},
            headers={"Idempotency-Key": idem_key},
        )
        assert resp2.status_code == 202
        assert resp2.json()["job_id"] == job_id

        # Wait for job completion
        for _ in range(40):
            poll = client.get(f"/api/ocr/jobs/{job_id}")
            assert poll.status_code == 200
            if poll.json()["status"] in ("done", "failed"):
                break
            time.sleep(0.2)

        # Simulate process restart by clearing in-memory _OCR_JOBS
        with server._OCR_JOBS_LOCK:
            server._OCR_JOBS.pop(job_id, None)

        after_restart = client.get(f"/api/ocr/jobs/{job_id}")
        assert after_restart.status_code == 200
        payload = after_restart.json()
        assert payload["job_id"] == job_id
        assert payload["status"] in ("done", "failed")
        assert "owner_id" not in payload

        # Cross-user access still blocked (403)
        server.app.dependency_overrides[get_current_user_or_guest] = lambda: user_b
        forbidden = client.get(f"/api/ocr/jobs/{job_id}")
        assert forbidden.status_code == 403
    finally:
        server.app.dependency_overrides.pop(get_current_user_or_guest, None)
        test_db.close()


def test_session_store_database_backend_roundtrip(tmp_path, monkeypatch):
    """Phase D2: SessionStore delegates to DurableSessionStore when SESSION_BACKEND=database."""
    from notice2action.services.session_store import SessionStore
    from notice2action.storage import db as db_mod

    test_db = db_mod.DatabaseManager(db_path=tmp_path / "sess.db", uploads_dir=tmp_path / "uploads")
    monkeypatch.setattr(db_mod, "get_db", lambda: test_db)
    monkeypatch.setenv("SESSION_BACKEND", "database")

    try:
        store = SessionStore(storage_dir=tmp_path / "disk_sessions")
        created = store.create_session({"filename": "exam_notice.pdf", "metadata": {"owner_id": "u1"}})
        assert created.session_id
        assert not (tmp_path / "disk_sessions" / f"{created.session_id}.json").exists()

        fetched = store.get_session(created.session_id)
        assert fetched is not None
        assert fetched.filename == "exam_notice.pdf"

        updated = store.update_session(created.session_id, {"raw_notice_text": "Fee deadline May 10"})
        assert updated is not None
        assert updated.raw_notice_text == "Fee deadline May 10"

        assert store.delete_session(created.session_id) is True
        assert store.get_session(created.session_id) is None
    finally:
        test_db.close()


def test_db_store_file_records_r2_sync_record(tmp_path, monkeypatch):
    """Phase D2: DatabaseManager._sync_file_to_remote records durable r2_sync_records status."""
    from notice2action.storage.db import DatabaseManager
    from notice2action.storage import storage_sync as sync_mod

    db = DatabaseManager(db_path=tmp_path / "r2.db", uploads_dir=tmp_path / "uploads")
    monkeypatch.setattr(sync_mod.storage_sync, "bucket_name", "test-bucket")
    monkeypatch.setattr(sync_mod.storage_sync, "access_key_id", "ak")
    monkeypatch.setattr(sync_mod.storage_sync, "secret_access_key", "sk")
    monkeypatch.setattr(sync_mod.storage_sync, "endpoint_url", "https://acct.r2.cloudflarestorage.com")
    monkeypatch.setattr(sync_mod.storage_sync, "upload_file", lambda *a, **kw: True)

    try:
        target_path, _ = db.store_file(b"hello r2 reconciler", "circular.pdf")
        conn = db.get_connection()
        row = conn.execute(
            "SELECT status, attempts FROM r2_sync_records WHERE remote_key = ?",
            (f"uploads/{target_path.name}",),
        ).fetchone()
        assert row is not None
        assert row["status"] == "synced"
        assert int(row["attempts"]) == 1
    finally:
        db.close()


def test_config_get_cors_origins_strict_in_production(monkeypatch):
    """Phase D3: get_cors_origins enforces strict production origins when app_env=production."""
    from notice2action.config import AppConfig

    cfg = AppConfig()
    monkeypatch.setattr(cfg, "app_env", "production")
    monkeypatch.setattr(cfg, "cors_allowed_origins", ["https://app.suchnasetu.in", "*"])
    monkeypatch.setattr(cfg, "auth_public_app_url", "https://suchnasetu.in")

    origins = cfg.get_cors_origins()
    assert "https://app.suchnasetu.in" in origins
    assert "https://suchnasetu.in" in origins
    assert "*" not in origins
    assert all("localhost" not in o and "127.0.0.1" not in o for o in origins)


def test_dev_default_citizen_seed_requires_env_and_never_runs_in_production(tmp_path, monkeypatch):
    """Dev-seed hygiene: no hardcoded credential seeded when env unset or APP_ENV=production."""
    from notice2action.storage.db import DatabaseManager

    # 1. Unset DEV_DEFAULT_CITIZEN_PASSWORD -> no user seeded
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.delenv("DEV_DEFAULT_CITIZEN_PASSWORD", raising=False)
    db1 = DatabaseManager(db_path=tmp_path / "dev_unset.db", uploads_dir=tmp_path / "u1")
    try:
        cnt1 = db1.get_connection().execute("SELECT COUNT(*) FROM users").fetchone()[0]
        assert cnt1 == 0
    finally:
        db1.close()

    # 2. Set DEV_DEFAULT_CITIZEN_PASSWORD in development -> seeds configured dev citizen
    monkeypatch.setenv("DEV_DEFAULT_CITIZEN_EMAIL", "dev.test@local.invalid")
    monkeypatch.setenv("DEV_DEFAULT_CITIZEN_PASSWORD", "DevTestOnly!2026")
    db2 = DatabaseManager(db_path=tmp_path / "dev_set.db", uploads_dir=tmp_path / "u2")
    try:
        row = db2.get_connection().execute(
            "SELECT email, is_verified FROM users WHERE lower(email) = 'dev.test@local.invalid'"
        ).fetchone()
        assert row is not None
        assert bool(row["is_verified"]) is True
    finally:
        db2.close()

    # 3. APP_ENV=production -> never seeds even if DEV_DEFAULT_CITIZEN_PASSWORD is set
    monkeypatch.setenv("APP_ENV", "production")
    db3 = DatabaseManager(db_path=tmp_path / "prod_isolated.db", uploads_dir=tmp_path / "u3")
    try:
        cnt3 = db3.get_connection().execute("SELECT COUNT(*) FROM users").fetchone()[0]
        assert cnt3 == 0
    finally:
        db3.close()


def test_ocr_job_restart_recovery_never_marks_interrupted_job_completed(tmp_path):
    """SS-PROD-003: Interrupted running OCR jobs recover to retryable/failed on restart, never completed."""
    from notice2action.storage.db import DatabaseManager
    from notice2action.storage.durable_state import DurableOCRJobQueue

    db = DatabaseManager(db_path=tmp_path / "ocr_recover.db", uploads_dir=tmp_path / "uploads")
    try:
        q = DurableOCRJobQueue(db)
        job = q.enqueue("u-restart", "scan.png", max_attempts=3)
        claimed = q.claim_next_job("worker-old")
        assert claimed is not None and claimed.id == job.id and claimed.status == "running"

        stats = q.recover_abandoned_jobs(stale_after_seconds=0.0, now=time.time() + 10.0)
        assert stats["requeued"] == 1
        recovered = q.get_job_for_owner(job.id, "u-restart")
        assert recovered is not None
        assert recovered.status in ("retryable", "failed")
        assert recovered.status != "completed"
    finally:
        db.close()

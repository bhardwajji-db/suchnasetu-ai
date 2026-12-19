"""Comprehensive offline tests for Phase C production modules (C4, C5, C6, C7)."""

from __future__ import annotations

import hashlib
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import yaml

from notice2action.auth.production_config import (
    get_strict_production_cors_origins,
    redact_sensitive_context,
    validate_production_readiness_config,
)
from notice2action.llm.provider_guard import (
    assert_external_ai_consent,
    call_with_bounded_retry,
    check_provider_readiness,
)
from notice2action.storage.db import DatabaseManager
from notice2action.storage.durable_state import DurableOCRJobQueue, DurableSessionStore
from notice2action.storage.r2_reconciler import R2Reconciler


# ---------------------------------------------------------
# Task C4 — Durable OCR Jobs & DB-backed SessionStore
# ---------------------------------------------------------


def test_durable_ocr_job_lifecycle_idempotency_and_owner_isolation(tmp_path):
    db = DatabaseManager(db_path=tmp_path / "c4.db", uploads_dir=tmp_path / "uploads")
    queue = DurableOCRJobQueue(db, ttl_seconds=60)

    j1 = queue.enqueue("user-a", "notice.pdf", idempotency_key="idem-1", max_attempts=2)
    j1_dup = queue.enqueue("user-a", "notice.pdf", idempotency_key="idem-1", max_attempts=2)
    assert j1.id == j1_dup.id
    assert j1.status == "pending"

    with pytest.raises(PermissionError):
        queue.enqueue("user-b", "notice.pdf", idempotency_key="idem-1")

    with pytest.raises(PermissionError):
        queue.get_job_for_owner(j1.id, "user-b")

    claimed = queue.claim_next_job("worker-1")
    assert claimed is not None and claimed.id == j1.id and claimed.status == "running" and claimed.attempts == 1
    assert queue.claim_next_job("worker-2") is None

    # Transient failure -> retryable
    assert queue.fail_job(j1.id, "temp timeout", retryable=True) == "retryable"
    reclaimed = queue.claim_next_job("worker-2")
    assert reclaimed is not None and reclaimed.id == j1.id and reclaimed.attempts == 2

    # Complete & retrieve
    assert queue.complete_job(j1.id, {"extracted_text": "Verified text"}) is True
    done = queue.get_job_for_owner(j1.id, "user-a")
    assert done is not None and done.status == "completed" and done.result["extracted_text"] == "Verified text"

    # Expired cleanup
    assert queue.cleanup_expired_jobs(now=time.time() + 120) == 1
    assert queue.get_job_for_owner(j1.id, "user-a") is None
    db.close()


def test_durable_ocr_worker_crash_recovery_and_concurrent_claiming(tmp_path):
    db = DatabaseManager(db_path=tmp_path / "c4_recover.db", uploads_dir=tmp_path / "uploads")
    queue = DurableOCRJobQueue(db)

    j_recover = queue.enqueue("u1", "a.png", max_attempts=3)
    j_exhaust = queue.enqueue("u1", "b.png", max_attempts=1)
    j_extra = queue.enqueue("u1", "c.png", max_attempts=2)

    claimed_ids = set()
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda w: queue.claim_next_job(w), ["w1", "w2", "w3"]))
    for r in results:
        assert r is not None
        claimed_ids.add(r.id)
    assert claimed_ids == {j_recover.id, j_exhaust.id, j_extra.id}

    # Simulate stale worker crash
    stats = queue.recover_abandoned_jobs(stale_after_seconds=0.0, now=time.time() + 10)
    assert stats["requeued"] == 2
    assert stats["exhausted"] == 1
    assert queue.get_job_for_owner(j_exhaust.id, "u1").status == "failed"
    assert queue.get_job_for_owner(j_recover.id, "u1").status == "retryable"
    db.close()


def test_durable_session_store_persistence_isolation_and_expiry(tmp_path):
    db_path = tmp_path / "c4_sessions.db"
    db1 = DatabaseManager(db_path=db_path, uploads_dir=tmp_path / "uploads")
    s1 = DurableSessionStore(db1, ttl_seconds=60)
    created = s1.create_session({"owner_id": "owner-a", "raw_notice_text": "Private notice"})
    sid = created["session_id"]
    s1.update_session(sid, {"target_language": "hi"}, owner_id="owner-a")
    db1.close()

    # Simulate full process restart with new DatabaseManager + SessionStore
    db2 = DatabaseManager(db_path=db_path, uploads_dir=tmp_path / "uploads")
    s2 = DurableSessionStore(db2, ttl_seconds=60)
    restored = s2.get_session(sid, owner_id="owner-a")
    assert restored is not None and restored["target_language"] == "hi"
    with pytest.raises(PermissionError):
        s2.get_session(sid, owner_id="owner-b")
    assert s2.cleanup_expired_sessions(now=time.time() + 120) == 1
    assert s2.get_session(sid, owner_id="owner-a") is None
    db2.close()


# ---------------------------------------------------------
# Task C5 — R2 Retry & Reconciliation
# ---------------------------------------------------------


def test_r2_reconciler_retries_transient_failure_and_preserves_local(tmp_path):
    db = DatabaseManager(db_path=tmp_path / "c5.db", uploads_dir=tmp_path / "uploads")
    local_file = tmp_path / "uploads" / "notice.pdf"
    payload = b"%PDF-1.4 reliable upload test"
    local_file.write_bytes(payload)
    sha = hashlib.sha256(payload).hexdigest()

    attempts = {"n": 0}
    sleeps: list[float] = []

    class _FlakySync:
        def upload_file(self, path, remote_key, content_type="application/octet-stream"):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise ConnectionError("transient network blip")
            if attempts["n"] == 2:
                return False
            return True

    rec = R2Reconciler(db, _FlakySync(), default_max_attempts=3)
    res = rec.sync_file_with_retry(
        local_file,
        "uploads/notice.pdf",
        content_type="application/pdf",
        expected_sha256=sha,
        base_delay_s=0.01,
        sleep_fn=sleeps.append,
    )
    assert res["status"] == "synced"
    assert res["attempts"] == 3
    assert len(sleeps) == 2
    assert local_file.is_file() and local_file.read_bytes() == payload
    db.close()


def test_r2_reconciler_recovers_after_outage_and_checks_sha256(tmp_path):
    db = DatabaseManager(db_path=tmp_path / "c5_outage.db", uploads_dir=tmp_path / "uploads")
    local_file = tmp_path / "uploads" / "doc.png"
    local_file.write_bytes(b"PNGDATA")

    mode = {"up": False}

    class _ToggleSync:
        def upload_file(self, path, remote_key, content_type="application/octet-stream"):
            return mode["up"]

    rec = R2Reconciler(db, _ToggleSync(), default_max_attempts=2)
    # Tampered SHA-256 rejected without uploading
    bad = rec.sync_file_with_retry(local_file, "uploads/doc.png", expected_sha256="0" * 64)
    assert bad["status"] == "sha256_mismatch"

    # Outage records 'failed' and keeps local file
    failed = rec.sync_file_with_retry(local_file, "uploads/doc.png", base_delay_s=0.0, sleep_fn=lambda _: None)
    assert failed["status"] == "failed"
    assert local_file.is_file()

    # After outage recovers, reconcile_pending retries and succeeds
    mode["up"] = True
    stats = rec.reconcile_pending(now=time.time() + 60, sleep_fn=lambda _: None)
    assert stats["checked"] == 1 and stats["synced"] == 1
    db.close()


# ---------------------------------------------------------
# Task C6 — Production Email, CORS & Secret Redaction
# ---------------------------------------------------------


def test_production_config_validation_and_strict_cors():
    assert get_strict_production_cors_origins(
        ["http://localhost:5173", "https://app.suchnasetu.in"],
        public_app_url="https://app.suchnasetu.in",
        app_env="production",
    ) == ["https://app.suchnasetu.in"]

    bad = validate_production_readiness_config(
        {
            "APP_ENV": "production",
            "AUTH_SECRET_KEY": "short",
            "AUTH_COOKIE_SECURE": "false",
            "AUTH_PUBLIC_APP_URL": "http://localhost:5173",
            "CORS_ALLOWED_ORIGINS": "http://localhost:5173",
            "AUTH_EMAIL_BACKEND": "console",
        }
    )
    assert bad["ok"] is False
    assert len(bad["errors"]) >= 4

    good = validate_production_readiness_config(
        {
            "APP_ENV": "production",
            "AUTH_SECRET_KEY": "x" * 32,
            "AUTH_COOKIE_SECURE": "true",
            "AUTH_PUBLIC_APP_URL": "https://app.suchnasetu.in",
            "CORS_ALLOWED_ORIGINS": "https://app.suchnasetu.in",
            "AUTH_EMAIL_BACKEND": "smtp",
            "SMTP_HOST": "smtp.example.org",
            "SMTP_FROM_EMAIL": "noreply@suchnasetu.in",
            "TRUSTED_PROXIES": "10.0.0.0/8",
        }
    )
    assert good["ok"] is True
    assert good["errors"] == []

    cleaned = redact_sensitive_context({"email": "a@b.com", "smtp_password": "secret", "api_key": "sk-123"})
    assert cleaned["email"] == "a@b.com"
    assert cleaned["smtp_password"] == "[REDACTED]"
    assert cleaned["api_key"] == "[REDACTED]"


# ---------------------------------------------------------
# Task C7 — AI Provider Guard & Production Blueprint
# ---------------------------------------------------------


def test_provider_guard_consent_readiness_and_retry():
    with pytest.raises(PermissionError):
        assert_external_ai_consent("openrouter", external_ai_consent=False, consent_required=True)

    # Consent granted or local Ollama succeeds
    assert_external_ai_consent("openrouter", external_ai_consent=True, consent_required=True)
    assert_external_ai_consent("ollama", external_ai_consent=False, consent_required=True)

    r_missing = check_provider_readiness("openrouter", env={"LLM_PROVIDER": "openrouter"})
    assert r_missing.is_external is True and r_missing.configured is False
    r_present = check_provider_readiness("openrouter", env={"OPENROUTER_API_KEY": "dummy-val-not-exposed"})
    assert r_present.configured is True and "dummy-val" not in r_present.detail

    calls = {"n": 0}

    def _flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise TimeoutError("transient timeout")
        return "ok"

    assert call_with_bounded_retry(_flaky, max_attempts=2, sleep_fn=lambda _: None) == "ok"
    assert calls["n"] == 2

    # PermissionError is never retried
    perm_calls = {"n": 0}

    def _deny():
        perm_calls["n"] += 1
        raise PermissionError("consent denied")

    with pytest.raises(PermissionError):
        call_with_bounded_retry(_deny, max_attempts=3, sleep_fn=lambda _: None)
    assert perm_calls["n"] == 1


def test_render_production_yaml_contract():
    data = yaml.safe_load(Path("render.production.yaml").read_text(encoding="utf-8"))
    assert "databases" in data and data["databases"][0]["postgresMajorVersion"] == "16"
    services = {s["name"]: s for s in data["services"]}
    assert "suchnasetu-api-prod" in services
    assert "suchnasetu-ocr-worker-prod" not in services
    assert "suchnasetu-frontend-prod" in services
    req_txt = Path("requirements.txt").read_text(encoding="utf-8")
    assert "psycopg[binary]" in req_txt
    assert "psycopg_pool" in req_txt
    api_env = {e["key"]: e for e in services["suchnasetu-api-prod"]["envVars"]}
    assert api_env["SESSION_BACKEND"]["value"] == "database"
    assert api_env["AUTH_EMAIL_BACKEND"]["value"] == "smtp"
    assert api_env["ALLOW_EXTERNAL_AI_CONSENT_REQUIRED"]["value"] == "true"

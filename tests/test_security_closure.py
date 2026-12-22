"""
TDD Security Closure Tests:
1. Random HMAC-signed HttpOnly guest cookie & NAT workspace isolation.
2. Forged guest cookie rejection.
3. Cross-user & cross-guest IDOR prevention (checklist, review-items, evidence, session, test-archive).
4. Production AUTH_SECRET_KEY fail-closed, CORS strict allowlist, and provider/model operator auth.
"""

import pytest
from fastapi.testclient import TestClient


def test_two_guests_behind_same_ip_get_isolated_signed_cookies_and_workspaces():
    from notice2action.api.server import app

    client_a = TestClient(app)
    client_b = TestClient(app)

    r_a = client_a.post(
        "/api/workspace/notices",
        json={"text": "Guest A private notice 111", "title": "Guest A Notice"},
    )
    assert r_a.status_code == 200
    assert "suchnasetu_guest_id" in client_a.cookies

    r_b = client_b.post(
        "/api/workspace/notices",
        json={"text": "Guest B private notice 222", "title": "Guest B Notice"},
    )
    assert r_b.status_code == 200
    assert "suchnasetu_guest_id" in client_b.cookies
    assert client_a.cookies["suchnasetu_guest_id"] != client_b.cookies["suchnasetu_guest_id"]

    list_a = client_a.get("/api/workspace/notices").json()
    list_b = client_b.get("/api/workspace/notices").json()
    titles_a = [n["title"] for n in list_a]
    titles_b = [n["title"] for n in list_b]
    assert "Guest A Notice" in titles_a
    assert "Guest B Notice" not in titles_a
    assert "Guest B Notice" in titles_b
    assert "Guest A Notice" not in titles_b


def test_forged_guest_cookie_is_rejected_and_replaced():
    from notice2action.api.server import app

    client = TestClient(app)
    client.cookies.set("suchnasetu_guest_id", "forged_victim_id.deadbeef0000")
    res = client.get("/api/workspace/notices")
    assert res.status_code == 200
    # Must NOT accept the forged id; must issue a fresh valid signed cookie
    new_cookie = res.cookies.get("suchnasetu_guest_id")
    assert new_cookie is not None
    assert new_cookie != "forged_victim_id.deadbeef0000"


def test_cross_user_checklist_and_review_items_idor_blocked(tmp_path, monkeypatch):
    from notice2action.api.server import app
    from notice2action.api.auth_routes import get_current_user_or_guest
    from notice2action.storage.db import DatabaseManager

    test_db = DatabaseManager(tmp_path / "idor_test.db")
    monkeypatch.setattr("notice2action.api.server.get_db", lambda: test_db)

    user_a = {"id": "user-a", "email": "a@example.com", "is_guest": False}
    user_b = {"id": "user-b", "email": "b@example.com", "is_guest": False}

    doc = test_db.save_document(raw_text="User A secret notice", filename="a.txt", doc_id="doc-a-sec", owner_id="user-a")
    test_db.save_analysis(
        session_id="sess-a-sec",
        fingerprint="fp-a",
        structured_notice={},
        six_core_fields={},
        summary={},
        action_checklist={
            "items": [
                {"step_number": 1, "title": "Step 1", "action": "Pay fee", "deadline": "2026-12-31"}
            ]
        },
        document_id=doc.id,
    )
    chk_id = test_db.get_connection().execute(
        "SELECT id FROM checklist_items WHERE document_id = ? LIMIT 1", (doc.id,)
    ).fetchone()[0]
    test_db.save_human_review_items(
        document_id=doc.id,
        items=[{"page_number": 1, "item_index": 0, "original_text": "foo", "confidence": 0.4, "reason": "low_conf"}],
    )
    items = test_db.get_human_review_items(doc.id).get("items", [])
    rev_item_id = items[0]["id"]

    app.dependency_overrides[get_current_user_or_guest] = lambda: user_b
    try:
        client = TestClient(app)
        assert client.post(f"/api/checklist/{chk_id}/toggle", json={"completed": True}).status_code == 403
        assert client.get(f"/api/documents/{doc.id}/review-items").status_code == 403
        assert client.post(f"/api/documents/{doc.id}/review-items/{rev_item_id}", json={"status": "verified"}).status_code == 403
        assert client.post(f"/api/documents/{doc.id}/review-items/apply").status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user_or_guest, None)


def test_session_and_evidence_ownership_enforced(tmp_path, monkeypatch):
    from notice2action.api.server import app, session_store, evidence_service
    from notice2action.api.auth_routes import get_current_user_or_guest

    user_a = {"id": "user-a", "email": "a@example.com", "is_guest": False}
    user_b = {"id": "user-b", "email": "b@example.com", "is_guest": False}

    sess = session_store.create_session({"raw_notice_text": "Private A", "metadata": {"owner_id": user_a["id"]}})
    store = evidence_service.index_notice("Private evidence A unique 9912", owner_id=user_a["id"])

    app.dependency_overrides[get_current_user_or_guest] = lambda: user_b
    try:
        client = TestClient(app)
        assert client.get(f"/api/session/{sess.session_id}").status_code == 403
        assert client.get(f"/api/evidence/{store.fingerprint}").status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user_or_guest, None)


def test_test_archive_hides_private_uploads_from_guests(tmp_path, monkeypatch):
    from notice2action.api.server import app
    from notice2action.storage.db import DatabaseManager

    test_db = DatabaseManager(tmp_path / "archive_test.db")
    monkeypatch.setattr("notice2action.api.server.get_db", lambda: test_db)

    priv_file = tmp_path / "private_notice.txt"
    priv_file.write_text("Confidential citizen document", encoding="utf-8")

    doc_priv = test_db.save_document(raw_text="Private", filename="private_notice.txt", doc_id="doc-priv-1", owner_id="user-a")
    doc_pub = test_db.save_document(raw_text="Public", filename="public_demo.txt", doc_id="doc-pub-1")
    priv_id = test_db.upsert_ocr_test_record(
        document_id=doc_priv.id,
        original_filename="private_notice.txt",
        archive_path=str(priv_file),
        testing_batch="ui_manual",
        owner_id="user-a",
    )
    pub_id = test_db.upsert_ocr_test_record(
        document_id=doc_pub.id,
        original_filename="public_demo.txt",
        archive_path=str(priv_file),
        testing_batch="language_validation",
    )

    guest_client = TestClient(app)
    res_list = guest_client.get("/api/test-archive").json()
    ids = [r["id"] for r in res_list["records"]]
    assert pub_id in ids
    assert priv_id not in ids
    assert guest_client.get(f"/api/test-archive/{priv_id}").status_code in (401, 403)
    assert guest_client.get(f"/api/test-archive/{priv_id}/file").status_code in (401, 403)


def test_production_security_hardening(monkeypatch):
    from notice2action.config import AppConfig, config
    from notice2action.api.server import app

    # 1. Production secret fail-closed
    bad_cfg = AppConfig(app_env="production", auth_secret_key="suchnasetu-dev-insecure-secret-key-change-in-production")
    with pytest.raises(RuntimeError):
        bad_cfg.validate_production_security()

    # 2. Production provider/model endpoints require auth + admin when configured
    monkeypatch.setattr(config, "app_env", "production")
    monkeypatch.setattr(config, "cors_allow_pages_dev", False)
    client = TestClient(app)
    assert client.post("/api/providers/select", json={"provider": "ollama"}).status_code == 401
    assert client.post("/api/models/warmup").status_code == 401
    assert client.post("/api/models/unload").status_code == 401
    assert client.post("/api/ollama/unload").status_code == 401

    # 3. Untrusted wildcard origin rejected in production
    res_opt = client.options(
        "/api/health",
        headers={"Origin": "https://evil.pages.dev", "Access-Control-Request-Method": "GET"},
    )
    assert res_opt.headers.get("access-control-allow-origin") != "https://evil.pages.dev"
    res_post = client.post("/api/ingest/text", json={"text": "hello"}, headers={"Origin": "https://evil.pages.dev"})
    assert res_post.status_code == 403


def test_session_idor_across_secondary_endpoints_and_user_checklist_blocked(tmp_path, monkeypatch):
    from notice2action.api.server import app, session_store
    from notice2action.api.auth_routes import get_current_user, get_current_user_or_guest
    from notice2action.storage.db import DatabaseManager

    test_db = DatabaseManager(tmp_path / "sec_review_idor.db")
    monkeypatch.setattr("notice2action.api.server.get_db", lambda: test_db)

    user_a = {"id": "user-a", "email": "a@example.com", "is_guest": False}
    user_b = {"id": "user-b", "email": "b@example.com", "is_guest": False}

    # Victim A owns a session and a checklist item
    sess_id = "sess-review-a"
    session_store.update_session(
        sess_id,
        {
            "raw_notice_text": "Confidential notice for User A: Income limit Rs. 50000.",
            "structured_notice": {
                "issuing_authority": {"value": "Dept A", "confidence": 0.9},
                "main_subject": {"value": "Confidential", "confidence": 0.9},
            },
            "metadata": {"owner_id": "user-a"},
        },
    )
    doc = test_db.save_document(raw_text="Secret A", filename="a.txt", doc_id="doc-rev-a", owner_id="user-a")
    test_db.save_analysis(
        session_id=sess_id,
        fingerprint="fp-rev-a",
        structured_notice={},
        six_core_fields={},
        summary={},
        action_checklist={"items": [{"step_number": 1, "title": "Step 1", "action": "Pay", "deadline": "2026-12-31"}]},
        document_id=doc.id,
    )
    chk_id = test_db.get_connection().execute(
        "SELECT id FROM checklist_items WHERE document_id = ? LIMIT 1", (doc.id,)
    ).fetchone()[0]

    app.dependency_overrides[get_current_user_or_guest] = lambda: user_b
    app.dependency_overrides[get_current_user] = lambda: user_b
    try:
        client = TestClient(app)
        assert client.post("/api/relationships/detect", json={"source_session_id": sess_id, "target_text": "other"}).status_code == 403
        assert client.post("/api/revision-ledger/compare", json={"source_session_id": sess_id, "target_text": "other"}).status_code == 403
        assert client.post("/api/eligibility/extract-criteria", json={"session_id": sess_id}).status_code == 403
        assert client.post("/api/eligibility/evaluate", json={"session_id": sess_id, "applicant_profile": {}}).status_code == 403
        assert client.post("/api/actions/generate", json={"session_id": sess_id}).status_code == 403
        assert client.post(f"/api/user/checklist/{chk_id}/toggle", json={"completed": True}).status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user_or_guest, None)
        app.dependency_overrides.pop(get_current_user, None)
        session_store.delete_session(sess_id)


def test_legacy_null_owner_records_denied_by_default_and_ambiguous_never_assigned(tmp_path, monkeypatch):
    from notice2action.api.server import app, session_store, evidence_service
    from notice2action.api.auth_routes import get_current_user_or_guest
    from notice2action.storage.db import DatabaseManager

    test_db = DatabaseManager(tmp_path / "legacy_owner.db")
    monkeypatch.setattr("notice2action.api.server.get_db", lambda: test_db)

    # 1. Ambiguous legacy document (linked to both user-a and user-b) -> MUST remain owner_id=NULL
    ambig_doc = test_db.save_document(raw_text="Ambiguous legacy notice", filename="ambig.txt", doc_id="doc-ambig-1", owner_id=None)
    test_db.record_activity(user_id="user-a", activity_type="viewed", title="A", description="d", document_id=ambig_doc.id)
    test_db.record_activity(user_id="user-b", activity_type="viewed", title="B", description="d", document_id=ambig_doc.id)

    # 2. Unambiguous legacy document (linked only to user-a) -> safely backfilled to user-a
    unambig_doc = test_db.save_document(raw_text="Unambiguous legacy notice", filename="unambig.txt", doc_id="doc-unambig-1", owner_id=None)
    test_db.record_activity(user_id="user-a", activity_type="notice_analyzed", title="A", description="d", document_id=unambig_doc.id)

    stats = test_db.backfill_unambiguous_document_owners()
    assert stats["backfilled"] >= 1
    assert test_db.get_document_owner(ambig_doc.id) is None
    assert test_db.get_document_owner(unambig_doc.id) == "user-a"

    # 3. Unowned legacy SessionState and EvidenceStore -> MUST be denied by default for guests & non-admin users
    legacy_sess_id = "sess-legacy-null"
    session_store.update_session(legacy_sess_id, {"raw_notice_text": "Legacy secret session", "metadata": {}})
    legacy_store = evidence_service.index_notice("Legacy secret evidence text", owner_id=None)

    user_b = {"id": "user-b", "email": "b@example.com", "is_guest": False}
    admin_user = {"id": "admin-1", "email": "admin@example.com", "is_guest": False, "is_admin": True}

    try:
        # Guest denied by default
        guest_client = TestClient(app)
        assert guest_client.get(f"/api/documents/{ambig_doc.id}/review-items").status_code == 403
        assert guest_client.get(f"/api/session/{legacy_sess_id}").status_code == 403
        assert guest_client.get(f"/api/evidence/{legacy_store.fingerprint}").status_code == 403

        # Unrelated authenticated user denied by default
        app.dependency_overrides[get_current_user_or_guest] = lambda: user_b
        user_client = TestClient(app)
        assert user_client.get(f"/api/documents/{ambig_doc.id}/review-items").status_code == 403
        assert user_client.get(f"/api/session/{legacy_sess_id}").status_code == 403
        assert user_client.get(f"/api/evidence/{legacy_store.fingerprint}").status_code == 403

        # Admin allowed for recovery/audit
        app.dependency_overrides[get_current_user_or_guest] = lambda: admin_user
        admin_client = TestClient(app)
        assert admin_client.get(f"/api/documents/{ambig_doc.id}/review-items").status_code == 200
        assert admin_client.get(f"/api/session/{legacy_sess_id}").status_code == 200
        assert admin_client.get(f"/api/evidence/{legacy_store.fingerprint}").status_code == 200
    finally:
        app.dependency_overrides.pop(get_current_user_or_guest, None)
        session_store.delete_session(legacy_sess_id)


def test_demo_library_load_sets_caller_owner_and_isolates_others(tmp_path, monkeypatch):
    from notice2action.api.server import app
    from notice2action.api.auth_routes import get_current_user_or_guest
    from notice2action.storage.db import DatabaseManager

    test_db = DatabaseManager(tmp_path / "demo_owner.db")
    monkeypatch.setattr("notice2action.api.server.get_db", lambda: test_db)
    demo_dir = tmp_path / "demo_lib"
    demo_dir.mkdir(exist_ok=True)
    # Seed a demo entry pointing to an existing fixture in demo_library
    demos = test_db.list_demos()
    if not demos:
        pytest.skip("No demo registry fixtures available")
    demo_id = demos[0]["id"]

    user_a = {"id": "demo-user-a", "email": "da@example.com", "is_guest": False}
    user_b = {"id": "demo-user-b", "email": "db@example.com", "is_guest": False}

    app.dependency_overrides[get_current_user_or_guest] = lambda: user_a
    try:
        res = TestClient(app).post(f"/api/demo-library/{demo_id}/load")
        assert res.status_code == 200
        doc_id = res.json()["document_id"]
        assert test_db.get_document_owner(doc_id) == "demo-user-a"
        assert TestClient(app).get(f"/api/documents/{doc_id}/review-items").status_code == 200

        app.dependency_overrides[get_current_user_or_guest] = lambda: user_b
        assert TestClient(app).get(f"/api/documents/{doc_id}/review-items").status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user_or_guest, None)


def test_session_ttl_cleanup_and_per_guest_nat_rate_limiting(tmp_path, monkeypatch):
    import time
    from notice2action.services.session_store import SessionStore
    from notice2action.auth.auth_service import auth_service
    from notice2action.config import config

    # 1. SessionStore TTL cleanup prunes expired unowned sessions, preserves active/owned
    store = SessionStore(storage_dir=tmp_path / "sess_ttl")
    old_unowned = store.update_session("old-unowned", {"raw_notice_text": "stale", "metadata": {}})
    old_unowned.updated_at = time.time() - (10 * 24 * 3600)
    store._persist_to_disk(old_unowned)

    active_owned = store.update_session("active-owned", {"raw_notice_text": "fresh", "metadata": {"owner_id": "u1"}})
    pruned = store.cleanup_expired_sessions(unowned_max_age_seconds=7 * 24 * 3600)
    assert pruned == 1
    assert store.get_session("old-unowned") is None
    assert store.get_session("active-owned") is not None

    # 2. Two guests behind same NAT IP get independent quotas
    import uuid
    monkeypatch.setattr(config, "app_env", "production")
    monkeypatch.setattr(config, "guest_rate_limit_per_window", 2)
    shared_ip = "203.0.113.77"
    g1 = f"guest_nat_{uuid.uuid4().hex[:8]}"
    g2 = f"guest_nat_{uuid.uuid4().hex[:8]}"
    ok1, rem1 = auth_service.consume_guest_quota(shared_ip, guest_id=g1)
    ok2, rem2 = auth_service.consume_guest_quota(shared_ip, guest_id=g1)
    ok3, _ = auth_service.consume_guest_quota(shared_ip, guest_id=g1)
    assert ok1 and ok2 and not ok3
    assert rem1 == 1 and rem2 == 0

    # Second guest behind the same IP still has full quota
    ok_b, rem_b = auth_service.consume_guest_quota(shared_ip, guest_id=g2)
    assert ok_b is True and rem_b == 1


def test_production_db_does_not_seed_default_hardcoded_user(tmp_path, monkeypatch):
    from notice2action.storage.db import DatabaseManager

    monkeypatch.setenv("APP_ENV", "production")
    prod_db = DatabaseManager(tmp_path / "fresh_prod.db")
    count = prod_db.get_connection().execute("SELECT count(*) FROM users").fetchone()[0]
    assert count == 0

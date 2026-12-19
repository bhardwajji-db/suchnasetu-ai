"""
TDD Regression Tests for Confirmed Defects (AUD-P0-001, AUD-P2-001, AUD-P2-002, AUD-P2-007, AUD-P2-009, IngestTextRequest).
"""

import os
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from notice2action.grounding import verify_fact_grounding, verify_structured_notice
from notice2action.schemas import CertaintyStatus, ExtractedFact, StructuredNotice


def test_grounding_rejects_date_present_in_unrelated_notice_paragraph():
    raw = (
        "Notice Date: 01-10-2026.\n"
        "Scholarship submission deadline is 15-11-2026.\n"
        "Archive retention date: 20-12-2026."
    )
    fact = ExtractedFact(
        field_name="Deadline",
        value="20-12-2026",
        status=CertaintyStatus.STATED,
        evidence_quote="Scholarship submission deadline is 15-11-2026.",
    )
    res = verify_fact_grounding(fact, raw)
    assert res.status == CertaintyStatus.CONFLICTING
    assert res.requires_confirmation is True


def test_grounding_rejects_percentage_and_iso_date_mismatch():
    raw = (
        "Eligibility: At least 80% marks required.\n"
        "Apply before 2026-11-15.\n"
        "Other reference: 90% and 2026-10-30."
    )
    pct_fact = ExtractedFact(
        field_name="Eligibility",
        value="At least 90% marks",
        status=CertaintyStatus.STATED,
        evidence_quote="Eligibility: At least 80% marks required.",
    )
    iso_fact = ExtractedFact(
        field_name="Deadline",
        value="2026-10-30",
        status=CertaintyStatus.STATED,
        evidence_quote="Apply before 2026-11-15.",
    )
    assert verify_fact_grounding(pct_fact, raw).status == CertaintyStatus.CONFLICTING
    assert verify_fact_grounding(iso_fact, raw).status == CertaintyStatus.CONFLICTING


def test_grounding_rejects_small_number_mismatch():
    raw = "Report to Room 204 for verification. Helpline ext 999."
    fact = ExtractedFact(
        field_name="Contact Details",
        value="Room 999",
        status=CertaintyStatus.STATED,
        evidence_quote="Report to Room 204 for verification.",
    )
    res = verify_fact_grounding(fact, raw)
    assert res.status == CertaintyStatus.CONFLICTING


def test_grounding_does_not_false_reject_not_mentioned_phrase():
    raw = "Candidates must submit offline form if not mentioned on the portal."
    fact = ExtractedFact(
        field_name="Required Actions",
        value="Submit offline form if not mentioned on the portal",
        status=CertaintyStatus.STATED,
        evidence_quote="Candidates must submit offline form if not mentioned on the portal.",
    )
    res = verify_fact_grounding(fact, raw)
    assert res.status == CertaintyStatus.STATED


def test_verify_structured_notice_no_duplicate_uncertain_items():
    raw = "Application deadline is 15-11-2026 (tentative)."
    dl = ExtractedFact(
        field_name="Deadline",
        value="15-11-2026 (tentative)",
        status=CertaintyStatus.UNCERTAIN,
        evidence_quote="Application deadline is 15-11-2026 (tentative).",
        requires_confirmation=True,
        explanation="Tentative date",
    )
    ns = lambda name: ExtractedFact(field_name=name, value="Not stated", status=CertaintyStatus.NOT_STATED)
    notice = StructuredNotice(
        purpose=ns("Purpose"),
        eligibility=ns("Eligibility"),
        deadline=dl,
        fee_or_cost=ns("Application Fee"),
        required_documents=ns("Required Documents"),
        contact_details=ns("Official Contact"),
        required_actions=ns("Required Actions"),
        important_conditions=ns("Important Conditions"),
        uncertain_or_conflicting_details=["Deadline: Tentative date"],
        raw_notice_text=raw,
    )
    verified = verify_structured_notice(notice, raw)
    deadline_entries = [x for x in verified.uncertain_or_conflicting_details if x.startswith("Deadline:")]
    assert len(deadline_entries) == 1


def test_review_items_apply_route_not_shadowed_by_item_id():
    from notice2action.api.server import app

    client = TestClient(app)
    resp = client.post("/api/documents/nonexistent-doc-123/review-items/apply")
    # Should reach apply handler (404 document not found), NOT 422 from /{item_id} expecting a body
    assert resp.status_code == 404


def test_guest_id_is_deterministic_across_processes():
    project_root = Path(__file__).resolve().parent.parent
    from notice2action.auth.security import create_signed_guest_id

    guest_id, signed_cookie = create_signed_guest_id()
    code = (
        "import asyncio, sys; "
        f"sys.path.insert(0, {str(project_root / 'src')!r}); "
        "from starlette.requests import Request; "
        "from notice2action.api.auth_routes import get_current_user_or_guest; "
        f"cookie_hdr = b'suchnasetu_guest_id={signed_cookie}'; "
        "req = Request({'type': 'http', 'headers': [(b'cookie', cookie_hdr)], 'client': ('127.0.0.1', 12345)}); "
        "u = asyncio.run(get_current_user_or_guest(req)); "
        "print(u['id'])"
    )
    ids = []
    for seed in ("101", "202"):
        env = dict(os.environ, PYTHONHASHSEED=seed)
        out = subprocess.check_output([sys.executable, "-c", code], env=env, text=True).strip()
        ids.append(out.splitlines()[-1])
    assert ids[0] == f"guest_{guest_id}"
    assert ids[1] == f"guest_{guest_id}"


def test_ingest_text_rejects_oversized_payload_above_100k():
    from notice2action.api.server import app

    client = TestClient(app)
    resp = client.post("/api/ingest/text", json={"text": "A" * 150_000})
    assert resp.status_code == 422


def test_documents_pagination_returns_user_docs_past_global_offset(tmp_path, monkeypatch):
    from notice2action.api.server import app
    from notice2action.api.auth_routes import get_current_user
    from notice2action.storage.db import DatabaseManager, DocumentRecord

    test_db = DatabaseManager(tmp_path / "test_pag.db")
    monkeypatch.setattr("notice2action.api.server.get_db", lambda: test_db)

    user_a = {"id": "user-a", "email": "a@example.com", "name": "A", "is_verified": True}
    user_b = {"id": "user-b", "email": "b@example.com", "name": "B", "is_verified": True}

    # 1 older doc for User B, 5 newer docs for User A
    test_db.save_document(raw_text="User B Notice Text", filename="b1.txt", doc_id="doc-b-1")
    test_db.save_notice_for_user(user_id="user-b", document_id="doc-b-1", title="User B Notice")
    for i in range(5):
        did = f"doc-a-{i}"
        test_db.save_document(raw_text=f"User A Notice Text {i}", filename=f"a{i}.txt", doc_id=did)
        test_db.save_notice_for_user(user_id="user-a", document_id=did, title=f"User A {i}")

    app.dependency_overrides[get_current_user] = lambda: user_b
    try:
        client = TestClient(app)
        resp = client.get("/api/documents?limit=5&offset=0")
        assert resp.status_code == 200
        ids = [d["id"] for d in resp.json()]
        assert ids == ["doc-b-1"]
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_multipage_page_provenance_and_uncertain_ocr_page_number():
    from notice2action.services.trust_engine import TrustEngine
    from notice2action.schemas import EvidenceVerificationStatus

    notice = (
        "--- Page 1 ---\n"
        "Department of Higher Education\n"
        "Scholarship Portal opens on October 1, 2026.\n\n"
        "--- Page 2 ---\n"
        "Submit income certificate before November 15, 2026.\n"
        "Application fee is INR 500 for general category applicants."
    )
    res_exact = TrustEngine.verify_excerpt(
        source_text=notice,
        excerpt="Submit income certificate before November 15, 2026.",
    )
    assert res_exact.is_valid is True
    assert res_exact.evidence.verification_status == EvidenceVerificationStatus.VERIFIED_IN_SOURCE
    assert res_exact.evidence.page_number == 2

    res_fuzzy = TrustEngine.verify_excerpt(
        source_text=notice,
        excerpt="Applicaton fee is INR 500 for general catgory applicants.",
    )
    assert res_fuzzy.is_valid is True
    assert res_fuzzy.evidence.verification_status == EvidenceVerificationStatus.UNCERTAIN_OCR
    assert res_fuzzy.evidence.page_number == 2


def test_rapidocr_restores_merged_latin_word_boundaries():
    from PIL import Image, ImageDraw, ImageFont
    from notice2action.ocr import extract_text_from_image

    img = Image.new("RGB", (900, 140), "white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 24)
    except Exception:
        font = ImageFont.load_default()
    draw.text((20, 20), "Application Fee: Rs. 500", fill="black", font=font)
    draw.text((20, 70), "Last Date: 15 November 2026", fill="black", font=font)

    res = extract_text_from_image(img, target_lang="en", engine_name="rapidocr")
    assert "Application Fee: Rs. 500" in res.extracted_text
    assert "Last Date: 15 November 2026" in res.extracted_text

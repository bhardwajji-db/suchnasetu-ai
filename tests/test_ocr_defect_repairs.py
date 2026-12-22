import io
from pathlib import Path
from fastapi.testclient import TestClient
from PIL import Image

from notice2action.api.server import app
from notice2action import ingestion


def test_ingest_uploaded_file_forwards_target_lang_to_pdf_ocr(monkeypatch):
    captured = {}

    def fake_extract_pdf(file_bytes: bytes, target_lang: str = "auto"):
        captured["target_lang"] = target_lang
        return "Sample extracted Hindi PDF text for test.", True, "Scanned PDF extracted via OCR (1 page scan(s))."

    monkeypatch.setattr(ingestion, "extract_text_from_pdf", fake_extract_pdf)
    monkeypatch.setattr(ingestion, "validate_uploaded_file", lambda name, b: (name, "pdf"))
    res = ingestion.ingest_uploaded_file("sample_hi.pdf", b"%PDF-1.4\n", target_lang="hi")
    assert res.error is None
    assert captured["target_lang"] == "hi"
    assert "Sample extracted Hindi PDF text" in (res.raw_text or "")


def test_extract_text_from_pdf_prefers_rendered_bitmap_before_embedded_images(monkeypatch):
    order = []

    class DummyPage:
        images = [type("Img", (), {"data": b"unused"})()]

        def extract_text(self):
            return ""

    class DummyReader:
        pages = [DummyPage()]

    import pypdf
    monkeypatch.setattr(pypdf, "PdfReader", lambda _bio: DummyReader())

    def fake_render(_bytes, page_num, dpi=300):
        order.append("render")
        return Image.new("RGB", (100, 100), color=(255, 255, 255))

    monkeypatch.setattr(ingestion, "_render_pdf_page_to_image", fake_render)

    class DummyOCR:
        extracted_text = "Rendered page OCR text"
        uncertain_spans = []

    monkeypatch.setattr("notice2action.ocr.extract_text_from_image", lambda *a, **kw: DummyOCR())
    text, is_scanned, _ = ingestion.extract_text_from_pdf(b"%PDF-1.4", target_lang="hi")
    assert order == ["render"]
    assert is_scanned is True
    assert text == "Rendered page OCR text"


def test_demo_library_image_and_hindi_pdf_ocr_extract_actual_text():
    client = TestClient(app)
    headers = {"Origin": "http://127.0.0.1:5173"}

    # 1. Image demo (Hindi PNG: DEMO-06)
    r6 = client.post("/api/demo-library/DEMO-06/load", headers=headers)
    assert r6.status_code == 200, r6.text
    d6 = r6.json()
    assert d6["char_count"] > 100
    assert any("\u0900" <= ch <= "\u097F" for ch in d6["raw_text"]), f"Expected Devanagari text in DEMO-06: {d6['raw_text'][:200]}"

    # 2. Image demo (English TIF: DEMO-31)
    r31 = client.post("/api/demo-library/DEMO-31/load", headers=headers)
    assert r31.status_code == 200, r31.text
    d31 = r31.json()
    assert d31["char_count"] > 200
    assert "MUNICIPAL CORPORATION OF GREATER MUMBAI" in d31["raw_text"].upper()

    # 3. Scanned Hindi PDF demo (DEMO-05)
    r5 = client.post("/api/demo-library/DEMO-05/load", headers=headers)
    assert r5.status_code == 200, r5.text
    d5 = r5.json()
    assert d5["char_count"] > 100
    assert any("\u0900" <= ch <= "\u097F" for ch in d5["raw_text"]), f"Expected Devanagari text in DEMO-05: {d5['raw_text'][:200]}"

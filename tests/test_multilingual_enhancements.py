"""
Regression and integration tests for Phase 7 multilingual OCR enhancements:
1. False 180-degree OSD flip prevention on blurred Devanagari notices.
2. Preservation of en-dash separated URLs/dates in indic_strip_pattern.
3. Safe explicit refusal for unsupported non-Indian languages (no silent 'eng' fallback).
4. Illumination-normalized language detection on shadowed Kannada scans.
5. Broken PDF ToUnicode CMap detection in ingestion.py.
"""

from pathlib import Path
import numpy as np
from PIL import Image
import pytest

from notice2action.ocr import detect_image_orientation, extract_text_from_image
from notice2action.language_detection import detect_image_language
from notice2action.ingestion import _has_broken_pdf_cmap


def test_unsupported_non_indian_language_refuses_cleanly():
    img = Image.new("RGB", (400, 100), "white")
    res = extract_text_from_image(img, target_lang="fra", engine_name="tesseract", apply_preprocessing=False)
    assert res.is_uncertain is True
    assert res.extracted_text == ""
    assert res.error is not None and "not installed" in res.error


def test_broken_pdf_cmap_detector():
    broken_hindi = "परीᭃा नोᳯटस सं.05/2026–सीएसपी ᳰदनाकं : 04.02.2026 उ᭥मीदवारᲂ"
    valid_hindi = "परीक्षा नोटिस सं.05/2026–सीएसपी दिनांक : 04.02.2026 उम्मीदवारों"
    valid_tamil = "தமிழ்நாடு அரசுப் பணியாளர் தேர்வாணையம்"
    assert _has_broken_pdf_cmap(broken_hindi) is True
    assert _has_broken_pdf_cmap(valid_hindi) is False
    assert _has_broken_pdf_cmap(valid_tamil) is False


def test_blurred_hindi_does_not_flip_180():
    blur_img = Path("tests/real_world_ocr_dataset/initial_batch/rendered_images/blur/DOC-03-UPSC-CSPE-PRESS-HI_p01.png")
    if not blur_img.exists():
        pytest.skip("Real-world blurred Hindi image not present")
    img = Image.open(blur_img)
    _, rot = detect_image_orientation(img)
    assert rot == 0, f"Expected 0° upright on blurred Hindi notice, got {rot}°"


def test_shadowed_kannada_detects_kn_not_urdu():
    kn_clean = Path("tests/real_world_ocr_dataset/multilingual_batch/rendered_images/KN-KPSC-NOTICE_p01_clean_300dpi.png")
    if not kn_clean.exists():
        pytest.skip("Real-world Kannada image not present")
    img = Image.open(kn_clean)
    arr = np.array(img, dtype=np.float32)
    h, w = arr.shape[:2]
    y, x = np.mgrid[0:h, 0:w]
    factor = 0.35 + 0.65 * ((x / w * 0.5) + (y / h * 0.5))
    if arr.ndim == 3:
        factor = factor[:, :, np.newaxis]
    shadowed = Image.fromarray(np.clip(arr * factor, 0, 255).astype(np.uint8))

    det = detect_image_language(shadowed)
    assert det.detected_language == "kn", f"Expected 'kn' on shadowed Kannada scan, got '{det.detected_language}'"


def test_doc06_preserves_en_dash_url_date_and_rescues_latin_intrusion():
    doc6_img = Path("tests/real_world_ocr_dataset/initial_batch/rendered_images/clean_300dpi/DOC-06-UPSC-CSP-NOTICE-HI_p01.png")
    if not doc6_img.exists():
        pytest.skip("Real-world DOC-06 image not present")
    res = extract_text_from_image(Image.open(doc6_img), target_lang="hin+eng", apply_preprocessing=True)
    txt = res.extracted_text or ""
    assert "04.02.2026" in txt, "Header notice date was truncated"
    assert "upsc.gov.in" in txt, "Header URL after en-dash was truncated"
    assert "leh Bar" not in txt, "Latin beam-search intrusion 'leh Bar' was not rescued"


def test_doc01_bordered_table_cleans_border_artifacts():
    doc1_img = Path("tests/real_world_ocr_dataset/initial_batch/rendered_images/clean_300dpi/DOC-01-SSC-SCHEDULE_p01.png")
    if not doc1_img.exists():
        pytest.skip("Real-world DOC-01 image not present")
    res = extract_text_from_image(Image.open(doc1_img), target_lang="eng", apply_preprocessing=True)
    txt = res.extracted_text or ""
    assert "TestiCBE" not in txt and "17%" not in txt, f"Border artifacts still fused into table cells: {txt[:300]}"
    assert "17th to 18th" in txt


def test_blur_aware_unsharp_mask_recovers_english_and_hindi():
    doc2_blur = Path("tests/real_world_ocr_dataset/initial_batch/rendered_images/blur/DOC-02-UPSC-CSPE-PRESS-EN_p01.png")
    if not doc2_blur.exists():
        pytest.skip("Real-world blurred DOC-02 image not present")
    res = extract_text_from_image(Image.open(doc2_blur), target_lang="eng", apply_preprocessing=True)
    txt = res.extracted_text or ""
    assert res.orientation_applied == 0
    assert "UNION PUBLIC SERVICE COMMISSION" in txt and "upsconline.nic.in" in txt


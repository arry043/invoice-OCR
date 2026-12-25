"""Cross-module integration tests: OCR -> extraction -> normalization -> validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from invoice_ocr.discovery import discover_images
from invoice_ocr.extraction import extract_fields
from invoice_ocr.imaging import load_image
from invoice_ocr.models import (
    DateOrderPolicy,
    ImageInput,
    OCRAttempt,
    OCRConfig,
    OCROutcome,
    ReviewReasonCode,
    ValidationStatus,
)
from invoice_ocr.normalization import normalize_extracted_fields
from invoice_ocr.ocr import TesseractOCREngine
from invoice_ocr.validation import validate_invoice


class _CannedOCREngine:
    def __init__(self, texts: dict[str, str]) -> None:
        self._texts = texts

    def recognize(self, image: ImageInput, config: OCRConfig) -> OCRAttempt:
        return OCRAttempt(
            attempt_no=1,
            outcome=OCROutcome.SUCCESS,
            raw_text=self._texts[image.source_filename],
            engine="fake-ocr",
            config=config,
        )


def test_fake_ocr_to_validation_four_fixture_scenarios() -> None:
    canned_texts = {
        "invoice-101.png": (
            "SYNTHETIC TEST INVOICE\n"
            "Invoice: TNM-101\n"
            "Vendor: Acme Office Supplies\n"
            "Date: 2026-10-01\n"
            "Currency: INR\n"
            "Subtotal: 1200.50\n"
            "Tax: 216.09\n"
            "Total: 1416.59\n"
        ),
        "invoice-101-copy.png": (
            "SYNTHETIC TEST INVOICE\n"
            "Invoice: TNM-101\n"
            "Vendor: ACME OFFICE SUPPLIES\n"
            "Date: 01/10/2026\n"
            "Currency: INR\n"
            "Subtotal: 1,200.50\n"
            "Tax: 216.09\n"
            "Total: 1,416.59\n"
        ),
        "invoice-102.png": (
            "SYNTHETIC TEST INVOICE\n"
            "Invoice: TNM-102\n"
            "Vendor: Beta Print Studio\n"
            "Date: 2026-10-02\n"
            "Currency: INR\n"
            "Subtotal: 1500.00\n"
            "Tax: 270.00\n"
            "Total: 1770.00\n"
        ),
        "invoice-103-review.png": (
            "SYNTHETIC TEST INVOICE\n"
            "Invoice: TNM-103\n"
            "Vendor: Gamma Paper Co\n"
            "Date: [not supplied]\n"
            "Currency: INR\n"
            "Subtotal: 1000.00\n"
            "Tax: 180.00\n"
            "Total: 11?0.00\n"
        ),
    }

    engine = _CannedOCREngine(canned_texts)
    cfg = OCRConfig()
    results = {}
    for name in sorted(canned_texts):
        img = ImageInput(
            source_path=Path(name),
            source_filename=name,
            sha256=f"sha-{name}",
            width=100,
            height=100,
            image_format="PNG",
            data=b"png",
        )
        attempt = engine.recognize(img, cfg)
        assert attempt.raw_text is not None
        extracted = extract_fields(attempt.raw_text)
        normalized, norm_reasons = normalize_extracted_fields(
            extracted,
            date_order=DateOrderPolicy.DMY,
        )
        results[name] = validate_invoice(normalized, norm_reasons)

    assert results["invoice-101.png"].status == ValidationStatus.VALID
    assert results["invoice-101-copy.png"].status == ValidationStatus.VALID
    assert results["invoice-102.png"].status == ValidationStatus.VALID
    assert results["invoice-103-review.png"].status == ValidationStatus.INVALID

    v101 = results["invoice-101.png"].validated_invoice
    v101_copy = results["invoice-101-copy.png"].validated_invoice
    assert v101 is not None and v101_copy is not None
    assert v101.vendor_key == v101_copy.vendor_key
    assert v101.invoice_number_key == v101_copy.invoice_number_key
    assert v101.invoice_date == v101_copy.invoice_date
    assert v101.total_paise == v101_copy.total_paise == 141659

    r103 = results["invoice-103-review.png"]
    assert r103.validated_invoice is None
    assert {r.code for r in r103.reasons} == {
        ReviewReasonCode.MISSING_FIELD,
        ReviewReasonCode.AMBIGUOUS_AMOUNT,
    }


@pytest.mark.ocr
def test_real_ocr_to_validation_on_fixtures() -> None:
    fixtures_dir = Path("fixtures")
    discovered = discover_images(fixtures_dir)
    engine = TesseractOCREngine()
    engine.preflight("eng")
    cfg = OCRConfig(language="eng", psm=6, timeout_seconds=30.0)

    by_name = {}
    for item in discovered:
        img = load_image(item.absolute_path, relative_path=item.relative_path)
        attempt = engine.recognize(img, cfg)
        assert attempt.outcome == OCROutcome.SUCCESS
        assert attempt.raw_text is not None
        extracted = extract_fields(attempt.raw_text)
        normalized, norm_reasons = normalize_extracted_fields(
            extracted,
            date_order=DateOrderPolicy.DMY,
        )
        by_name[item.filename] = validate_invoice(normalized, norm_reasons)

    assert by_name["invoice-101.png"].status == ValidationStatus.VALID
    assert by_name["invoice-101-copy.png"].status == ValidationStatus.VALID
    assert by_name["invoice-102.png"].status == ValidationStatus.VALID
    assert by_name["invoice-103-review.png"].status == ValidationStatus.INVALID
    assert by_name["invoice-103-review.png"].validated_invoice is None

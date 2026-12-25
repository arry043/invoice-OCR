"""Unit tests for PHASE-01 domain models, invariants, and protocol boundaries."""

from __future__ import annotations

import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

import pytest

from invoice_ocr.contracts import (
    InvoiceRepository,
    OCREngine,
    ReportSerializer,
)
from invoice_ocr.models import (
    MAX_AMOUNT_PAISE,
    DateOrderPolicy,
    ExtractedFields,
    ImageInput,
    ImportConfig,
    ImportSummary,
    InvoiceField,
    NormalizedInvoice,
    OCRAttempt,
    OCRConfig,
    OCROutcome,
    PersistenceDisposition,
    RawFieldCandidate,
    ReviewReason,
    ReviewReasonCode,
    ScanResult,
    ValidatedInvoice,
    ValidationResult,
    ValidationStatus,
)
from invoice_ocr.serialization import DomainJSONSerializer


class FakeOCREngine:
    """Deterministic in-memory OCR engine for unit tests."""

    def __init__(self, responses: dict[str, OCRAttempt]) -> None:
        self._responses = responses

    def recognize(self, image: ImageInput, config: OCRConfig) -> OCRAttempt:
        if image.source_filename in self._responses:
            return self._responses[image.source_filename]
        return OCRAttempt(
            attempt_no=1,
            outcome=OCROutcome.FAILED,
            raw_text=None,
            engine="fake-ocr",
            config=config,
            error=f"No canned response for {image.source_filename}",
        )


def _sample_validated_invoice(*, tax_paise: int = 21609) -> ValidatedInvoice:
    subtotal = 120050
    return ValidatedInvoice(
        invoice_number="TNM-101",
        invoice_number_key="tnm-101",
        vendor="Acme Office Supplies",
        vendor_key="acme office supplies",
        invoice_date=date(2026, 10, 1),
        currency="INR",
        subtotal_paise=subtotal,
        tax_paise=tax_paise,
        total_paise=subtotal + tax_paise,
    )


def test_raw_field_candidate_and_multiple_candidates() -> None:
    c1 = RawFieldCandidate(label="Total", value="1416.59", line_number=10, confidence=94.5)
    c2 = RawFieldCandidate(label="Grand Total", value="1416.59", line_number=12)
    extracted = ExtractedFields(total=(c1, c2))
    assert extracted.candidates_for(InvoiceField.TOTAL) == (c1, c2)
    assert extracted.candidates_for(InvoiceField.INVOICE_DATE) == ()


@pytest.mark.parametrize(
    ("kwargs", "exc_type"),
    [
        ({"label": "  ", "value": "x", "line_number": 1}, ValueError),
        ({"label": "Total", "value": "x", "line_number": 0}, ValueError),
        ({"label": "Total", "value": "x", "line_number": 1, "confidence": -1.0}, ValueError),
        (
            {"label": "Total", "value": "x", "line_number": 1, "confidence": float("nan")},
            ValueError,
        ),
    ],
)
def test_raw_field_candidate_rejects_invalid_values(
    kwargs: dict[str, object],
    exc_type: type[Exception],
) -> None:
    with pytest.raises(exc_type):
        RawFieldCandidate(**kwargs)  # type: ignore[arg-type]


def test_ocr_attempt_failure_cannot_masquerade_as_success() -> None:
    cfg = OCRConfig()
    with pytest.raises(ValueError, match="non-None raw_text"):
        OCRAttempt(
            attempt_no=1,
            outcome=OCROutcome.SUCCESS,
            raw_text=None,
            engine="tesseract",
            config=cfg,
        )
    with pytest.raises(ValueError, match="error details"):
        OCRAttempt(
            attempt_no=1,
            outcome=OCROutcome.TIMEOUT,
            raw_text=None,
            engine="tesseract",
            config=cfg,
            error=None,
        )


def test_monetary_zero_vs_none_and_exact_paise_invariants() -> None:
    zero_tax_invoice = _sample_validated_invoice(tax_paise=0)
    assert zero_tax_invoice.tax_paise == 0
    assert zero_tax_invoice.total_paise == 120050

    partial = NormalizedInvoice(
        invoice_number="TNM-103",
        invoice_number_key="tnm-103",
        vendor="Gamma Paper Co",
        vendor_key="gamma paper co",
        invoice_date=None,
        currency="INR",
        subtotal_paise=100000,
        tax_paise=0,
        total_paise=None,
    )
    assert partial.tax_paise == 0
    assert partial.total_paise is None
    assert partial.invoice_date is None


@pytest.mark.parametrize(
    ("field_name", "bad_value", "exc_type"),
    [
        ("subtotal_paise", -1, ValueError),
        ("tax_paise", MAX_AMOUNT_PAISE + 1, ValueError),
        ("total_paise", 12.34, TypeError),
        ("subtotal_paise", True, TypeError),
        ("invoice_date", datetime(2026, 10, 1, 12, 0), TypeError),
    ],
)
def test_normalized_invoice_rejects_invalid_money_and_date_types(
    field_name: str,
    bad_value: object,
    exc_type: type[Exception],
) -> None:
    with pytest.raises(exc_type):
        NormalizedInvoice(**{field_name: bad_value})  # type: ignore[arg-type]


def test_validated_invoice_enforces_exact_arithmetic_and_currency() -> None:
    with pytest.raises(ValueError, match="arithmetic invariant"):
        ValidatedInvoice(
            invoice_number="TNM-101",
            invoice_number_key="tnm-101",
            vendor="Acme",
            vendor_key="acme",
            invoice_date=date(2026, 10, 1),
            currency="INR",
            subtotal_paise=100000,
            tax_paise=18000,
            total_paise=118001,
        )

    with pytest.raises(ValueError, match="currency"):
        ValidatedInvoice(
            invoice_number="TNM-101",
            invoice_number_key="tnm-101",
            vendor="Acme",
            vendor_key="acme",
            invoice_date=date(2026, 10, 1),
            currency="USD",
            subtotal_paise=100000,
            tax_paise=18000,
            total_paise=118000,
        )


def test_validation_and_persistence_dispositions_are_independent() -> None:
    valid_inv = _sample_validated_invoice()
    norm = NormalizedInvoice(
        invoice_number=valid_inv.invoice_number,
        invoice_number_key=valid_inv.invoice_number_key,
        vendor=valid_inv.vendor,
        vendor_key=valid_inv.vendor_key,
        invoice_date=valid_inv.invoice_date,
        currency=valid_inv.currency,
        subtotal_paise=valid_inv.subtotal_paise,
        tax_paise=valid_inv.tax_paise,
        total_paise=valid_inv.total_paise,
    )
    validation = ValidationResult(
        status=ValidationStatus.VALID,
        normalized=norm,
        validated_invoice=valid_inv,
    )

    inserted = ScanResult(
        source_filename="invoice-101.png",
        source_path=Path("fixtures/invoice-101.png"),
        sha256="abc",
        normalized_fields=validation.normalized,
        validation_status=validation.status,
        disposition=PersistenceDisposition.INSERTED,
        scan_id=1,
        invoice_id=1,
    )
    duplicate = ScanResult(
        source_filename="invoice-101-copy.png",
        source_path=Path("fixtures/invoice-101-copy.png"),
        sha256="def",
        normalized_fields=validation.normalized,
        validation_status=validation.status,
        disposition=PersistenceDisposition.DUPLICATE,
        scan_id=2,
        invoice_id=1,
    )
    # Valid arithmetic/fields, but conflicting duplicate must go to needs_review with no invoice_id
    conflict = ScanResult(
        source_filename="invoice-101-conflict.png",
        source_path=Path("fixtures/invoice-101-conflict.png"),
        sha256="ghi",
        normalized_fields=validation.normalized,
        validation_status=ValidationStatus.VALID,
        disposition=PersistenceDisposition.NEEDS_REVIEW,
        review_reasons=(
            ReviewReason(
                code=ReviewReasonCode.DUPLICATE_CONFLICT,
                field=InvoiceField.TOTAL,
                message="Existing invoice has different total",
                evidence="141659",
            ),
        ),
        scan_id=3,
        invoice_id=None,
    )

    assert inserted.disposition == PersistenceDisposition.INSERTED
    assert duplicate.disposition == PersistenceDisposition.DUPLICATE
    assert duplicate.invoice_id == 1
    assert conflict.validation_status == ValidationStatus.VALID
    assert conflict.disposition == PersistenceDisposition.NEEDS_REVIEW
    assert conflict.invoice_id is None


def test_invalid_scan_with_multiple_independent_reasons() -> None:
    reasons = (
        ReviewReason(
            code=ReviewReasonCode.MISSING_FIELD,
            field=InvoiceField.INVOICE_DATE,
            message="Invoice date was not supplied",
            evidence="[not supplied]",
        ),
        ReviewReason(
            code=ReviewReasonCode.AMBIGUOUS_AMOUNT,
            field=InvoiceField.TOTAL,
            message="Total contains unreadable glyph",
            evidence="11?0.00",
        ),
    )
    partial = NormalizedInvoice(
        invoice_number="TNM-103",
        invoice_number_key="tnm-103",
        vendor="Gamma Paper Co",
        vendor_key="gamma paper co",
        invoice_date=None,
        currency="INR",
        subtotal_paise=100000,
        tax_paise=18000,
        total_paise=None,
    )
    validation = ValidationResult(
        status=ValidationStatus.INVALID,
        normalized=partial,
        reasons=reasons,
    )
    assert validation.validated_invoice is None
    assert len(validation.reasons) == 2

    with pytest.raises(ValueError, match="must have invoice_id=None"):
        ScanResult(
            source_filename="invoice-103-review.png",
            source_path=Path("fixtures/invoice-103-review.png"),
            validation_status=ValidationStatus.INVALID,
            disposition=PersistenceDisposition.NEEDS_REVIEW,
            review_reasons=reasons,
            invoice_id=99,
        )


def test_import_summary_invariants() -> None:
    summary = ImportSummary(
        discovered=4,
        inserted=2,
        duplicate=1,
        already_imported=0,
        needs_review=1,
        failed=0,
    )
    assert summary.processed == 4

    with pytest.raises(ValueError, match="non-negative"):
        ImportSummary(
            discovered=1,
            inserted=2,
            duplicate=0,
            already_imported=0,
            needs_review=0,
            failed=-1,
        )

    with pytest.raises(ValueError, match="invariant violated"):
        ImportSummary(
            discovered=5,
            inserted=2,
            duplicate=1,
            already_imported=0,
            needs_review=1,
            failed=0,
        )


def test_import_config_validation() -> None:
    cfg = ImportConfig(
        input_dir=Path("fixtures"),
        db_path=Path("data/invoices.sqlite3"),
        report_path=Path("outputs/report.json"),
        date_order=DateOrderPolicy.STRICT,
    )
    assert cfg.date_order == DateOrderPolicy.STRICT

    with pytest.raises(ValueError, match="ocr_timeout_seconds"):
        ImportConfig(
            input_dir=Path("fixtures"),
            db_path=Path("data/invoices.sqlite3"),
            report_path=Path("outputs/report.json"),
            ocr_timeout_seconds=0,
        )
    with pytest.raises(ValueError, match="ocr_language"):
        ImportConfig(
            input_dir=Path("fixtures"),
            db_path=Path("data/invoices.sqlite3"),
            report_path=Path("outputs/report.json"),
            ocr_language=" ",
        )
    with pytest.raises(ValueError, match="ocr_psm"):
        ImportConfig(
            input_dir=Path("fixtures"),
            db_path=Path("data/invoices.sqlite3"),
            report_path=Path("outputs/report.json"),
            ocr_psm=-1,
        )


def test_validation_result_and_scan_result_invariants() -> None:
    valid_inv = _sample_validated_invoice()
    norm = NormalizedInvoice(
        invoice_number=valid_inv.invoice_number,
        invoice_number_key=valid_inv.invoice_number_key,
        vendor=valid_inv.vendor,
        vendor_key=valid_inv.vendor_key,
        invoice_date=valid_inv.invoice_date,
        currency=valid_inv.currency,
        subtotal_paise=valid_inv.subtotal_paise,
        tax_paise=valid_inv.tax_paise,
        total_paise=valid_inv.total_paise,
    )
    reason = ReviewReason(code=ReviewReasonCode.MISSING_FIELD, message="Missing field")

    with pytest.raises(ValueError, match="must include validated_invoice"):
        ValidationResult(status=ValidationStatus.VALID, normalized=norm)

    with pytest.raises(ValueError, match="must not contain review reasons"):
        ValidationResult(
            status=ValidationStatus.VALID,
            normalized=norm,
            validated_invoice=valid_inv,
            reasons=(reason,),
        )

    with pytest.raises(ValueError, match="must not include validated_invoice"):
        ValidationResult(
            status=ValidationStatus.INVALID,
            normalized=norm,
            validated_invoice=valid_inv,
            reasons=(reason,),
        )

    with pytest.raises(ValueError, match="at least one ReviewReason"):
        ValidationResult(status=ValidationStatus.INVALID, normalized=norm)

    with pytest.raises(ValueError, match="requires invoice_id"):
        ScanResult(
            source_filename="a.png",
            source_path=Path("a.png"),
            validation_status=ValidationStatus.VALID,
            disposition=PersistenceDisposition.INSERTED,
            invoice_id=None,
        )

    with pytest.raises(ValueError, match="requires VALID validation_status"):
        ScanResult(
            source_filename="a.png",
            source_path=Path("a.png"),
            validation_status=ValidationStatus.INVALID,
            disposition=PersistenceDisposition.INSERTED,
            invoice_id=1,
        )


def test_fake_ocr_engine_conforms_to_protocol() -> None:
    cfg = OCRConfig()
    canned = OCRAttempt(
        attempt_no=1,
        outcome=OCROutcome.SUCCESS,
        raw_text="Invoice Number: TNM-101\n",
        engine="fake-ocr",
        config=cfg,
    )
    engine = FakeOCREngine({"invoice-101.png": canned})
    assert isinstance(engine, OCREngine)
    assert isinstance(DomainJSONSerializer(), ReportSerializer)
    # Protocol runtime checkability sanity check
    assert InvoiceRepository is not None

    img = ImageInput(
        source_path=Path("fixtures/invoice-101.png"),
        source_filename="invoice-101.png",
        sha256="deadbeef",
        width=100,
        height=100,
        image_format="PNG",
        data=b"pngbytes",
    )
    assert engine.recognize(img, cfg) == canned

    missing_img = ImageInput(
        source_path=Path("fixtures/other.png"),
        source_filename="other.png",
        sha256="cafebabe",
        width=100,
        height=100,
        image_format="PNG",
        data=b"pngbytes",
    )
    failed = engine.recognize(missing_img, cfg)
    assert failed.outcome == OCROutcome.FAILED
    assert failed.raw_text is None
    assert failed.error is not None


def test_domain_modules_import_without_infrastructure_dependencies() -> None:
    script = (
        "import sys; "
        "sys.modules['PIL'] = None; "
        "sys.modules['pytesseract'] = None; "
        "sys.modules['sqlite3'] = None; "
        "import invoice_ocr.models, invoice_ocr.contracts, invoice_ocr.serialization; "
        "print('isolated-ok')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "isolated-ok" in proc.stdout

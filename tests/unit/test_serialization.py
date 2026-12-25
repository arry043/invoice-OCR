"""Unit tests for deterministic domain JSON serialization."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from invoice_ocr.models import (
    DateOrderPolicy,
    ExtractedFields,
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
from invoice_ocr.serialization import DomainJSONSerializer, dumps_json, to_json_value


def test_serialization_dates_nulls_zero_and_decimals() -> None:
    payload = {
        "invoice_date": date(2026, 10, 1),
        "missing_date": None,
        "tax_paise": 0,
        "decimal_amount": Decimal("1200.50"),
    }
    encoded = dumps_json(payload)
    decoded = json.loads(encoded)
    assert decoded == {
        "invoice_date": "2026-10-01",
        "missing_date": None,
        "tax_paise": 0,
        "decimal_amount": "1200.50",
    }
    assert isinstance(decoded["tax_paise"], int)
    assert isinstance(decoded["decimal_amount"], str)


def test_serialization_rejects_floats_and_unsupported_objects() -> None:
    with pytest.raises(TypeError, match="Floating-point"):
        to_json_value(1200.50)

    class CustomObj:
        pass

    with pytest.raises(TypeError, match="Unsupported type"):
        to_json_value(CustomObj())

    with pytest.raises(TypeError, match="keys must be strings"):
        to_json_value({1: "one"})


def test_scan_result_serialization_preserves_evidence_and_nulls() -> None:
    attempt = OCRAttempt(
        attempt_no=1,
        outcome=OCROutcome.SUCCESS,
        raw_text="Invoice Number: TNM-103\nDate: [not supplied]\nTotal: 11?0.00\n",
        engine="tesseract",
        engine_version="5.5.6",
        config=OCRConfig(),
        duration_ms=42,
    )
    extracted = ExtractedFields(
        invoice_number=(RawFieldCandidate("Invoice Number", "TNM-103", 1),),
        invoice_date=(RawFieldCandidate("Date", "[not supplied]", 2),),
        total=(RawFieldCandidate("Total", "11?0.00", 3),),
    )
    normalized = NormalizedInvoice(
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
    reasons = (
        ReviewReason(
            code=ReviewReasonCode.MISSING_FIELD,
            field=InvoiceField.INVOICE_DATE,
            message="Missing invoice date",
            evidence="[not supplied]",
        ),
        ReviewReason(
            code=ReviewReasonCode.AMBIGUOUS_AMOUNT,
            field=InvoiceField.TOTAL,
            message="Ambiguous total amount",
            evidence="11?0.00",
        ),
    )
    scan = ScanResult(
        source_filename="invoice-103-review.png",
        source_path=Path("fixtures/invoice-103-review.png"),
        sha256="220bbf",
        attempts=(attempt,),
        extracted_fields=extracted,
        normalized_fields=normalized,
        validation_status=ValidationStatus.INVALID,
        disposition=PersistenceDisposition.NEEDS_REVIEW,
        review_reasons=reasons,
        scan_id=4,
        invoice_id=None,
    )

    serializer = DomainJSONSerializer()
    serialized = serializer.dumps(scan)
    data = json.loads(serialized)

    assert data["source_filename"] == "invoice-103-review.png"
    assert data["status"] == "needs_review"
    assert data["validation"] == "invalid"
    assert data["invoice_id"] is None
    assert data["normalized_fields"]["invoice_date"] is None
    assert data["normalized_fields"]["total_paise"] is None
    assert data["normalized_fields"]["subtotal_paise"] == 100000
    assert len(data["review_reasons"]) == 2
    assert data["review_reasons"][0]["code"] == "MISSING_FIELD"
    assert data["review_reasons"][1]["evidence"] == "11?0.00"
    assert data["raw_fields"]["total"][0]["value"] == "11?0.00"


def test_import_summary_serialization() -> None:
    summary = ImportSummary(
        discovered=4,
        inserted=2,
        duplicate=1,
        already_imported=0,
        needs_review=1,
        failed=0,
    )
    data = json.loads(dumps_json(summary))
    assert data == {
        "discovered": 4,
        "processed": 4,
        "inserted": 2,
        "duplicate": 1,
        "already_imported": 0,
        "needs_review": 1,
        "failed": 0,
    }


def test_validated_invoice_validation_result_and_config_serialization() -> None:
    inv = ValidatedInvoice(
        invoice_number="TNM-101",
        invoice_number_key="tnm-101",
        vendor="Acme Office Supplies",
        vendor_key="acme office supplies",
        invoice_date=date(2026, 10, 1),
        currency="INR",
        subtotal_paise=120050,
        tax_paise=21609,
        total_paise=141659,
    )
    norm = NormalizedInvoice(
        invoice_number=inv.invoice_number,
        invoice_number_key=inv.invoice_number_key,
        vendor=inv.vendor,
        vendor_key=inv.vendor_key,
        invoice_date=inv.invoice_date,
        currency=inv.currency,
        subtotal_paise=inv.subtotal_paise,
        tax_paise=inv.tax_paise,
        total_paise=inv.total_paise,
    )
    val_res = ValidationResult(
        status=ValidationStatus.VALID,
        normalized=norm,
        validated_invoice=inv,
    )
    cfg = ImportConfig(
        input_dir=Path("fixtures"),
        db_path=Path("data/invoices.sqlite3"),
        report_path=Path("outputs/report.json"),
        date_order=DateOrderPolicy.STRICT,
    )
    ts = datetime(2026, 10, 1, 12, 30, 0, tzinfo=UTC)
    encoded = dumps_json({"validation": val_res, "config": cfg, "timestamp": ts})
    decoded = json.loads(encoded)
    assert decoded["validation"]["status"] == "valid"
    assert decoded["validation"]["validated_invoice"]["total_paise"] == 141659
    assert decoded["config"]["date_order"] == "strict"
    assert decoded["timestamp"] == "2026-10-01T12:30:00+00:00"

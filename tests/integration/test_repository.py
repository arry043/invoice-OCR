"""Integration tests for SQLiteInvoiceRepository duplicate resolution and traceability."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from invoice_ocr.database import apply_migrations, connect_sqlite
from invoice_ocr.errors import DatabaseError
from invoice_ocr.models import (
    OCRAttempt,
    OCRConfig,
    OCROutcome,
    PersistenceDisposition,
    ReviewReasonCode,
    RunStatus,
    ValidatedInvoice,
    ValidationStatus,
)
from invoice_ocr.repository import SQLiteInvoiceRepository


def _invoice(
    *,
    number: str = "TNM-101",
    vendor: str = "Acme Office Supplies",
    invoice_date: date = date(2026, 10, 1),
    subtotal: int = 120050,
    tax: int = 21609,
) -> ValidatedInvoice:
    return ValidatedInvoice(
        invoice_number=number,
        invoice_number_key=number.casefold(),
        vendor=vendor,
        vendor_key=" ".join(vendor.split()).casefold(),
        invoice_date=invoice_date,
        currency="INR",
        subtotal_paise=subtotal,
        tax_paise=tax,
        total_paise=subtotal + tax,
    )


def test_repository_insert_duplicate_already_imported_and_conflict() -> None:
    conn = connect_sqlite(":memory:")
    try:
        apply_migrations(conn)
        repo = SQLiteInvoiceRepository(conn)

        repo.start_run("run-1", "2026-10-01T00:00:00+00:00", "fixtures", "{}")
        scan1 = repo.upsert_source_scan(
            "/abs/dir1/invoice-101.png",
            "sha-101",
            "2026-10-01T00:00:00+00:00",
        )
        attempt1 = OCRAttempt(
            attempt_no=1,
            outcome=OCROutcome.SUCCESS,
            raw_text="Invoice: TNM-101\n",
            engine="tesseract",
            config=OCRConfig(),
        )
        repo.record_ocr_attempt("run-1", scan1, "invoice-101.png", "invoice-101.png", attempt1)

        res1 = repo.persist_validated_invoice(
            "run-1",
            scan1,
            "invoice-101.png",
            "invoice-101.png",
            _invoice(),
            "{}",
            "2026-10-01T00:00:00+00:00",
        )
        assert res1.disposition == PersistenceDisposition.INSERTED
        assert res1.invoice_id is not None

        # New scan with different vendor capitalization & matching payload -> DUPLICATE
        scan2 = repo.upsert_source_scan(
            "/abs/dir1/invoice-101-copy.png",
            "sha-101-copy",
            "2026-10-01T00:00:01+00:00",
        )
        res2 = repo.persist_validated_invoice(
            "run-1",
            scan2,
            "invoice-101-copy.png",
            "invoice-101-copy.png",
            _invoice(vendor="ACME OFFICE SUPPLIES"),
            "{}",
            "2026-10-01T00:00:01+00:00",
        )
        assert res2.disposition == PersistenceDisposition.DUPLICATE
        assert res2.invoice_id == res1.invoice_id

        # Same invoice number under a DIFFERENT vendor -> INSERTED as distinct invoice
        scan_other_vendor = repo.upsert_source_scan(
            "/abs/dir1/other.png",
            "sha-other",
            "2026-10-01T00:00:02+00:00",
        )
        res_other = repo.persist_validated_invoice(
            "run-1",
            scan_other_vendor,
            "other.png",
            "other.png",
            _invoice(vendor="Beta Print Studio"),
            "{}",
            "2026-10-01T00:00:02+00:00",
        )
        assert res_other.disposition == PersistenceDisposition.INSERTED
        assert res_other.invoice_id != res1.invoice_id
        repo.finish_run("run-1", "2026-10-01T00:00:05+00:00", RunStatus.COMPLETED)

        # Second run with same unchanged source scan1 -> ALREADY_IMPORTED
        repo.start_run("run-2", "2026-10-01T00:01:00+00:00", "fixtures", "{}")
        scan1_again = repo.upsert_source_scan(
            "/abs/dir1/invoice-101.png",
            "sha-101",
            "2026-10-01T00:01:00+00:00",
        )
        assert scan1_again == scan1
        res_repeat = repo.persist_validated_invoice(
            "run-2",
            scan1_again,
            "invoice-101.png",
            "invoice-101.png",
            _invoice(),
            "{}",
            "2026-10-01T00:01:00+00:00",
        )
        assert res_repeat.disposition == PersistenceDisposition.ALREADY_IMPORTED
        assert res_repeat.invoice_id == res1.invoice_id

        # Changed bytes at same path with conflicting amount -> new scan_id, NEEDS_REVIEW
        scan_changed = repo.upsert_source_scan(
            "/abs/dir1/invoice-101.png",
            "sha-101-v2",
            "2026-10-01T00:01:01+00:00",
        )
        assert scan_changed != scan1
        res_conflict = repo.persist_validated_invoice(
            "run-2",
            scan_changed,
            "invoice-101-v2.png",
            "invoice-101-v2.png",
            _invoice(subtotal=99900, tax=0),
            "{}",
            "2026-10-01T00:01:01+00:00",
        )
        assert res_conflict.disposition == PersistenceDisposition.NEEDS_REVIEW
        assert res_conflict.invoice_id is None
        assert res_conflict.reasons[0].code == ReviewReasonCode.DUPLICATE_CONFLICT

        existing_after = repo.get_invoice_by_key("acme office supplies", "tnm-101")
        assert existing_after is not None
        assert existing_after.total_paise == 141659

        loaded = repo.load_run_results("run-1")
        assert len(loaded) == 3
        by_name = {r.source_filename: r for r in loaded}
        assert by_name["invoice-101.png"].attempts[0].raw_text == "Invoice: TNM-101\n"
    finally:
        conn.close()


def test_financial_rollback_preserves_source_and_ocr_evidence() -> None:
    conn = connect_sqlite(":memory:")
    try:
        apply_migrations(conn)
        repo = SQLiteInvoiceRepository(conn)
        repo.start_run("run-rb", "2026-10-01T00:00:00+00:00", "fixtures", "{}")
        scan_id = repo.upsert_source_scan("/abs/x.png", "sha-x", "2026-10-01T00:00:00+00:00")
        repo.record_ocr_attempt(
            "run-rb",
            scan_id,
            "x.png",
            "x.png",
            OCRAttempt(
                attempt_no=1,
                outcome=OCROutcome.SUCCESS,
                raw_text="Invoice: TNM-999\n",
                engine="tesseract",
                config=OCRConfig(),
            ),
        )
        # First insert succeeds
        repo.persist_validated_invoice(
            "run-rb",
            scan_id,
            "x.png",
            "x.png",
            _invoice(number="TNM-999"),
            "{}",
            "2026-10-01T00:00:00+00:00",
        )
        # Second insert with SAME (run_id, source_path) violates UNIQUE(run_id, source_path)
        # inside scan_results, so the financial transaction rolls back without orphan invoice!
        with pytest.raises(DatabaseError):
            repo.persist_validated_invoice(
                "run-rb",
                scan_id,
                "x.png",
                "x.png",
                _invoice(number="TNM-888"),
                "{}",
                "2026-10-01T00:00:01+00:00",
            )

        assert repo.get_invoice_by_key("acme office supplies", "tnm-888") is None
        attempts = conn.execute("SELECT count(*) FROM scan_attempts;").fetchone()
        assert attempts is not None and int(attempts[0]) == 1
    finally:
        conn.close()


def test_source_identity_distinguishes_same_filename_across_roots_and_same_bytes() -> None:
    conn = connect_sqlite(":memory:")
    try:
        apply_migrations(conn)
        repo = SQLiteInvoiceRepository(conn)
        s1 = repo.upsert_source_scan(
            str(Path("/root_a/inv.png")),
            "same-sha",
            "2026-10-01T00:00:00+00:00",
        )
        s2 = repo.upsert_source_scan(
            str(Path("/root_b/inv.png")),
            "same-sha",
            "2026-10-01T00:00:00+00:00",
        )
        s3 = repo.upsert_source_scan(
            str(Path("/root_a/inv-copy.png")),
            "same-sha",
            "2026-10-01T00:00:00+00:00",
        )
        assert len({s1, s2, s3}) == 3
    finally:
        conn.close()


def test_record_non_inserted_result_for_pre_ocr_failure() -> None:
    conn = connect_sqlite(":memory:")
    try:
        apply_migrations(conn)
        repo = SQLiteInvoiceRepository(conn)
        repo.start_run("run-f", "2026-10-01T00:00:00+00:00", "fixtures", "{}")
        repo.record_non_inserted_result(
            "run-f",
            None,
            "broken.png",
            "broken.png",
            PersistenceDisposition.FAILED,
            "null",
            "[]",
            validation_status=ValidationStatus.NOT_EVALUATED,
            error_message="corrupt image",
        )
        loaded = repo.load_run_results("run-f")
        assert len(loaded) == 1
        assert loaded[0].scan_id is None
        assert loaded[0].invoice_id is None
        assert loaded[0].disposition == PersistenceDisposition.FAILED
        assert loaded[0].error == "corrupt image"
    finally:
        conn.close()

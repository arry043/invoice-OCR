"""Integration tests for resilient import orchestration with fake OCR."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from invoice_ocr.database import apply_migrations, connect_sqlite
from invoice_ocr.errors import DatabaseError
from invoice_ocr.models import (
    DateOrderPolicy,
    ImageInput,
    ImportConfig,
    OCRAttempt,
    OCRConfig,
    OCROutcome,
    PersistenceDisposition,
    ReviewReasonCode,
    RunStatus,
)
from invoice_ocr.pipeline import run_import
from invoice_ocr.repository import SQLiteInvoiceRepository


def _create_png(path: Path, color: str = "white") -> None:
    Image.new("RGB", (32, 32), color=color).save(path, format="PNG")


class _FakeOCREngine:
    def __init__(self, responses: dict[str, OCRAttempt | str]) -> None:
        self._responses = responses

    def recognize(
        self,
        image: ImageInput,
        config: OCRConfig,
        *,
        attempt_no: int = 1,
    ) -> OCRAttempt:
        resp = self._responses[image.source_filename]
        if isinstance(resp, OCRAttempt):
            return resp
        return OCRAttempt(
            attempt_no=attempt_no,
            outcome=OCROutcome.SUCCESS,
            raw_text=resp,
            engine="fake-ocr",
            config=config,
        )


def test_end_to_end_four_fixtures_first_and_second_import(tmp_path: Path) -> None:
    input_dir = tmp_path / "scans"
    input_dir.mkdir()
    _create_png(input_dir / "scan_01.png", "white")
    _create_png(input_dir / "scan_02.png", "red")
    _create_png(input_dir / "scan_03.png", "green")
    _create_png(input_dir / "scan_04.png", "blue")

    engine = _FakeOCREngine(
        {
            "scan_01.png": (
                "Invoice: TNM-101\nVendor: ACME OFFICE SUPPLIES\nDate: 01/10/2026\n"
                "Currency: INR\nSubtotal: 1,200.50\nTax: 216.09\nTotal: 1,416.59\n"
            ),
            "scan_02.png": (
                "Invoice: TNM-102\nVendor: Beta Print Studio\nDate: 2026-10-02\n"
                "Currency: INR\nSubtotal: 1500.00\nTax: 270.00\nTotal: 1770.00\n"
            ),
            "scan_03.png": (
                "Invoice: TNM-101\nVendor: Acme Office Supplies\nDate: 2026-10-01\n"
                "Currency: INR\nSubtotal: 1200.50\nTax: 216.09\nTotal: 1416.59\n"
            ),
            "scan_04.png": (
                "Invoice: TNM-103\nVendor: Gamma Paper Co\nDate: [not supplied]\n"
                "Currency: INR\nSubtotal: 1000.00\nTax: 180.00\nTotal: 11?0.00\n"
            ),
        }
    )

    db_path = tmp_path / "invoices.sqlite3"
    cfg = ImportConfig(
        input_dir=input_dir,
        db_path=db_path,
        report_path=tmp_path / "report.json",
        date_order=DateOrderPolicy.DMY,
    )

    conn = connect_sqlite(db_path)
    try:
        apply_migrations(conn)
        repo = SQLiteInvoiceRepository(conn)

        first = run_import(cfg, ocr_engine=engine, repository=repo)
        assert first.summary.discovered == 4
        assert first.summary.inserted == 2
        assert first.summary.duplicate == 1
        assert first.summary.already_imported == 0
        assert first.summary.needs_review == 1
        assert first.summary.failed == 0

        inv_count = conn.execute("SELECT count(*) FROM invoices;").fetchone()
        scan_count = conn.execute("SELECT count(*) FROM source_scans;").fetchone()
        assert inv_count is not None and int(inv_count[0]) == 2
        assert scan_count is not None and int(scan_count[0]) == 4

        # Second import: 0 inserted, 3 already_imported, 1 needs_review
        second = run_import(cfg, ocr_engine=engine, repository=repo)
        assert second.summary.discovered == 4
        assert second.summary.inserted == 0
        assert second.summary.duplicate == 0
        assert second.summary.already_imported == 3
        assert second.summary.needs_review == 1
        assert second.summary.failed == 0

        inv_count_2 = conn.execute("SELECT count(*) FROM invoices;").fetchone()
        scan_count_2 = conn.execute("SELECT count(*) FROM source_scans;").fetchone()
        assert inv_count_2 is not None and int(inv_count_2[0]) == 2
        assert scan_count_2 is not None and int(scan_count_2[0]) == 4
    finally:
        conn.close()


def test_corrupt_image_and_ocr_timeout_are_isolated(tmp_path: Path) -> None:
    input_dir = tmp_path / "mixed"
    input_dir.mkdir()
    _create_png(input_dir / "01_valid.png")
    (input_dir / "02_corrupt.png").write_bytes(b"not-a-png")
    _create_png(input_dir / "03_timeout.png")

    ocr_cfg = OCRConfig()
    engine = _FakeOCREngine(
        {
            "01_valid.png": (
                "Invoice: TNM-101\nVendor: Acme\nDate: 2026-10-01\n"
                "Currency: INR\nSubtotal: 100.00\nTax: 0.00\nTotal: 100.00\n"
            ),
            "03_timeout.png": OCRAttempt(
                attempt_no=1,
                outcome=OCROutcome.TIMEOUT,
                raw_text=None,
                engine="fake-ocr",
                config=ocr_cfg,
                error="OCR timed out after 30s",
            ),
        }
    )

    db_path = tmp_path / "mixed.sqlite3"
    cfg = ImportConfig(
        input_dir=input_dir,
        db_path=db_path,
        report_path=tmp_path / "report.json",
    )
    conn = connect_sqlite(db_path)
    try:
        apply_migrations(conn)
        repo = SQLiteInvoiceRepository(conn)
        res = run_import(cfg, ocr_engine=engine, repository=repo)
        assert res.summary.discovered == 3
        assert res.summary.inserted == 1
        assert res.summary.failed == 2

        by_name = {r.source_filename: r for r in res.results}
        assert by_name["02_corrupt.png"].disposition == PersistenceDisposition.FAILED
        assert by_name["02_corrupt.png"].review_reasons[0].code == ReviewReasonCode.IMAGE_INVALID
        assert by_name["03_timeout.png"].disposition == PersistenceDisposition.FAILED
        assert by_name["03_timeout.png"].review_reasons[0].code == ReviewReasonCode.OCR_TIMEOUT
    finally:
        conn.close()


def test_fatal_evidence_persistence_failure_marks_run_failed(tmp_path: Path) -> None:
    input_dir = tmp_path / "fatal"
    input_dir.mkdir()
    _create_png(input_dir / "a.png")

    class _BrokenRepo(SQLiteInvoiceRepository):
        def record_ocr_attempt(self, *args: Any, **kwargs: Any) -> None:
            raise DatabaseError("disk full")

    db_path = tmp_path / "fatal.sqlite3"
    cfg = ImportConfig(
        input_dir=input_dir,
        db_path=db_path,
        report_path=tmp_path / "report.json",
    )
    conn = connect_sqlite(db_path)
    try:
        apply_migrations(conn)
        repo = _BrokenRepo(conn)
        engine = _FakeOCREngine({"a.png": "Invoice: TNM-101\n"})
        with pytest.raises(DatabaseError, match="disk full"):
            run_import(cfg, ocr_engine=engine, repository=repo)

        run_row = conn.execute("SELECT status, error_message FROM import_runs;").fetchone()
        assert run_row is not None
        assert run_row["status"] == RunStatus.FAILED.value
        assert "disk full" in str(run_row["error_message"])
    finally:
        conn.close()


def test_interrupted_run_marks_interrupted_and_preserves_committed_records(
    tmp_path: Path,
) -> None:
    input_dir = tmp_path / "interrupt"
    input_dir.mkdir()
    _create_png(input_dir / "01.png")
    _create_png(input_dir / "02.png")

    class _InterruptEngine:
        def recognize(self, image: ImageInput, config: OCRConfig) -> OCRAttempt:
            if image.source_filename == "02.png":
                raise KeyboardInterrupt()
            return OCRAttempt(
                attempt_no=1,
                outcome=OCROutcome.SUCCESS,
                raw_text=(
                    "Invoice: TNM-101\nVendor: Acme\nDate: 2026-10-01\n"
                    "Currency: INR\nSubtotal: 100.00\nTax: 0.00\nTotal: 100.00\n"
                ),
                engine="fake-ocr",
                config=config,
            )

    db_path = tmp_path / "interrupt.sqlite3"
    cfg = ImportConfig(
        input_dir=input_dir,
        db_path=db_path,
        report_path=tmp_path / "report.json",
    )
    conn = connect_sqlite(db_path)
    try:
        apply_migrations(conn)
        repo = SQLiteInvoiceRepository(conn)
        with pytest.raises(KeyboardInterrupt):
            run_import(cfg, ocr_engine=_InterruptEngine(), repository=repo)

        run_row = conn.execute("SELECT status FROM import_runs;").fetchone()
        inv_count = conn.execute("SELECT count(*) FROM invoices;").fetchone()
        assert run_row is not None and run_row["status"] == RunStatus.INTERRUPTED.value
        assert inv_count is not None and int(inv_count[0]) == 1
    finally:
        conn.close()

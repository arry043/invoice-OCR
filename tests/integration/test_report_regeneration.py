"""Integration tests for report regeneration from SQLite without OCR or images."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from PIL import Image

from invoice_ocr.cli import EXIT_FATAL, EXIT_OK, main
from invoice_ocr.database import apply_migrations, connect_sqlite
from invoice_ocr.models import (
    DateOrderPolicy,
    ImageInput,
    ImportConfig,
    OCRAttempt,
    OCRConfig,
    OCROutcome,
)
from invoice_ocr.pipeline import run_import
from invoice_ocr.repository import SQLiteInvoiceRepository


class _FakeOCR:
    def recognize(self, image: ImageInput, config: OCRConfig) -> OCRAttempt:
        if image.source_filename == "ok.png":
            return OCRAttempt(
                attempt_no=1,
                outcome=OCROutcome.SUCCESS,
                raw_text=(
                    "Invoice: TNM-101\nVendor: Acme\nDate: 2026-10-01\n"
                    "Currency: INR\nSubtotal: 100.00\nTax: 18.00\nTotal: 118.00\n"
                ),
                engine="fake-ocr",
                config=config,
            )
        return OCRAttempt(
            attempt_no=1,
            outcome=OCROutcome.SUCCESS,
            raw_text=(
                "Invoice: TNM-103\nVendor: Gamma\nDate: [not supplied]\n"
                "Currency: INR\nSubtotal: 100.00\nTax: 18.00\nTotal: 11?0.00\n"
            ),
            engine="fake-ocr",
            config=config,
        )


def test_report_regenerates_without_images_or_tesseract(tmp_path: Path) -> None:
    input_dir = tmp_path / "scans"
    input_dir.mkdir()
    Image.new("RGB", (20, 20), "white").save(input_dir / "ok.png", format="PNG")
    Image.new("RGB", (20, 20), "white").save(input_dir / "rev.png", format="PNG")

    db_path = tmp_path / "db.sqlite3"
    cfg = ImportConfig(
        input_dir=input_dir,
        db_path=db_path,
        report_path=tmp_path / "initial.json",
        date_order=DateOrderPolicy.DMY,
    )
    conn = connect_sqlite(db_path)
    try:
        apply_migrations(conn)
        repo = SQLiteInvoiceRepository(conn)
        res = run_import(cfg, ocr_engine=_FakeOCR(), repository=repo)
    finally:
        conn.close()

    # Remove original images completely to prove report command does not touch them
    shutil.rmtree(input_dir)

    out_latest = tmp_path / "latest.json"
    out_by_id = tmp_path / "by_id.json"
    assert main(["report", "--db", str(db_path), "--output", str(out_latest)]) == EXIT_OK
    assert (
        main(
            [
                "report",
                "--db",
                str(db_path),
                "--run-id",
                res.run_id,
                "--output",
                str(out_by_id),
            ]
        )
        == EXIT_OK
    )

    data_latest = json.loads(out_latest.read_text(encoding="utf-8"))
    data_by_id = json.loads(out_by_id.read_text(encoding="utf-8"))
    assert data_latest == data_by_id
    assert data_latest["schema_version"] == "1.0"
    assert data_latest["run"]["id"] == res.run_id
    assert data_latest["summary"] == {
        "discovered": 2,
        "processed": 2,
        "inserted": 1,
        "duplicate": 0,
        "already_imported": 0,
        "needs_review": 1,
        "failed": 0,
    }
    assert len(data_latest["needs_review"]) == 1
    assert data_latest["needs_review"][0]["source_filename"] == "rev.png"

    # Unknown run_id returns fatal exit code
    assert (
        main(
            [
                "report",
                "--db",
                str(db_path),
                "--run-id",
                "does-not-exist",
                "--output",
                str(tmp_path / "bad.json"),
            ]
        )
        == EXIT_FATAL
    )

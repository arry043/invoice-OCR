"""Integration tests for CLI import, strict-exit, and real OCR smoke run."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from invoice_ocr import cli
from invoice_ocr.cli import EXIT_FATAL, EXIT_OK, EXIT_STRICT_REVIEW, main
from invoice_ocr.models import ImageInput, OCRAttempt, OCRConfig, OCROutcome


class _StubEngine:
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass

    def preflight(self, _lang: str) -> str:
        return "stub-5.0"

    def recognize(self, image: ImageInput, config: OCRConfig) -> OCRAttempt:
        if image.source_filename == "valid.png":
            return OCRAttempt(
                attempt_no=1,
                outcome=OCROutcome.SUCCESS,
                raw_text=(
                    "Invoice: TNM-101\nVendor: Acme\nDate: 2026-10-01\n"
                    "Currency: INR\nSubtotal: 100.00\nTax: 0.00\nTotal: 100.00\n"
                ),
                engine="stub",
                config=config,
            )
        return OCRAttempt(
            attempt_no=1,
            outcome=OCROutcome.SUCCESS,
            raw_text="Invoice: TNM-103\nVendor: Gamma\nDate: [not supplied]\n",
            engine="stub",
            config=config,
        )


def test_cli_import_default_vs_strict_exit_and_report_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli, "TesseractOCREngine", _StubEngine)

    input_dir = tmp_path / "scans"
    input_dir.mkdir()
    Image.new("RGB", (20, 20), "white").save(input_dir / "valid.png", format="PNG")
    Image.new("RGB", (20, 20), "white").save(input_dir / "review.png", format="PNG")

    db_path = tmp_path / "db.sqlite3"
    report_path = tmp_path / "report.json"

    # Default exit code is 0 even when a record needs review
    code_default = main(
        [
            "import",
            "--input",
            str(input_dir),
            "--db",
            str(db_path),
            "--report",
            str(report_path),
        ]
    )
    assert code_default == EXIT_OK
    report_data = json.loads(report_path.read_text(encoding="utf-8"))
    assert report_data["summary"]["inserted"] == 1
    assert report_data["summary"]["needs_review"] == 1

    # Strict exit returns 2 when review/failed records exist
    code_strict = main(
        [
            "import",
            "--input",
            str(input_dir),
            "--db",
            str(db_path),
            "--report",
            str(tmp_path / "report2.json"),
            "--strict-exit",
        ]
    )
    assert code_strict == EXIT_STRICT_REVIEW

    # Report publication failure returns 1 but preserves DB & prints recovery hint
    def fail_write(*_a: Any, **_kw: Any) -> None:
        raise cli.ReportError("disk full")

    monkeypatch.setattr(cli, "write_report_atomic", fail_write)
    code_pub_fail = main(
        [
            "import",
            "--input",
            str(input_dir),
            "--db",
            str(db_path),
            "--report",
            str(tmp_path / "report3.json"),
        ]
    )
    assert code_pub_fail == EXIT_FATAL
    err_out = capsys.readouterr().err
    assert "Recover with:" in err_out


@pytest.mark.ocr
def test_cli_real_ocr_end_to_end_on_fixtures(tmp_path: Path) -> None:
    db_path = tmp_path / "real.sqlite3"
    first_report = tmp_path / "first.json"
    second_report = tmp_path / "second.json"

    assert (
        main(
            [
                "import",
                "--input",
                "fixtures",
                "--db",
                str(db_path),
                "--report",
                str(first_report),
                "--date-order",
                "DMY",
            ]
        )
        == EXIT_OK
    )
    first_data = json.loads(first_report.read_text(encoding="utf-8"))
    assert first_data["summary"] == {
        "discovered": 4,
        "processed": 4,
        "inserted": 2,
        "duplicate": 1,
        "already_imported": 0,
        "needs_review": 1,
        "failed": 0,
    }

    assert (
        main(
            [
                "import",
                "--input",
                "fixtures",
                "--db",
                str(db_path),
                "--report",
                str(second_report),
                "--date-order",
                "DMY",
            ]
        )
        == EXIT_OK
    )
    second_data = json.loads(second_report.read_text(encoding="utf-8"))
    assert second_data["summary"] == {
        "discovered": 4,
        "processed": 4,
        "inserted": 0,
        "duplicate": 0,
        "already_imported": 3,
        "needs_review": 1,
        "failed": 0,
    }

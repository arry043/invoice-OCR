"""Unit tests for atomic JSON report writing, path collision checks, and schema."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from invoice_ocr.errors import ReportError
from invoice_ocr.reporting import validate_report_destination, write_report_atomic


def test_validate_report_destination_rejects_collisions_and_dirs(tmp_path: Path) -> None:
    db_path = tmp_path / "invoices.sqlite3"
    input_dir = tmp_path / "fixtures"
    input_dir.mkdir()

    existing_dir = tmp_path / "dir_target"
    existing_dir.mkdir()
    with pytest.raises(ReportError, match="existing directory"):
        validate_report_destination(existing_dir)

    with pytest.raises(ReportError, match="collides with database"):
        validate_report_destination(db_path, db_path=db_path)

    with pytest.raises(ReportError, match="collides with database"):
        validate_report_destination(Path(f"{db_path}-wal"), db_path=db_path)

    with pytest.raises(ReportError, match="inside input directory"):
        validate_report_destination(input_dir / "report.json", input_dir=input_dir)

    link_out = tmp_path / "link.json"
    link_out.symlink_to(tmp_path / "target.json")
    with pytest.raises(ReportError, match="symlink"):
        validate_report_destination(link_out)


def test_write_report_atomic_preserves_existing_on_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out_path = tmp_path / "outputs" / "report.json"
    write_report_atomic({"schema_version": "1.0", "records": []}, out_path)
    original_content = out_path.read_text(encoding="utf-8")

    # Serialization failure (NaN rejected by allow_nan=False) preserves existing report
    with pytest.raises(ReportError):
        write_report_atomic({"bad_nan": float("nan")}, out_path)
    assert out_path.read_text(encoding="utf-8") == original_content
    assert [p.name for p in out_path.parent.iterdir()] == ["report.json"]

    # os.replace failure preserves existing report and cleans up temp file
    def fail_replace(_src: Any, _dst: Any) -> None:
        raise OSError("simulated replace error")

    monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises(ReportError, match="Failed to write report"):
        write_report_atomic({"schema_version": "1.0", "records": [1]}, out_path)
    assert out_path.read_text(encoding="utf-8") == original_content
    assert [p.name for p in out_path.parent.iterdir()] == ["report.json"]
    assert json.loads(original_content) == {"schema_version": "1.0", "records": []}

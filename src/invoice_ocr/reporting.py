"""Auditable, atomic JSON report generation and regeneration from SQLite."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from invoice_ocr import __version__
from invoice_ocr.errors import ReportError
from invoice_ocr.models import PersistenceDisposition
from invoice_ocr.pipeline import summarize_scan_results
from invoice_ocr.repository import RunMetadata, SQLiteInvoiceRepository
from invoice_ocr.serialization import JsonValue, to_json_value

REPORT_SCHEMA_VERSION: str = "1.0"


def validate_report_destination(
    output_path: Path,
    *,
    db_path: Path | None = None,
    input_dir: Path | None = None,
) -> None:
    """Validate that ``output_path`` is safe to write without overwriting inputs or DB files."""
    if output_path.is_symlink():
        raise ReportError(f"Report destination must not be a symlink: {output_path}")
    if output_path.exists() and output_path.is_dir():
        raise ReportError(f"Report destination is an existing directory: {output_path}")

    resolved_out = output_path.resolve()
    if db_path is not None:
        resolved_db = db_path.resolve()
        protected_db_paths = {
            resolved_db,
            Path(f"{resolved_db}-wal"),
            Path(f"{resolved_db}-shm"),
        }
        if resolved_out in protected_db_paths:
            raise ReportError(
                f"Report destination '{output_path}' collides with database path '{db_path}'"
            )

    if input_dir is not None and input_dir.exists():
        resolved_input = input_dir.resolve()
        try:
            resolved_out.relative_to(resolved_input)
        except ValueError:
            pass
        else:
            raise ReportError(
                f"Report destination '{output_path}' must not be inside "
                f"input directory '{input_dir}'"
            )


def build_run_report(
    repository: SQLiteInvoiceRepository,
    *,
    run_id: str | None = None,
) -> dict[str, JsonValue]:
    """Construct a versioned JSON-compatible report from persisted run results."""
    run: RunMetadata | None
    if run_id is None or run_id == "latest":
        run = repository.get_latest_completed_run()
        if run is None:
            raise ReportError("No completed import run found in database")
    else:
        run = repository.get_run(run_id)
        if run is None:
            raise ReportError(f"Import run '{run_id}' not found in database")

    results = repository.load_run_results(run.id)
    summary = summarize_scan_results(len(results), results)
    config_obj: JsonValue = json.loads(run.config_json)

    needs_review_refs: list[JsonValue] = [
        {
            "source_filename": r.source_filename,
            "source_path": r.source_path.as_posix(),
            "status": r.disposition.value,
            "review_reasons": to_json_value(r.review_reasons),
        }
        for r in results
        if r.disposition in (PersistenceDisposition.NEEDS_REVIEW, PersistenceDisposition.FAILED)
    ]

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "app_version": __version__,
        "run": {
            "id": run.id,
            "status": run.status.value,
            "started_at": run.started_at,
            "completed_at": run.finished_at,
            "input_root": run.input_root,
            "configuration": config_obj,
            "error_message": run.error_message,
        },
        "summary": to_json_value(summary),
        "needs_review": needs_review_refs,
        "records": [to_json_value(r) for r in results],
    }


def write_report_atomic(
    report: dict[str, JsonValue],
    output_path: Path,
    *,
    db_path: Path | None = None,
    input_dir: Path | None = None,
) -> None:
    """Serialize ``report`` as UTF-8 JSON and replace ``output_path`` atomically."""
    validate_report_destination(output_path, db_path=db_path, input_dir=input_dir)
    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        payload_str = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    except (OSError, TypeError, ValueError) as exc:
        raise ReportError(f"Failed to prepare report '{output_path}': {exc}") from exc

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output_path.parent,
            prefix=f".{output_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            tmp_file.write(payload_str)
            tmp_file.flush()
        os.replace(tmp_path, output_path)
        tmp_path = None
    except OSError as exc:
        raise ReportError(f"Failed to write report '{output_path}': {exc}") from exc
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)

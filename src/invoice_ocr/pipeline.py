"""Resilient, fault-isolated import orchestration pipeline."""

from __future__ import annotations

import contextlib
import logging
import time
import uuid
from dataclasses import dataclass

from invoice_ocr.contracts import OCREngine
from invoice_ocr.database import utc_now_iso
from invoice_ocr.discovery import discover_images
from invoice_ocr.errors import (
    DatabaseError,
    ImageValidationError,
    SourceReadError,
)
from invoice_ocr.extraction import extract_fields
from invoice_ocr.imaging import PreprocessingConfig, load_image
from invoice_ocr.models import (
    ImportConfig,
    ImportSummary,
    OCRAttempt,
    OCRConfig,
    OCROutcome,
    PersistenceDisposition,
    ReviewReason,
    ReviewReasonCode,
    RunStatus,
    ScanResult,
    ValidationStatus,
)
from invoice_ocr.normalization import normalize_extracted_fields
from invoice_ocr.repository import SQLiteInvoiceRepository
from invoice_ocr.serialization import dumps_json
from invoice_ocr.validation import validate_invoice

_DEFAULT_LOGGER = logging.getLogger("invoice_ocr.pipeline")


@dataclass(frozen=True)
class ImportPipelineResult:
    """Completed import run identifier, summary, and committed scan results."""

    run_id: str
    summary: ImportSummary
    results: tuple[ScanResult, ...]


def _sanitize_log_value(value: str) -> str:
    return value.replace("\r", "\\r").replace("\n", "\\n")


def summarize_scan_results(
    discovered_count: int,
    results: tuple[ScanResult, ...],
) -> ImportSummary:
    """Compute mutually exclusive summary counters from committed scan results."""
    counts = {
        PersistenceDisposition.INSERTED: 0,
        PersistenceDisposition.DUPLICATE: 0,
        PersistenceDisposition.ALREADY_IMPORTED: 0,
        PersistenceDisposition.NEEDS_REVIEW: 0,
        PersistenceDisposition.FAILED: 0,
    }
    for res in results:
        counts[res.disposition] += 1

    return ImportSummary(
        discovered=discovered_count,
        inserted=counts[PersistenceDisposition.INSERTED],
        duplicate=counts[PersistenceDisposition.DUPLICATE],
        already_imported=counts[PersistenceDisposition.ALREADY_IMPORTED],
        needs_review=counts[PersistenceDisposition.NEEDS_REVIEW],
        failed=counts[PersistenceDisposition.FAILED],
    )


def run_import(
    config: ImportConfig,
    *,
    ocr_engine: OCREngine,
    repository: SQLiteInvoiceRepository,
    logger: logging.Logger | None = None,
    preprocessing: PreprocessingConfig | None = None,
    max_ocr_attempts: int = 1,
) -> ImportPipelineResult:
    """Execute a full fault-isolated invoice import run."""
    if max_ocr_attempts < 1:
        raise ValueError("max_ocr_attempts must be >= 1")

    log = logger or _DEFAULT_LOGGER

    # 1. Global preflight before creating an import_runs row.
    preflight_fn = getattr(ocr_engine, "preflight", None)
    if callable(preflight_fn):
        preflight_fn(config.ocr_language)

    discovered = discover_images(config.input_dir, recursive=config.recursive)
    run_id = uuid.uuid4().hex[:16]
    started_at = utc_now_iso()
    repository.start_run(
        run_id,
        started_at,
        config.input_dir.as_posix(),
        dumps_json(config, indent=None),
    )

    ocr_cfg = OCRConfig(
        language=config.ocr_language,
        psm=config.ocr_psm,
        timeout_seconds=config.ocr_timeout_seconds,
    )

    try:
        for item in discovered:
            file_start = time.monotonic()
            rel_path_str = item.relative_path.as_posix()
            safe_name = _sanitize_log_value(item.filename)

            # Stage: image_loading
            try:
                image = load_image(
                    item.absolute_path,
                    relative_path=item.relative_path,
                    preprocessing=preprocessing,
                )
            except (SourceReadError, ImageValidationError) as exc:
                reason = ReviewReason(
                    code=exc.reason_code,
                    field=None,
                    message=str(exc),
                    evidence=item.filename,
                )
                repository.record_non_inserted_result(
                    run_id,
                    None,
                    rel_path_str,
                    item.filename,
                    PersistenceDisposition.FAILED,
                    "null",
                    dumps_json([reason], indent=None),
                    validation_status=ValidationStatus.NOT_EVALUATED,
                    error_message=str(exc),
                )
                elapsed_ms = int((time.monotonic() - file_start) * 1000)
                log.warning(
                    "run_id=%s file=%s stage=image_loading outcome=failed reason=%s elapsed_ms=%d",
                    run_id,
                    safe_name,
                    exc.reason_code.value,
                    elapsed_ms,
                )
                continue

            # Stage: source_registration (Transaction A)
            canonical_path = str(item.absolute_path.resolve())
            scan_id = repository.upsert_source_scan(
                canonical_path,
                image.sha256,
                utc_now_iso(),
            )

            # Stage: ocr + ocr_persistence (Transaction B)
            last_attempt: OCRAttempt | None = None
            for attempt_no in range(1, max_ocr_attempts + 1):
                recognize_fn = ocr_engine.recognize
                # Pass attempt_no if the engine supports it; otherwise default to 1.
                try:
                    attempt = recognize_fn(image, ocr_cfg, attempt_no=attempt_no)  # type: ignore[call-arg]
                except TypeError:
                    attempt = recognize_fn(image, ocr_cfg)
                repository.record_ocr_attempt(
                    run_id,
                    scan_id,
                    item.filename,
                    rel_path_str,
                    attempt,
                )
                last_attempt = attempt
                if attempt.outcome == OCROutcome.SUCCESS:
                    break

            assert last_attempt is not None
            if last_attempt.outcome != OCROutcome.SUCCESS:
                reason_code = (
                    ReviewReasonCode.OCR_TIMEOUT
                    if last_attempt.outcome == OCROutcome.TIMEOUT
                    else ReviewReasonCode.OCR_FAILED
                )
                reason = ReviewReason(
                    code=reason_code,
                    field=None,
                    message=last_attempt.error or f"OCR {last_attempt.outcome.value}",
                    evidence=item.filename,
                )
                repository.record_non_inserted_result(
                    run_id,
                    scan_id,
                    rel_path_str,
                    item.filename,
                    PersistenceDisposition.FAILED,
                    "null",
                    dumps_json([reason], indent=None),
                    validation_status=ValidationStatus.NOT_EVALUATED,
                    error_message=last_attempt.error,
                )
                elapsed_ms = int((time.monotonic() - file_start) * 1000)
                log.warning(
                    "run_id=%s file=%s stage=ocr outcome=failed reason=%s elapsed_ms=%d",
                    run_id,
                    safe_name,
                    reason_code.value,
                    elapsed_ms,
                )
                continue

            # Stage: extraction -> normalization -> validation (pure)
            extracted = extract_fields(last_attempt.raw_text or "")
            normalized, norm_reasons = normalize_extracted_fields(
                extracted,
                date_order=config.date_order,
            )
            validation = validate_invoice(normalized, norm_reasons)
            extracted_json = dumps_json(extracted, indent=None)
            normalized_json = dumps_json(normalized, indent=None)

            # Stage: financial_persistence (Transaction C)
            if (
                validation.status == ValidationStatus.VALID
                and validation.validated_invoice is not None
            ):
                outcome = repository.persist_validated_invoice(
                    run_id,
                    scan_id,
                    rel_path_str,
                    item.filename,
                    validation.validated_invoice,
                    extracted_json,
                    utc_now_iso(),
                    normalized_json=normalized_json,
                )
                elapsed_ms = int((time.monotonic() - file_start) * 1000)
                log.info(
                    "run_id=%s file=%s stage=financial_persistence outcome=%s "
                    "invoice_id=%s elapsed_ms=%d",
                    run_id,
                    safe_name,
                    outcome.disposition.value,
                    outcome.invoice_id,
                    elapsed_ms,
                )
            else:
                repository.record_non_inserted_result(
                    run_id,
                    scan_id,
                    rel_path_str,
                    item.filename,
                    PersistenceDisposition.NEEDS_REVIEW,
                    extracted_json,
                    dumps_json(list(validation.reasons), indent=None),
                    validation_status=validation.status,
                    normalized_json=normalized_json,
                )
                elapsed_ms = int((time.monotonic() - file_start) * 1000)
                log.info(
                    "run_id=%s file=%s stage=validation outcome=needs_review "
                    "reasons=%s elapsed_ms=%d",
                    run_id,
                    safe_name,
                    ",".join(r.code.value for r in validation.reasons),
                    elapsed_ms,
                )

        repository.finish_run(run_id, utc_now_iso(), RunStatus.COMPLETED)
    except KeyboardInterrupt:
        with contextlib.suppress(DatabaseError):
            repository.finish_run(
                run_id,
                utc_now_iso(),
                RunStatus.INTERRUPTED,
                error_message="Interrupted by user",
            )
        raise
    except DatabaseError as exc:
        with contextlib.suppress(DatabaseError):
            repository.finish_run(
                run_id,
                utc_now_iso(),
                RunStatus.FAILED,
                error_message=str(exc),
            )
        raise
    except Exception as exc:
        with contextlib.suppress(DatabaseError):
            repository.finish_run(
                run_id,
                utc_now_iso(),
                RunStatus.FAILED,
                error_message=f"Unexpected error: {exc}",
            )
        raise

    committed = repository.load_run_results(run_id)
    summary = summarize_scan_results(len(discovered), committed)
    return ImportPipelineResult(run_id=run_id, summary=summary, results=committed)

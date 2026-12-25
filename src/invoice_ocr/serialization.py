"""Explicit, deterministic JSON serialization for domain models."""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any

from invoice_ocr.models import (
    ExtractedFields,
    ImportConfig,
    ImportSummary,
    NormalizedInvoice,
    OCRAttempt,
    OCRConfig,
    RawFieldCandidate,
    ReviewReason,
    ScanResult,
    ValidatedInvoice,
    ValidationResult,
)

type JsonPrimitive = str | int | float | bool | None
type JsonValue = JsonPrimitive | list[JsonValue] | dict[str, JsonValue]


def to_json_value(value: object) -> JsonValue:
    """Convert supported domain objects and primitives to JSON-serializable values.

    Raises ``TypeError`` for unsupported types instead of using a blanket
    ``default=str`` fallback, and never converts ``Decimal`` to ``float``.
    """
    if value is None or isinstance(value, (bool, str, int)):
        return value
    if isinstance(value, float):
        raise TypeError("Floating-point values are not permitted in financial domain serialization")
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Enum):
        return str(value.value)
    if isinstance(value, Path):
        return value.as_posix()

    if isinstance(value, RawFieldCandidate):
        # Confidence is an OCR heuristic (not money); represent as exact int/float or null.
        conf: JsonPrimitive = value.confidence
        return {
            "label": value.label,
            "value": value.value,
            "line_number": value.line_number,
            "confidence": conf,
        }

    if isinstance(value, OCRConfig):
        return {
            "language": value.language,
            "psm": value.psm,
            "timeout_seconds": value.timeout_seconds,
            "extra_args": [arg for arg in value.extra_args],
        }

    if isinstance(value, OCRAttempt):
        return {
            "attempt_no": value.attempt_no,
            "outcome": value.outcome.value,
            "raw_text": value.raw_text,
            "engine": value.engine,
            "engine_version": value.engine_version,
            "config": to_json_value(value.config),
            "error": value.error,
            "mean_confidence": value.mean_confidence,
            "duration_ms": value.duration_ms,
        }

    if isinstance(value, ExtractedFields):
        return {
            "invoice_number": [to_json_value(c) for c in value.invoice_number],
            "vendor": [to_json_value(c) for c in value.vendor],
            "invoice_date": [to_json_value(c) for c in value.invoice_date],
            "currency": [to_json_value(c) for c in value.currency],
            "subtotal": [to_json_value(c) for c in value.subtotal],
            "tax": [to_json_value(c) for c in value.tax],
            "total": [to_json_value(c) for c in value.total],
        }

    if isinstance(value, NormalizedInvoice):
        return {
            "invoice_number": value.invoice_number,
            "invoice_number_key": value.invoice_number_key,
            "vendor": value.vendor,
            "vendor_key": value.vendor_key,
            "invoice_date": to_json_value(value.invoice_date),
            "currency": value.currency,
            "subtotal_paise": value.subtotal_paise,
            "tax_paise": value.tax_paise,
            "total_paise": value.total_paise,
        }

    if isinstance(value, ValidatedInvoice):
        return {
            "invoice_number": value.invoice_number,
            "invoice_number_key": value.invoice_number_key,
            "vendor": value.vendor,
            "vendor_key": value.vendor_key,
            "invoice_date": to_json_value(value.invoice_date),
            "currency": value.currency,
            "subtotal_paise": value.subtotal_paise,
            "tax_paise": value.tax_paise,
            "total_paise": value.total_paise,
        }

    if isinstance(value, ReviewReason):
        return {
            "code": value.code.value,
            "field": value.field.value if value.field is not None else None,
            "message": value.message,
            "evidence": value.evidence,
        }

    if isinstance(value, ValidationResult):
        return {
            "status": value.status.value,
            "normalized": to_json_value(value.normalized),
            "validated_invoice": to_json_value(value.validated_invoice),
            "reasons": [to_json_value(r) for r in value.reasons],
        }

    if isinstance(value, ScanResult):
        return {
            "source_filename": value.source_filename,
            "source_path": to_json_value(value.source_path),
            "sha256": value.sha256,
            "scan_id": value.scan_id,
            "invoice_id": value.invoice_id,
            "status": value.disposition.value,
            "validation": value.validation_status.value,
            "attempts": [to_json_value(a) for a in value.attempts],
            "raw_fields": to_json_value(value.extracted_fields),
            "normalized_fields": to_json_value(value.normalized_fields),
            "review_reasons": [to_json_value(r) for r in value.review_reasons],
            "error": value.error,
        }

    if isinstance(value, ImportSummary):
        return {
            "discovered": value.discovered,
            "processed": value.processed,
            "inserted": value.inserted,
            "duplicate": value.duplicate,
            "already_imported": value.already_imported,
            "needs_review": value.needs_review,
            "failed": value.failed,
        }

    if isinstance(value, ImportConfig):
        return {
            "input_dir": to_json_value(value.input_dir),
            "db_path": to_json_value(value.db_path),
            "report_path": to_json_value(value.report_path),
            "ocr_language": value.ocr_language,
            "ocr_timeout_seconds": value.ocr_timeout_seconds,
            "ocr_psm": value.ocr_psm,
            "date_order": value.date_order.value,
            "recursive": value.recursive,
            "tesseract_cmd": value.tesseract_cmd,
            "strict_exit": value.strict_exit,
        }

    if isinstance(value, (list, tuple)):
        return [to_json_value(item) for item in value]

    if isinstance(value, dict):
        result: dict[str, JsonValue] = {}
        for k, v in value.items():
            if not isinstance(k, str):
                raise TypeError(f"JSON object keys must be strings, got {type(k)}")
            result[k] = to_json_value(v)
        return result

    raise TypeError(f"Unsupported type for domain JSON serialization: {type(value).__name__}")


def dumps_json(value: object, *, indent: int | None = 2) -> str:
    """Serialize a supported domain object to a deterministic UTF-8 JSON string."""
    payload = to_json_value(value)
    return json.dumps(payload, indent=indent, ensure_ascii=False, sort_keys=False)


class DomainJSONSerializer:
    """Default implementation of the ``ReportSerializer`` protocol."""

    def serialize(self, value: object) -> Any:
        """Convert a domain object into JSON-compatible primitives."""
        return to_json_value(value)

    def dumps(self, value: object) -> str:
        """Serialize a domain object to a deterministic JSON string."""
        return dumps_json(value)

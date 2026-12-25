"""Pure domain models, status enums, and invariants for invoice processing."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path

from invoice_ocr.config import (
    DEFAULT_OCR_LANGUAGE,
    DEFAULT_OCR_TIMEOUT_SECONDS,
)

MAX_AMOUNT_PAISE: int = 10**15
SUPPORTED_CURRENCY: str = "INR"


class OCROutcome(StrEnum):
    """Outcome of a single OCR execution attempt."""

    SUCCESS = "success"
    FAILED = "failed"
    TIMEOUT = "timeout"


class ValidationStatus(StrEnum):
    """Business validation outcome for extracted/normalized invoice data."""

    VALID = "valid"
    INVALID = "invalid"
    NOT_EVALUATED = "not_evaluated"


class PersistenceDisposition(StrEnum):
    """Terminal persistence disposition for a source scan in an import run."""

    INSERTED = "inserted"
    DUPLICATE = "duplicate"
    ALREADY_IMPORTED = "already_imported"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"


class RunStatus(StrEnum):
    """Lifecycle status of an import run."""

    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


class DateOrderPolicy(StrEnum):
    """Policy for interpreting slash-formatted dates."""

    DMY = "DMY"
    MDY = "MDY"
    STRICT = "strict"


class InvoiceField(StrEnum):
    """Canonical required invoice fields."""

    INVOICE_NUMBER = "invoice_number"
    VENDOR = "vendor"
    INVOICE_DATE = "invoice_date"
    CURRENCY = "currency"
    SUBTOTAL = "subtotal"
    TAX = "tax"
    TOTAL = "total"


class ReviewReasonCode(StrEnum):
    """Machine-readable reason codes for review and failure reporting."""

    MISSING_FIELD = "MISSING_FIELD"
    AMBIGUOUS_FIELD = "AMBIGUOUS_FIELD"
    CONFLICTING_FIELD_CANDIDATES = "CONFLICTING_FIELD_CANDIDATES"
    INVALID_IDENTIFIER = "INVALID_IDENTIFIER"
    INVALID_DATE = "INVALID_DATE"
    AMBIGUOUS_DATE = "AMBIGUOUS_DATE"
    UNSUPPORTED_CURRENCY = "UNSUPPORTED_CURRENCY"
    INVALID_AMOUNT = "INVALID_AMOUNT"
    AMBIGUOUS_AMOUNT = "AMBIGUOUS_AMOUNT"
    NEGATIVE_AMOUNT = "NEGATIVE_AMOUNT"
    EXCESSIVE_PRECISION = "EXCESSIVE_PRECISION"
    AMOUNT_OUT_OF_RANGE = "AMOUNT_OUT_OF_RANGE"
    TOTAL_MISMATCH = "TOTAL_MISMATCH"
    LOW_CONFIDENCE = "LOW_CONFIDENCE"
    DUPLICATE_CONFLICT = "DUPLICATE_CONFLICT"
    OCR_FAILED = "OCR_FAILED"
    OCR_TIMEOUT = "OCR_TIMEOUT"
    IMAGE_INVALID = "IMAGE_INVALID"
    FILE_READ_FAILED = "FILE_READ_FAILED"
    STORAGE_FAILED = "STORAGE_FAILED"


def _validate_paise_value(value: int, field_name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field_name} must be an integer number of paise, got {type(value)}")
    if value < 0 or value > MAX_AMOUNT_PAISE:
        raise ValueError(f"{field_name} must be between 0 and {MAX_AMOUNT_PAISE}, got {value}")


def _validate_calendar_date(value: date, field_name: str) -> None:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise TypeError(f"{field_name} must be datetime.date, got {type(value)}")


@dataclass(frozen=True)
class RawFieldCandidate:
    """Single extracted field candidate prior to normalization."""

    label: str
    value: str
    line_number: int
    confidence: float | None = None

    def __post_init__(self) -> None:
        if not self.label.strip():
            raise ValueError("RawFieldCandidate.label must not be empty")
        if self.line_number < 1:
            raise ValueError("RawFieldCandidate.line_number must be >= 1")
        if self.confidence is not None:
            if isinstance(self.confidence, bool) or not isinstance(self.confidence, (int, float)):
                raise TypeError("RawFieldCandidate.confidence must be numeric or None")
            if not math.isfinite(self.confidence) or self.confidence < 0.0:
                raise ValueError("RawFieldCandidate.confidence must be finite and >= 0")


@dataclass(frozen=True)
class OCRConfig:
    """Configuration for a single OCR execution attempt."""

    language: str = DEFAULT_OCR_LANGUAGE
    psm: int = 6
    timeout_seconds: float = DEFAULT_OCR_TIMEOUT_SECONDS
    extra_args: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.language.strip():
            raise ValueError("OCRConfig.language must not be empty")
        if self.psm < 0:
            raise ValueError("OCRConfig.psm must be >= 0")
        if self.timeout_seconds <= 0:
            raise ValueError("OCRConfig.timeout_seconds must be > 0")


@dataclass(frozen=True)
class ImageInput:
    """Bounded, decoded image payload passed to an OCR engine."""

    source_path: Path
    source_filename: str
    sha256: str
    width: int
    height: int
    image_format: str
    data: bytes
    preprocessing: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.source_filename.strip():
            raise ValueError("ImageInput.source_filename must not be empty")
        if not self.sha256.strip():
            raise ValueError("ImageInput.sha256 must not be empty")
        if self.width <= 0 or self.height <= 0:
            raise ValueError("ImageInput dimensions must be positive")
        if not self.data:
            raise ValueError("ImageInput.data must not be empty")


@dataclass(frozen=True)
class OCRAttempt:
    """Result of one OCR execution attempt."""

    attempt_no: int
    outcome: OCROutcome
    raw_text: str | None
    engine: str
    config: OCRConfig
    engine_version: str | None = None
    error: str | None = None
    mean_confidence: float | None = None
    duration_ms: int | None = None
    preprocessing: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.attempt_no < 1:
            raise ValueError("OCRAttempt.attempt_no must be >= 1")
        if not self.engine.strip():
            raise ValueError("OCRAttempt.engine must not be empty")
        if self.outcome == OCROutcome.SUCCESS:
            if self.raw_text is None:
                raise ValueError("Successful OCRAttempt must have non-None raw_text")
        else:
            if self.error is None or not self.error.strip():
                raise ValueError("Failed or timed-out OCRAttempt must include error details")
        if self.duration_ms is not None and self.duration_ms < 0:
            raise ValueError("OCRAttempt.duration_ms must be >= 0")


@dataclass(frozen=True)
class ExtractedFields:
    """Raw candidate collections for the seven required invoice fields."""

    invoice_number: tuple[RawFieldCandidate, ...] = ()
    vendor: tuple[RawFieldCandidate, ...] = ()
    invoice_date: tuple[RawFieldCandidate, ...] = ()
    currency: tuple[RawFieldCandidate, ...] = ()
    subtotal: tuple[RawFieldCandidate, ...] = ()
    tax: tuple[RawFieldCandidate, ...] = ()
    total: tuple[RawFieldCandidate, ...] = ()

    def candidates_for(self, field: InvoiceField) -> tuple[RawFieldCandidate, ...]:
        """Return all extracted candidates for ``field``."""
        mapping: dict[InvoiceField, tuple[RawFieldCandidate, ...]] = {
            InvoiceField.INVOICE_NUMBER: self.invoice_number,
            InvoiceField.VENDOR: self.vendor,
            InvoiceField.INVOICE_DATE: self.invoice_date,
            InvoiceField.CURRENCY: self.currency,
            InvoiceField.SUBTOTAL: self.subtotal,
            InvoiceField.TAX: self.tax,
            InvoiceField.TOTAL: self.total,
        }
        return mapping[field]


@dataclass(frozen=True)
class NormalizedInvoice:
    """Partially or fully normalized invoice candidate with nullable fields."""

    invoice_number: str | None = None
    invoice_number_key: str | None = None
    vendor: str | None = None
    vendor_key: str | None = None
    invoice_date: date | None = None
    currency: str | None = None
    subtotal_paise: int | None = None
    tax_paise: int | None = None
    total_paise: int | None = None

    def __post_init__(self) -> None:
        if self.invoice_date is not None:
            _validate_calendar_date(self.invoice_date, "NormalizedInvoice.invoice_date")
        if self.subtotal_paise is not None:
            _validate_paise_value(self.subtotal_paise, "NormalizedInvoice.subtotal_paise")
        if self.tax_paise is not None:
            _validate_paise_value(self.tax_paise, "NormalizedInvoice.tax_paise")
        if self.total_paise is not None:
            _validate_paise_value(self.total_paise, "NormalizedInvoice.total_paise")


@dataclass(frozen=True)
class ValidatedInvoice:
    """Strictly validated invoice payload eligible for persistence."""

    invoice_number: str
    invoice_number_key: str
    vendor: str
    vendor_key: str
    invoice_date: date
    currency: str
    subtotal_paise: int
    tax_paise: int
    total_paise: int

    def __post_init__(self) -> None:
        if not self.invoice_number.strip():
            raise ValueError("ValidatedInvoice.invoice_number must not be empty")
        if not self.invoice_number_key.strip():
            raise ValueError("ValidatedInvoice.invoice_number_key must not be empty")
        if not self.vendor.strip():
            raise ValueError("ValidatedInvoice.vendor must not be empty")
        if not self.vendor_key.strip():
            raise ValueError("ValidatedInvoice.vendor_key must not be empty")
        _validate_calendar_date(self.invoice_date, "ValidatedInvoice.invoice_date")
        if self.currency != SUPPORTED_CURRENCY:
            raise ValueError(
                f"ValidatedInvoice.currency must be {SUPPORTED_CURRENCY!r}, got {self.currency!r}"
            )
        _validate_paise_value(self.subtotal_paise, "ValidatedInvoice.subtotal_paise")
        _validate_paise_value(self.tax_paise, "ValidatedInvoice.tax_paise")
        _validate_paise_value(self.total_paise, "ValidatedInvoice.total_paise")
        if self.subtotal_paise + self.tax_paise != self.total_paise:
            raise ValueError(
                "ValidatedInvoice arithmetic invariant violated: "
                f"{self.subtotal_paise} + {self.tax_paise} != {self.total_paise}"
            )


@dataclass(frozen=True)
class ReviewReason:
    """Structured validation, duplicate, or processing issue."""

    code: ReviewReasonCode
    message: str
    field: InvoiceField | None = None
    evidence: str | None = None

    def __post_init__(self) -> None:
        if not self.message.strip():
            raise ValueError("ReviewReason.message must not be empty")


@dataclass(frozen=True)
class ValidationResult:
    """Outcome of business validation separated from persistence disposition."""

    status: ValidationStatus
    normalized: NormalizedInvoice
    validated_invoice: ValidatedInvoice | None = None
    reasons: tuple[ReviewReason, ...] = ()

    def __post_init__(self) -> None:
        if self.status == ValidationStatus.VALID:
            if self.validated_invoice is None:
                raise ValueError("VALID ValidationResult must include validated_invoice")
            if self.reasons:
                raise ValueError("VALID ValidationResult must not contain review reasons")
        else:
            if self.validated_invoice is not None:
                raise ValueError("Non-VALID ValidationResult must not include validated_invoice")
            if self.status == ValidationStatus.INVALID and not self.reasons:
                raise ValueError("INVALID ValidationResult must include at least one ReviewReason")


@dataclass(frozen=True)
class ScanResult:
    """Processing and persistence outcome for a single source image."""

    source_filename: str
    source_path: Path
    sha256: str | None = None
    attempts: tuple[OCRAttempt, ...] = ()
    extracted_fields: ExtractedFields | None = None
    normalized_fields: NormalizedInvoice | None = None
    validation_status: ValidationStatus = ValidationStatus.NOT_EVALUATED
    disposition: PersistenceDisposition = PersistenceDisposition.FAILED
    review_reasons: tuple[ReviewReason, ...] = ()
    scan_id: int | None = None
    invoice_id: int | None = None
    error: str | None = None

    def __post_init__(self) -> None:
        if not self.source_filename.strip():
            raise ValueError("ScanResult.source_filename must not be empty")
        accepted = {
            PersistenceDisposition.INSERTED,
            PersistenceDisposition.DUPLICATE,
            PersistenceDisposition.ALREADY_IMPORTED,
        }
        if self.disposition in accepted:
            if self.invoice_id is None:
                raise ValueError(
                    f"ScanResult with disposition {self.disposition.value} requires invoice_id"
                )
            if self.validation_status != ValidationStatus.VALID:
                raise ValueError(
                    f"ScanResult with disposition {self.disposition.value} "
                    "requires VALID validation_status"
                )
        else:
            if self.invoice_id is not None:
                raise ValueError(
                    f"ScanResult with disposition {self.disposition.value} "
                    "must have invoice_id=None"
                )


@dataclass(frozen=True)
class ImportSummary:
    """Aggregate, mutually exclusive counters for an import run."""

    discovered: int
    inserted: int
    duplicate: int
    already_imported: int
    needs_review: int
    failed: int

    def __post_init__(self) -> None:
        counts = (
            self.discovered,
            self.inserted,
            self.duplicate,
            self.already_imported,
            self.needs_review,
            self.failed,
        )
        if any(c < 0 for c in counts):
            raise ValueError("ImportSummary counters must be non-negative")
        if self.discovered != self.processed:
            raise ValueError(
                f"ImportSummary invariant violated: discovered ({self.discovered}) != "
                f"sum of terminal dispositions ({self.processed})"
            )

    @property
    def processed(self) -> int:
        """Total count across all mutually exclusive terminal dispositions."""
        return (
            self.inserted + self.duplicate + self.already_imported + self.needs_review + self.failed
        )


@dataclass(frozen=True)
class ImportConfig:
    """Typed runtime configuration for an invoice import run."""

    input_dir: Path
    db_path: Path
    report_path: Path
    ocr_language: str = DEFAULT_OCR_LANGUAGE
    ocr_timeout_seconds: float = DEFAULT_OCR_TIMEOUT_SECONDS
    ocr_psm: int = 6
    date_order: DateOrderPolicy = DateOrderPolicy.DMY
    recursive: bool = False
    tesseract_cmd: str | None = None
    strict_exit: bool = False

    def __post_init__(self) -> None:
        if not self.ocr_language.strip():
            raise ValueError("ImportConfig.ocr_language must not be empty")
        if self.ocr_timeout_seconds <= 0:
            raise ValueError("ImportConfig.ocr_timeout_seconds must be > 0")
        if self.ocr_psm < 0:
            raise ValueError("ImportConfig.ocr_psm must be >= 0")

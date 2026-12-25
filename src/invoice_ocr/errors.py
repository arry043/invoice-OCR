"""Typed error hierarchy separating preflight failures from per-file failures."""

from __future__ import annotations

from invoice_ocr.models import ReviewReasonCode


class InvoiceOCRError(Exception):
    """Base exception for expected operational errors in invoice_ocr."""


class PreflightError(InvoiceOCRError):
    """Global preflight failure that prevents running an import."""


class InvalidInputDirectoryError(PreflightError):
    """Raised when the configured input directory is missing, symlinked, or not a directory."""


class NoSupportedImagesError(PreflightError):
    """Raised when no supported image files are discovered in the input directory."""


class TesseractNotFoundError(PreflightError):
    """Raised when the Tesseract executable cannot be found or executed."""


class TesseractLanguageMissingError(PreflightError):
    """Raised when the configured Tesseract OCR language data is unavailable."""


class FileProcessingError(InvoiceOCRError):
    """Per-file operational failure isolated to a single source image."""

    def __init__(self, message: str, *, reason_code: ReviewReasonCode) -> None:
        super().__init__(message)
        self.reason_code = reason_code


class SourceReadError(FileProcessingError):
    """Raised when a discovered source file cannot be opened or read."""

    def __init__(self, message: str) -> None:
        super().__init__(message, reason_code=ReviewReasonCode.FILE_READ_FAILED)


class ImageValidationError(FileProcessingError):
    """Raised when a source file fails image format, size, pixel, or frame checks."""

    def __init__(self, message: str) -> None:
        super().__init__(message, reason_code=ReviewReasonCode.IMAGE_INVALID)


class OCRExecutionError(FileProcessingError):
    """Raised when OCR fails for a single image."""

    def __init__(self, message: str) -> None:
        super().__init__(message, reason_code=ReviewReasonCode.OCR_FAILED)


class OCRTimeoutError(FileProcessingError):
    """Raised when OCR exceeds the configured timeout for a single image."""

    def __init__(self, message: str) -> None:
        super().__init__(message, reason_code=ReviewReasonCode.OCR_TIMEOUT)


class DatabaseError(PreflightError):
    """Raised when database initialization, connection, or query execution fails."""


class MigrationError(DatabaseError):
    """Raised when schema migration discovery, checksum, or execution fails."""


class ReportError(InvoiceOCRError):
    """Raised when report generation or atomic report publication fails."""

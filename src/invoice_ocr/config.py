"""Runtime configuration constants and defaults for invoice_ocr."""

from __future__ import annotations

MIN_PYTHON_VERSION: tuple[int, int] = (3, 12)
MIN_SQLITE_VERSION: tuple[int, int, int] = (3, 37, 0)
DEFAULT_OCR_LANGUAGE: str = "eng"
DEFAULT_OCR_TIMEOUT_SECONDS: float = 30.0
DEFAULT_DATE_ORDER: str = "DMY"
SUPPORTED_DATE_ORDERS: tuple[str, ...] = ("DMY", "MDY", "strict")
DEFAULT_MAX_IMAGE_BYTES: int = 25 * 1024 * 1024
DEFAULT_MAX_IMAGE_PIXELS: int = 25_000_000
DEFAULT_SUBPROCESS_TIMEOUT_SECONDS: float = 10.0

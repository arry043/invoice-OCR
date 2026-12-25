"""Production Tesseract OCR adapter implementing the OCREngine protocol."""

from __future__ import annotations

import io
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytesseract
from PIL import Image

from invoice_ocr.config import DEFAULT_SUBPROCESS_TIMEOUT_SECONDS
from invoice_ocr.errors import TesseractLanguageMissingError, TesseractNotFoundError
from invoice_ocr.models import ImageInput, OCRAttempt, OCRConfig, OCROutcome

_LANG_PATTERN = re.compile(r"^[A-Za-z0-9_+]+$")


def _validate_ocr_config(config: OCRConfig) -> None:
    if not _LANG_PATTERN.match(config.language):
        raise ValueError(f"Invalid OCR language identifier: {config.language!r}")
    for arg in config.extra_args:
        if any(ch in arg for ch in (";", "|", "&", "`", "$", "\n", "\r")):
            raise ValueError(f"Unsafe character in OCR extra argument: {arg!r}")


class TesseractOCREngine:
    """Local Tesseract OCR adapter using pytesseract without shell execution."""

    def __init__(
        self,
        *,
        tesseract_cmd: str | None = None,
        ocr_callable: Callable[..., str] | None = None,
        subprocess_runner: Callable[[list[str], float], subprocess.CompletedProcess[str]]
        | None = None,
    ) -> None:
        self._tesseract_cmd = tesseract_cmd
        self._ocr_callable = ocr_callable or pytesseract.image_to_string
        self._subprocess_runner = subprocess_runner or self._default_run_subprocess
        self._cached_version: str | None = None

    @staticmethod
    def _default_run_subprocess(
        args: list[str],
        timeout: float,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def _resolve_executable(self) -> str:
        cmd = self._tesseract_cmd or "tesseract"
        if self._tesseract_cmd is not None and (
            "/" in self._tesseract_cmd
            or "\\" in self._tesseract_cmd
            or Path(self._tesseract_cmd).is_absolute()
        ):
            path = Path(self._tesseract_cmd)
            if path.is_file():
                return str(path)
            raise TesseractNotFoundError(
                f"Configured Tesseract executable not found: {self._tesseract_cmd}"
            )
        resolved = shutil.which(cmd)
        if resolved is None:
            raise TesseractNotFoundError(
                f"Tesseract executable '{cmd}' not found on PATH. Install Tesseract OCR and retry."
            )
        return resolved

    def get_version(self) -> str:
        """Return the installed Tesseract version string."""
        if self._cached_version is not None:
            return self._cached_version
        exe = self._resolve_executable()
        try:
            proc = self._subprocess_runner([exe, "--version"], DEFAULT_SUBPROCESS_TIMEOUT_SECONDS)
        except (OSError, subprocess.SubprocessError) as exc:
            raise TesseractNotFoundError(f"Failed to execute Tesseract: {exc}") from exc
        if proc.returncode != 0:
            raise TesseractNotFoundError(f"Tesseract --version exited with code {proc.returncode}")
        lines = (proc.stdout or proc.stderr).strip().splitlines()
        version = lines[0].strip() if lines else "unknown"
        self._cached_version = version
        return version

    def preflight(self, language: str) -> str:
        """Verify Tesseract executable and required language data before batch processing."""
        version = self.get_version()
        exe = self._resolve_executable()
        try:
            proc = self._subprocess_runner(
                [exe, "--list-langs"],
                DEFAULT_SUBPROCESS_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise TesseractNotFoundError(f"Failed to list Tesseract languages: {exc}") from exc
        if proc.returncode != 0:
            raise TesseractLanguageMissingError(
                f"Unable to query Tesseract languages (exit code {proc.returncode})"
            )
        raw_lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        available = {line for line in raw_lines if not line.lower().startswith("list of available")}
        required = [part.strip() for part in language.split("+") if part.strip()]
        missing = [lang for lang in required if lang not in available]
        if missing:
            raise TesseractLanguageMissingError(
                f"Missing Tesseract language data: {', '.join(missing)}"
            )
        return version

    def recognize(
        self,
        image: ImageInput,
        config: OCRConfig,
        *,
        attempt_no: int = 1,
    ) -> OCRAttempt:
        """Execute Tesseract OCR on ``image`` and return an ``OCRAttempt``."""
        _validate_ocr_config(config)

        # Resolve version if available without failing if a custom callable is mocked in tests.
        engine_version: str | None = self._cached_version
        if engine_version is None and self._ocr_callable is pytesseract.image_to_string:
            engine_version = self.get_version()

        psm_flag = f"--psm {config.psm}"
        extra = " ".join(config.extra_args)
        tess_config = f"{psm_flag} {extra}".strip()

        start = time.monotonic()
        prev_cmd: str | None = None
        if self._tesseract_cmd is not None and self._ocr_callable is pytesseract.image_to_string:
            prev_cmd = pytesseract.pytesseract.tesseract_cmd
            pytesseract.pytesseract.tesseract_cmd = self._tesseract_cmd
        try:
            with Image.open(io.BytesIO(image.data)) as pil_image:
                pil_image.load()
                raw_text = self._ocr_callable(
                    pil_image,
                    lang=config.language,
                    config=tess_config,
                    timeout=config.timeout_seconds,
                )
            elapsed_ms = int((time.monotonic() - start) * 1000)
            return OCRAttempt(
                attempt_no=attempt_no,
                outcome=OCROutcome.SUCCESS,
                raw_text=raw_text,
                engine="tesseract",
                engine_version=engine_version,
                config=config,
                duration_ms=elapsed_ms,
                preprocessing=image.preprocessing,
            )
        except pytesseract.TesseractNotFoundError as exc:
            raise TesseractNotFoundError(f"Tesseract executable not found: {exc}") from exc
        except RuntimeError as exc:
            elapsed_ms = int((time.monotonic() - start) * 1000)
            msg = str(exc)
            if "timeout" in msg.lower():
                return OCRAttempt(
                    attempt_no=attempt_no,
                    outcome=OCROutcome.TIMEOUT,
                    raw_text=None,
                    engine="tesseract",
                    engine_version=engine_version,
                    config=config,
                    error=f"OCR timed out after {config.timeout_seconds}s: {msg}",
                    duration_ms=elapsed_ms,
                    preprocessing=image.preprocessing,
                )
            return OCRAttempt(
                attempt_no=attempt_no,
                outcome=OCROutcome.FAILED,
                raw_text=None,
                engine="tesseract",
                engine_version=engine_version,
                config=config,
                error=f"OCR execution failed: {msg}",
                duration_ms=elapsed_ms,
                preprocessing=image.preprocessing,
            )
        except pytesseract.TesseractError as exc:
            elapsed_ms = int((time.monotonic() - start) * 1000)
            return OCRAttempt(
                attempt_no=attempt_no,
                outcome=OCROutcome.FAILED,
                raw_text=None,
                engine="tesseract",
                engine_version=engine_version,
                config=config,
                error=f"Tesseract error: {exc}",
                duration_ms=elapsed_ms,
                preprocessing=image.preprocessing,
            )
        finally:
            if prev_cmd is not None:
                pytesseract.pytesseract.tesseract_cmd = prev_cmd

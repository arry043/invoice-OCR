"""Unit tests for the Tesseract OCR adapter and fake OCR compatibility."""

from __future__ import annotations

import io
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytesseract
import pytest
from PIL import Image

from invoice_ocr.contracts import OCREngine
from invoice_ocr.errors import TesseractLanguageMissingError, TesseractNotFoundError
from invoice_ocr.models import ImageInput, OCRConfig, OCROutcome
from invoice_ocr.ocr import TesseractOCREngine


def _sample_image_input() -> ImageInput:
    buf = io.BytesIO()
    Image.new("L", (20, 20), color=255).save(buf, format="PNG")
    return ImageInput(
        source_path=Path("sample.png"),
        source_filename="sample.png",
        sha256="deadbeef",
        width=20,
        height=20,
        image_format="PNG",
        data=buf.getvalue(),
        preprocessing=("exif_transpose", "grayscale"),
    )


def test_tesseract_adapter_preserves_raw_text_and_propagates_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shutil, "which", lambda _cmd: "/usr/bin/tesseract")
    captured: dict[str, Any] = {}

    def fake_ocr(_img: Image.Image, **kwargs: Any) -> str:
        captured.update(kwargs)
        return "  Invoice: TNM-101  \nTotal: 1,416.59\n"

    def fake_subproc(args: list[str], _t: float) -> subprocess.CompletedProcess[str]:
        if "--version" in args:
            return subprocess.CompletedProcess(args, 0, stdout="tesseract 5.5.6\n", stderr="")
        return subprocess.CompletedProcess(args, 0, stdout="eng\n", stderr="")

    engine = TesseractOCREngine(ocr_callable=fake_ocr, subprocess_runner=fake_subproc)
    assert isinstance(engine, OCREngine)
    version = engine.preflight("eng")
    assert version == "tesseract 5.5.6"

    cfg = OCRConfig(language="eng", psm=4, timeout_seconds=12.5)
    attempt = engine.recognize(_sample_image_input(), cfg)

    assert attempt.outcome == OCROutcome.SUCCESS
    # Exact raw text preserved without stripping or lowercasing
    assert attempt.raw_text == "  Invoice: TNM-101  \nTotal: 1,416.59\n"
    assert attempt.engine == "tesseract"
    assert attempt.engine_version == "tesseract 5.5.6"
    assert attempt.preprocessing == ("exif_transpose", "grayscale")
    assert captured["lang"] == "eng"
    assert captured["config"] == "--psm 4"
    assert captured["timeout"] == 12.5


def test_tesseract_adapter_preserves_successful_empty_text() -> None:
    engine = TesseractOCREngine(ocr_callable=lambda _img, **_kw: "")
    attempt = engine.recognize(_sample_image_input(), OCRConfig())
    assert attempt.outcome == OCROutcome.SUCCESS
    assert attempt.raw_text == ""
    assert attempt.error is None


def test_tesseract_adapter_maps_timeout_and_execution_errors() -> None:
    def raise_timeout(_img: Image.Image, **_kw: Any) -> str:
        raise RuntimeError("Tesseract process timeout")

    engine_timeout = TesseractOCREngine(ocr_callable=raise_timeout)
    res_timeout = engine_timeout.recognize(_sample_image_input(), OCRConfig(timeout_seconds=5.0))
    assert res_timeout.outcome == OCROutcome.TIMEOUT
    assert res_timeout.raw_text is None
    assert res_timeout.error is not None and "5.0s" in res_timeout.error

    def raise_tess_err(_img: Image.Image, **_kw: Any) -> str:
        raise pytesseract.TesseractError(1, "bad image")

    engine_err = TesseractOCREngine(ocr_callable=raise_tess_err)
    res_err = engine_err.recognize(_sample_image_input(), OCRConfig())
    assert res_err.outcome == OCROutcome.FAILED
    assert res_err.raw_text is None
    assert res_err.error is not None and "bad image" in res_err.error


def test_tesseract_adapter_preflight_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine_missing = TesseractOCREngine(tesseract_cmd="/nonexistent/tesseract")
    with pytest.raises(TesseractNotFoundError):
        engine_missing.preflight("eng")

    monkeypatch.setattr(shutil, "which", lambda _cmd: "/usr/bin/tesseract")

    def missing_lang_subproc(args: list[str], _t: float) -> subprocess.CompletedProcess[str]:
        if "--version" in args:
            return subprocess.CompletedProcess(args, 0, stdout="tesseract 5.5.6\n", stderr="")
        return subprocess.CompletedProcess(args, 0, stdout="osd\n", stderr="")

    engine_no_eng = TesseractOCREngine(subprocess_runner=missing_lang_subproc)
    with pytest.raises(TesseractLanguageMissingError, match="eng"):
        engine_no_eng.preflight("eng")

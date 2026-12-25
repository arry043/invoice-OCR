"""Diagnostic utility to run production discovery, imaging, and Tesseract OCR on fixtures."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from invoice_ocr.discovery import discover_images
from invoice_ocr.imaging import load_image
from invoice_ocr.models import OCRConfig, OCROutcome
from invoice_ocr.ocr import TesseractOCREngine


def run_diagnostic(
    input_dir: Path,
    output_dir: Path,
    *,
    lang: str = "eng",
    psm: int = 6,
    timeout: float = 30.0,
) -> int:
    """Run production OCR pipeline stages on ``input_dir`` and save raw outputs."""
    output_dir.mkdir(parents=True, exist_ok=True)
    discovered = discover_images(input_dir)
    engine = TesseractOCREngine()
    engine_version = engine.preflight(lang)
    config = OCRConfig(language=lang, psm=psm, timeout_seconds=timeout)

    metadata: list[dict[str, object]] = []
    any_error = False

    for item in discovered:
        image = load_image(item.absolute_path, relative_path=item.relative_path)
        attempt = engine.recognize(image, config)

        txt_path = output_dir / f"{item.absolute_path.stem}.txt"
        if attempt.raw_text is not None:
            txt_path.write_text(attempt.raw_text, encoding="utf-8")
        else:
            any_error = True
            txt_path.write_text("", encoding="utf-8")

        metadata.append(
            {
                "source_filename": item.filename,
                "relative_path": item.relative_path.as_posix(),
                "sha256": image.sha256,
                "width": image.width,
                "height": image.height,
                "format": image.image_format,
                "preprocessing": list(image.preprocessing),
                "engine": attempt.engine,
                "engine_version": attempt.engine_version or engine_version,
                "config": {
                    "language": config.language,
                    "psm": config.psm,
                    "timeout_seconds": config.timeout_seconds,
                },
                "outcome": attempt.outcome.value,
                "duration_ms": attempt.duration_ms,
                "error": attempt.error,
                "raw_text_file": txt_path.as_posix(),
            }
        )
        print(
            f"[{attempt.outcome.value.upper()}] {item.filename} "
            f"({image.width}x{image.height}, sha256={image.sha256[:12]}..., "
            f"{attempt.duration_ms}ms) -> {txt_path.as_posix()}"
        )
        if attempt.outcome != OCROutcome.SUCCESS:
            print(f"  ERROR: {attempt.error}", file=sys.stderr)

    meta_path = output_dir / "metadata.json"
    meta_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    return 1 if any_error else 0


def main() -> int:
    """CLI entry point for OCR diagnostic inspection."""
    parser = argparse.ArgumentParser(description="Run diagnostic OCR on invoice images.")
    parser.add_argument("--input", type=Path, default=Path("fixtures"))
    parser.add_argument("--output", type=Path, default=Path("outputs/diagnostics/ocr"))
    parser.add_argument("--lang", default="eng")
    parser.add_argument("--psm", type=int, default=6)
    parser.add_argument("--timeout", type=float, default=30.0)
    args = parser.parse_args()
    return run_diagnostic(
        args.input,
        args.output,
        lang=args.lang,
        psm=args.psm,
        timeout=args.timeout,
    )


if __name__ == "__main__":
    sys.exit(main())

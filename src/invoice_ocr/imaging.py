"""Bounded image loading, SHA-256 fingerprinting, and conservative preprocessing."""

from __future__ import annotations

import hashlib
import io
import os
import stat
import warnings
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from invoice_ocr.config import DEFAULT_MAX_IMAGE_BYTES, DEFAULT_MAX_IMAGE_PIXELS
from invoice_ocr.errors import ImageValidationError, SourceReadError
from invoice_ocr.models import ImageInput

ALLOWED_IMAGE_FORMATS: frozenset[str] = frozenset({"PNG", "JPEG", "TIFF", "WEBP"})
_READ_CHUNK_SIZE: int = 64 * 1024


@dataclass(frozen=True)
class ImageLimits:
    """Safety limits enforced during image loading and decoding."""

    max_bytes: int = DEFAULT_MAX_IMAGE_BYTES
    max_pixels: int = DEFAULT_MAX_IMAGE_PIXELS
    max_frames: int = 1

    def __post_init__(self) -> None:
        if self.max_bytes <= 0:
            raise ValueError("ImageLimits.max_bytes must be > 0")
        if self.max_pixels <= 0:
            raise ValueError("ImageLimits.max_pixels must be > 0")
        if self.max_frames < 1:
            raise ValueError("ImageLimits.max_frames must be >= 1")


@dataclass(frozen=True)
class PreprocessingConfig:
    """Conservative, opt-out image preprocessing configuration."""

    enabled: bool = True
    apply_exif_orientation: bool = True
    grayscale: bool = True


def _read_bounded_regular_file(path: Path, max_bytes: int) -> bytes:
    """Open ``path`` without following symlinks, verify regular file, and read bounded bytes."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise SourceReadError(f"Cannot open source file '{path.name}': {exc}") from exc

    try:
        file_stat = os.fstat(fd)
        if not stat.S_ISREG(file_stat.st_mode):
            raise SourceReadError(f"Source path '{path.name}' is not a regular file")

        chunks: list[bytes] = []
        total = 0
        with os.fdopen(fd, "rb") as stream:
            fd = -1  # Ownership transferred to stream
            while True:
                chunk = stream.read(_READ_CHUNK_SIZE)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise ImageValidationError(
                        f"Image '{path.name}' exceeds maximum size of {max_bytes} bytes"
                    )
                chunks.append(chunk)
        return b"".join(chunks)
    except (ImageValidationError, SourceReadError):
        raise
    except OSError as exc:
        raise SourceReadError(f"Failed reading source file '{path.name}': {exc}") from exc
    finally:
        if fd != -1:
            os.close(fd)


def load_image(
    path: Path,
    *,
    relative_path: Path | None = None,
    limits: ImageLimits | None = None,
    preprocessing: PreprocessingConfig | None = None,
) -> ImageInput:
    """Read, fingerprint, validate, and optionally preprocess a single image file.

    Note: ``O_NOFOLLOW`` and ``fstat`` reduce symlink-swap races at open time,
    though full path-traversal atomicity across parent directories depends on OS
    primitives.
    """
    effective_limits = limits or ImageLimits()
    effective_prep = preprocessing or PreprocessingConfig()
    source_rel = relative_path or Path(path.name)

    raw_bytes = _read_bounded_regular_file(path, effective_limits.max_bytes)
    if not raw_bytes:
        raise ImageValidationError(f"Image file '{path.name}' is empty")

    sha256 = hashlib.sha256(raw_bytes).hexdigest()

    prev_max_pixels = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = effective_limits.max_pixels
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw_bytes)) as img:
                image_format = img.format
                if image_format not in ALLOWED_IMAGE_FORMATS:
                    raise ImageValidationError(
                        f"Unsupported image format {image_format!r} for '{path.name}'"
                    )

                n_frames = getattr(img, "n_frames", 1)
                if n_frames > effective_limits.max_frames:
                    raise ImageValidationError(
                        f"Multi-frame image ({n_frames} frames) is not supported: '{path.name}'"
                    )

                width, height = img.size
                if width <= 0 or height <= 0:
                    raise ImageValidationError(
                        f"Invalid image dimensions {width}x{height} for '{path.name}'"
                    )
                if width * height > effective_limits.max_pixels:
                    raise ImageValidationError(
                        f"Image '{path.name}' exceeds pixel limit "
                        f"({width * height} > {effective_limits.max_pixels})"
                    )

                img.load()

                prep_steps: list[str] = []
                working: Image.Image = img.copy()
                try:
                    if effective_prep.enabled:
                        if effective_prep.apply_exif_orientation:
                            transposed = ImageOps.exif_transpose(working)
                            if transposed is not working:
                                working.close()
                                working = transposed
                            prep_steps.append("exif_transpose")
                        if effective_prep.grayscale:
                            gray = working.convert("L")
                            if gray is not working:
                                working.close()
                                working = gray
                            prep_steps.append("grayscale")

                    out_buf = io.BytesIO()
                    working.save(out_buf, format="PNG")
                    processed_bytes = out_buf.getvalue()
                finally:
                    working.close()
    except ImageValidationError:
        raise
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        SyntaxError,
        ValueError,
    ) as exc:
        raise ImageValidationError(f"Invalid or corrupted image '{path.name}': {exc}") from exc
    finally:
        Image.MAX_IMAGE_PIXELS = prev_max_pixels

    return ImageInput(
        source_path=source_rel,
        source_filename=path.name,
        sha256=sha256,
        width=width,
        height=height,
        image_format=image_format,
        data=processed_bytes,
        preprocessing=tuple(prep_steps) if prep_steps else ("none",),
    )

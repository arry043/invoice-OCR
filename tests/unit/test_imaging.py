"""Unit tests for safe image loading, fingerprinting, limits, and preprocessing."""

from __future__ import annotations

import hashlib
import io
from pathlib import Path

import pytest
from PIL import Image

from invoice_ocr.errors import ImageValidationError, SourceReadError
from invoice_ocr.imaging import ImageLimits, PreprocessingConfig, load_image


def _save_image(
    path: Path,
    fmt: str,
    size: tuple[int, int] = (20, 12),
    mode: str = "RGB",
) -> bytes:
    buf = io.BytesIO()
    Image.new(mode, size, color="white").save(buf, format=fmt)
    raw = buf.getvalue()
    path.write_bytes(raw)
    return raw


def test_load_valid_png_and_jpeg_fingerprints(tmp_path: Path) -> None:
    p1 = tmp_path / "one.png"
    raw1 = _save_image(p1, "PNG", (24, 16))
    p2 = tmp_path / "copy.png"
    p2.write_bytes(raw1)
    p3 = tmp_path / "two.jpg"
    raw3 = _save_image(p3, "JPEG", (18, 10))

    img1 = load_image(p1, relative_path=Path("one.png"))
    img2 = load_image(p2, relative_path=Path("copy.png"))
    img3 = load_image(p3, relative_path=Path("two.jpg"))

    assert img1.sha256 == hashlib.sha256(raw1).hexdigest()
    assert img1.sha256 == img2.sha256
    assert img1.sha256 != img3.sha256
    assert img1.image_format == "PNG"
    assert img3.image_format == "JPEG"
    assert img1.width == 24 and img1.height == 16
    assert img1.preprocessing == ("exif_transpose", "grayscale")
    # Original files untouched
    assert p1.read_bytes() == raw1
    assert p3.read_bytes() == raw3


def test_load_image_rejects_empty_corrupt_truncated_and_unsupported(tmp_path: Path) -> None:
    empty = tmp_path / "empty.png"
    empty.write_bytes(b"")
    with pytest.raises(ImageValidationError, match="empty"):
        load_image(empty)

    corrupt = tmp_path / "corrupt.png"
    corrupt.write_bytes(b"not an image at all")
    with pytest.raises(ImageValidationError, match="Invalid or corrupted"):
        load_image(corrupt)

    valid_bytes = _save_image(tmp_path / "src.png", "PNG", (30, 30))
    truncated = tmp_path / "truncated.png"
    truncated.write_bytes(valid_bytes[: len(valid_bytes) // 2])
    with pytest.raises(ImageValidationError, match="Invalid or corrupted"):
        load_image(truncated)

    bmp = tmp_path / "unsupported.bmp"
    _save_image(bmp, "BMP", (10, 10))
    with pytest.raises(ImageValidationError, match="Unsupported image format"):
        load_image(bmp)


def test_load_image_enforces_byte_and_pixel_limits(tmp_path: Path) -> None:
    p = tmp_path / "small.png"
    _save_image(p, "PNG", (20, 20))

    with pytest.raises(ImageValidationError, match="exceeds maximum size"):
        load_image(p, limits=ImageLimits(max_bytes=10, max_pixels=1000))

    with pytest.raises(ImageValidationError, match=r"pixel limit|decompression bomb"):
        load_image(p, limits=ImageLimits(max_bytes=1024 * 1024, max_pixels=100))


def test_load_image_rejects_multiframe_tiff(tmp_path: Path) -> None:
    tiff_path = tmp_path / "multi.tiff"
    frames = [Image.new("RGB", (10, 10), "white"), Image.new("RGB", (10, 10), "black")]
    frames[0].save(tiff_path, format="TIFF", save_all=True, append_images=frames[1:])

    with pytest.raises(ImageValidationError, match="Multi-frame"):
        load_image(tiff_path)


def test_load_image_exif_orientation_and_disabled_preprocessing(tmp_path: Path) -> None:
    # Create an image with EXIF Orientation=6 (90 deg CW -> 10x20 becomes 20x10 after transpose)
    p = tmp_path / "exif.jpg"
    img = Image.new("RGB", (10, 20), color="red")
    exif = img.getexif()
    exif[274] = 6  # Orientation tag
    img.save(p, format="JPEG", exif=exif)

    pre = load_image(p)
    with Image.open(io.BytesIO(pre.data)) as decoded:
        assert decoded.mode == "L"
        assert decoded.size == (20, 10)

    no_pre = load_image(p, preprocessing=PreprocessingConfig(enabled=False))
    assert no_pre.preprocessing == ("none",)
    with Image.open(io.BytesIO(no_pre.data)) as decoded_raw:
        assert decoded_raw.mode == "RGB"
        assert decoded_raw.size == (10, 20)


def test_load_image_missing_file_raises_source_read_error(tmp_path: Path) -> None:
    with pytest.raises(SourceReadError, match="Cannot open"):
        load_image(tmp_path / "missing.png")

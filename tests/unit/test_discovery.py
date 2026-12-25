"""Unit tests for deterministic, symlink-safe image discovery."""

from __future__ import annotations

from pathlib import Path

import pytest

from invoice_ocr.discovery import discover_images
from invoice_ocr.errors import InvalidInputDirectoryError, NoSupportedImagesError


def test_discovery_deterministic_order_and_extensions(tmp_path: Path) -> None:
    (tmp_path / "z.PNG").write_bytes(b"x")
    (tmp_path / "a.jpg").write_bytes(b"x")
    (tmp_path / "b.TIFF").write_bytes(b"x")
    (tmp_path / "c.webp").write_bytes(b"x")
    (tmp_path / "notes.txt").write_text("ignore", encoding="utf-8")
    (tmp_path / "doc.pdf").write_bytes(b"%PDF")

    items = discover_images(tmp_path)
    assert [item.relative_path.as_posix() for item in items] == [
        "a.jpg",
        "b.TIFF",
        "c.webp",
        "z.PNG",
    ]


def test_discovery_unicode_and_spaces_filenames(tmp_path: Path) -> None:
    (tmp_path / "invoice 101 — café.png").write_bytes(b"x")
    items = discover_images(tmp_path)
    assert len(items) == 1
    assert items[0].filename == "invoice 101 — café.png"
    assert items[0].relative_path == Path("invoice 101 — café.png")


def test_discovery_non_recursive_vs_recursive(tmp_path: Path) -> None:
    (tmp_path / "root.png").write_bytes(b"x")
    sub = tmp_path / "nested"
    sub.mkdir()
    (sub / "sub.png").write_bytes(b"x")

    non_rec = discover_images(tmp_path, recursive=False)
    assert [i.relative_path.as_posix() for i in non_rec] == ["root.png"]

    rec = discover_images(tmp_path, recursive=True)
    assert [i.relative_path.as_posix() for i in rec] == ["nested/sub.png", "root.png"]


def test_discovery_excludes_symlinked_files_and_directories(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    target_img = outside / "secret.png"
    target_img.write_bytes(b"x")

    scan_dir = tmp_path / "scan"
    scan_dir.mkdir()
    (scan_dir / "real.png").write_bytes(b"x")
    (scan_dir / "link_file.png").symlink_to(target_img)
    (scan_dir / "link_dir").symlink_to(outside, target_is_directory=True)

    items = discover_images(scan_dir, recursive=True)
    assert [i.relative_path.as_posix() for i in items] == ["real.png"]


def test_discovery_rejects_invalid_empty_and_symlink_root(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputDirectoryError, match="does not exist"):
        discover_images(tmp_path / "missing")

    file_path = tmp_path / "file.png"
    file_path.write_bytes(b"x")
    with pytest.raises(InvalidInputDirectoryError, match="not a directory"):
        discover_images(file_path)

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    with pytest.raises(NoSupportedImagesError, match="No supported image files"):
        discover_images(empty_dir)

    real_dir = tmp_path / "real"
    real_dir.mkdir()
    (real_dir / "a.png").write_bytes(b"x")
    link_root = tmp_path / "link_root"
    link_root.symlink_to(real_dir, target_is_directory=True)
    with pytest.raises(InvalidInputDirectoryError, match="Symlinked input root"):
        discover_images(link_root)

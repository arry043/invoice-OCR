"""Deterministic, symlink-safe input image discovery."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from invoice_ocr.errors import InvalidInputDirectoryError, NoSupportedImagesError

SUPPORTED_IMAGE_EXTENSIONS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp"}
)


@dataclass(frozen=True)
class DiscoveredImage:
    """Discovered regular image file with relative and absolute paths."""

    relative_path: Path
    absolute_path: Path
    filename: str


def _scan_directory(
    current_dir: Path,
    root_dir: Path,
    *,
    recursive: bool,
    results: list[DiscoveredImage],
) -> None:
    try:
        with os.scandir(current_dir) as entries:
            for entry in entries:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if recursive:
                        _scan_directory(
                            Path(entry.path),
                            root_dir,
                            recursive=True,
                            results=results,
                        )
                    continue
                if entry.is_file(follow_symlinks=False):
                    suffix = Path(entry.name).suffix.lower()
                    if suffix in SUPPORTED_IMAGE_EXTENSIONS:
                        abs_path = Path(entry.path)
                        rel_path = abs_path.relative_to(root_dir)
                        results.append(
                            DiscoveredImage(
                                relative_path=rel_path,
                                absolute_path=abs_path,
                                filename=entry.name,
                            )
                        )
    except OSError as exc:
        raise InvalidInputDirectoryError(
            f"Unable to access input directory '{current_dir}': {exc}"
        ) from exc


def discover_images(
    input_dir: Path,
    *,
    recursive: bool = False,
) -> tuple[DiscoveredImage, ...]:
    """Discover supported regular image files in deterministic lexical order.

    Rejects missing paths, non-directories, symlinked root directories, and
    directories containing no supported image files. Never follows symlinks.
    """
    if not input_dir.exists():
        raise InvalidInputDirectoryError(f"Input directory does not exist: {input_dir}")
    if input_dir.is_symlink():
        raise InvalidInputDirectoryError(
            f"Symlinked input root directory is not permitted: {input_dir}"
        )
    if not input_dir.is_dir():
        raise InvalidInputDirectoryError(f"Input path is not a directory: {input_dir}")

    discovered: list[DiscoveredImage] = []
    _scan_directory(input_dir, input_dir, recursive=recursive, results=discovered)
    discovered.sort(key=lambda item: item.relative_path.as_posix())

    if not discovered:
        raise NoSupportedImagesError(
            f"No supported image files found in '{input_dir}' "
            f"(supported extensions: {', '.join(sorted(SUPPORTED_IMAGE_EXTENSIONS))})"
        )

    return tuple(discovered)

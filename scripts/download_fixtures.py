"""Secure and reproducible fixture downloader and manifest generator."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import ssl
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from PIL import Image, UnidentifiedImageError

FIXTURE_SPECS: tuple[tuple[str, str], ...] = (
    (
        "invoice-101.png",
        "https://thenightmarketer.com/client/hiring/fixtures/invoice-101.png",
    ),
    (
        "invoice-101-copy.png",
        "https://thenightmarketer.com/client/hiring/fixtures/invoice-101-copy.png",
    ),
    (
        "invoice-102.png",
        "https://thenightmarketer.com/client/hiring/fixtures/invoice-102.png",
    ),
    (
        "invoice-103-review.png",
        "https://thenightmarketer.com/client/hiring/fixtures/invoice-103-review.png",
    ),
)

DEFAULT_TIMEOUT_SECONDS: float = 30.0
DEFAULT_MAX_DOWNLOAD_BYTES: int = 10 * 1024 * 1024  # 10 MiB
DEFAULT_MAX_IMAGE_PIXELS: int = 25_000_000
DEFAULT_MAX_IMAGE_DIMENSION: int = 10_000
CHUNK_SIZE: int = 64 * 1024


class FixtureDownloadError(RuntimeError):
    """Raised when a fixture download or validation fails."""


@dataclass(frozen=True)
class VerifiedImageInfo:
    """Validated PNG image metadata."""

    sha256: str
    size_bytes: int
    image_format: str
    width: int
    height: int


@dataclass(frozen=True)
class FixtureOutcome:
    """Outcome for a single fixture acquisition attempt."""

    filename: str
    source_url: str
    status: str  # "downloaded" | "verified_local" | "failed"
    info: VerifiedImageInfo | None = None
    error: str | None = None


class _HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject any HTTP redirect that downgrades to a non-HTTPS scheme."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        parsed = urllib.parse.urlparse(newurl)
        if parsed.scheme.lower() != "https":
            raise FixtureDownloadError(f"Rejected insecure redirect to non-HTTPS URL: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def validate_png_file(
    path: Path,
    *,
    max_bytes: int = DEFAULT_MAX_DOWNLOAD_BYTES,
    max_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
    max_dimension: int = DEFAULT_MAX_IMAGE_DIMENSION,
) -> VerifiedImageInfo:
    """Validate that ``path`` is a genuine, non-corrupted PNG within limits."""
    if not path.is_file():
        raise FixtureDownloadError(f"Fixture file does not exist: {path}")

    raw_bytes = path.read_bytes()
    size_bytes = len(raw_bytes)
    if size_bytes == 0:
        raise FixtureDownloadError(f"Fixture file is empty: {path.name}")
    if size_bytes > max_bytes:
        raise FixtureDownloadError(
            f"Fixture {path.name} exceeds size limit ({size_bytes} > {max_bytes} bytes)"
        )

    sha256 = hashlib.sha256(raw_bytes).hexdigest()

    prev_max_pixels = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = max_pixels
    try:
        with Image.open(path) as img:
            img.verify()

        with Image.open(path) as img:
            image_format = img.format
            width, height = img.size
            if image_format != "PNG":
                raise FixtureDownloadError(
                    f"Expected PNG image for {path.name}, got {image_format!r}"
                )
            if width <= 0 or height <= 0:
                raise FixtureDownloadError(
                    f"Invalid image dimensions for {path.name}: {width}x{height}"
                )
            if width > max_dimension or height > max_dimension:
                raise FixtureDownloadError(
                    f"Image dimensions for {path.name} exceed limit: {width}x{height}"
                )
            if width * height > max_pixels:
                raise FixtureDownloadError(
                    f"Image pixel count for {path.name} exceeds limit: {width * height}"
                )
            img.load()
    except FixtureDownloadError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError) as exc:
        raise FixtureDownloadError(f"Invalid or corrupted PNG image {path.name}: {exc}") from exc
    finally:
        Image.MAX_IMAGE_PIXELS = prev_max_pixels

    return VerifiedImageInfo(
        sha256=sha256,
        size_bytes=size_bytes,
        image_format="PNG",
        width=width,
        height=height,
    )


def _default_opener() -> urllib.request.OpenerDirector:
    ssl_context = ssl.create_default_context()
    https_handler = urllib.request.HTTPSHandler(context=ssl_context)
    return urllib.request.build_opener(https_handler, _HttpsOnlyRedirectHandler())


def download_single_fixture(
    url: str,
    dest_path: Path,
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int = DEFAULT_MAX_DOWNLOAD_BYTES,
    max_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
    max_dimension: int = DEFAULT_MAX_IMAGE_DIMENSION,
    opener: urllib.request.OpenerDirector | None = None,
) -> VerifiedImageInfo:
    """Download ``url`` to ``dest_path`` atomically after PNG validation."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() != "https":
        raise FixtureDownloadError(f"Only HTTPS URLs are permitted, got: {url}")

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    http_opener = opener or _default_opener()
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "invoice-ocr-cli-fixture-downloader/0.1"},
    )

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=dest_path.parent,
            prefix=f".{dest_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            with http_opener.open(request, timeout=timeout) as response:
                status = getattr(response, "status", 200)
                if status < 200 or status >= 300:
                    raise FixtureDownloadError(f"HTTP {status} for {url}")

                final_url = response.geturl()
                if urllib.parse.urlparse(final_url).scheme.lower() != "https":
                    raise FixtureDownloadError(
                        f"Rejected insecure final URL after redirect: {final_url}"
                    )

                content_length = response.headers.get("Content-Length")
                if content_length is not None:
                    try:
                        declared_size = int(content_length)
                    except ValueError:
                        declared_size = -1
                    if declared_size > max_bytes:
                        raise FixtureDownloadError(
                            f"Declared Content-Length {declared_size} exceeds limit {max_bytes}"
                        )

                total_read = 0
                while True:
                    chunk = response.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    total_read += len(chunk)
                    if total_read > max_bytes:
                        raise FixtureDownloadError(
                            f"Response size exceeded limit of {max_bytes} bytes"
                        )
                    tmp_file.write(chunk)

        info = validate_png_file(
            tmp_path,
            max_bytes=max_bytes,
            max_pixels=max_pixels,
            max_dimension=max_dimension,
        )
        os.replace(tmp_path, dest_path)
        tmp_path = None
        return info
    except FixtureDownloadError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise FixtureDownloadError(f"Download failed for {url}: {exc}") from exc
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def build_manifest(outcomes: Sequence[FixtureOutcome]) -> dict[str, Any]:
    """Build a deterministic manifest dictionary from verified fixture outcomes."""
    verified = [o for o in outcomes if o.info is not None]
    verified.sort(key=lambda o: o.filename)
    return {
        "schema_version": 1,
        "fixtures": [
            {
                "filename": o.filename,
                "source_url": o.source_url,
                "sha256": o.info.sha256,
                "size_bytes": o.info.size_bytes,
                "format": o.info.image_format,
                "width": o.info.width,
                "height": o.info.height,
            }
            for o in verified
            if o.info is not None
        ],
    }


def write_manifest_atomic(manifest: dict[str, Any], manifest_path: Path) -> None:
    """Write ``manifest`` as formatted UTF-8 JSON atomically."""
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=manifest_path.parent,
            prefix=f".{manifest_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            json.dump(manifest, tmp_file, indent=2, sort_keys=False)
            tmp_file.write("\n")
        os.replace(tmp_path, manifest_path)
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def acquire_fixtures(
    output_dir: Path,
    *,
    specs: Sequence[tuple[str, str]] = FIXTURE_SPECS,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int = DEFAULT_MAX_DOWNLOAD_BYTES,
    verify_only: bool = False,
    opener: urllib.request.OpenerDirector | None = None,
) -> list[FixtureOutcome]:
    """Download or verify all required fixtures independently and write manifest."""
    output_dir.mkdir(parents=True, exist_ok=True)
    outcomes: list[FixtureOutcome] = []

    for filename, url in sorted(specs, key=lambda item: item[0]):
        dest_path = output_dir / filename
        if verify_only:
            try:
                info = validate_png_file(dest_path, max_bytes=max_bytes)
                outcomes.append(
                    FixtureOutcome(
                        filename=filename,
                        source_url=url,
                        status="verified_local",
                        info=info,
                    )
                )
            except FixtureDownloadError as exc:
                outcomes.append(
                    FixtureOutcome(
                        filename=filename,
                        source_url=url,
                        status="failed",
                        error=str(exc),
                    )
                )
            continue

        try:
            info = download_single_fixture(
                url,
                dest_path,
                timeout=timeout,
                max_bytes=max_bytes,
                opener=opener,
            )
            outcomes.append(
                FixtureOutcome(
                    filename=filename,
                    source_url=url,
                    status="downloaded",
                    info=info,
                )
            )
        except FixtureDownloadError as exc:
            if dest_path.exists():
                try:
                    existing_info = validate_png_file(dest_path, max_bytes=max_bytes)
                    outcomes.append(
                        FixtureOutcome(
                            filename=filename,
                            source_url=url,
                            status="verified_local",
                            info=existing_info,
                            error=f"Download failed ({exc}); preserved valid local file.",
                        )
                    )
                    continue
                except FixtureDownloadError:
                    pass
            outcomes.append(
                FixtureOutcome(
                    filename=filename,
                    source_url=url,
                    status="failed",
                    error=str(exc),
                )
            )

    manifest = build_manifest(outcomes)
    write_manifest_atomic(manifest, output_dir / "manifest.json")
    return outcomes


def build_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser for the fixture downloader."""
    parser = argparse.ArgumentParser(
        description="Download and verify original invoice PNG fixtures.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("fixtures"),
        help="Target directory for verified fixtures and manifest.json (default: fixtures).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help=f"Per-request network timeout in seconds (default: {DEFAULT_TIMEOUT_SECONDS}).",
    )
    parser.add_argument(
        "--max-bytes",
        type=int,
        default=DEFAULT_MAX_DOWNLOAD_BYTES,
        help=f"Maximum download size in bytes (default: {DEFAULT_MAX_DOWNLOAD_BYTES}).",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Verify manually placed local fixtures without network downloads.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run fixture acquisition and print a verification summary."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    outcomes = acquire_fixtures(
        args.output,
        timeout=args.timeout,
        max_bytes=args.max_bytes,
        verify_only=args.verify_only,
    )

    missing_or_failed = 0
    for outcome in outcomes:
        if outcome.info is not None:
            note = f" ({outcome.error})" if outcome.error else ""
            print(
                f"[{outcome.status.upper()}] {outcome.filename}: "
                f"{outcome.info.width}x{outcome.info.height} PNG, "
                f"{outcome.info.size_bytes} bytes, sha256={outcome.info.sha256[:12]}...{note}"
            )
        else:
            missing_or_failed += 1
            print(f"[FAILED] {outcome.filename}: {outcome.error}")

    verified_count = len(outcomes) - missing_or_failed
    print(f"Summary: {verified_count}/{len(outcomes)} fixtures verified.")
    if missing_or_failed > 0:
        print(
            "One or more fixtures are unavailable. If the remote host is unreachable, "
            f"manually place the four original PNG files into '{args.output}' and re-run "
            "with --verify-only.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

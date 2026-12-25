"""Bootstrap tests for CLI, environment doctor, and fixture downloader."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import urllib.error
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

import download_fixtures as df
from invoice_ocr import __version__
from invoice_ocr.cli import DoctorEnvironment, main, run_doctor_checks


def _make_png_bytes(width: int = 16, height: int = 16, color: str = "white") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=color).save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_bytes(width: int = 16, height: int = 16) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color="blue").save(buf, format="JPEG")
    return buf.getvalue()


class _FakeResponse:
    def __init__(
        self,
        body: bytes,
        *,
        status: int = 200,
        url: str = "https://thenightmarketer.com/client/hiring/fixtures/invoice-101.png",
        headers: dict[str, str] | None = None,
    ) -> None:
        self._stream = io.BytesIO(body)
        self.status = status
        self._url = url
        self.headers = headers or {}

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)

    def geturl(self) -> str:
        return self._url

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


class _FakeOpener:
    def __init__(self, handler: Any) -> None:
        self._handler = handler

    def open(self, request: Any, timeout: float = 30.0) -> _FakeResponse:
        return self._handler(request, timeout)  # type: ignore[no-any-return]


def test_cli_help_returns_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["--help"])
    assert exc_info.value.code == 0
    captured = capsys.readouterr()
    assert "doctor" in captured.out
    assert "migrate" in captured.out
    assert "import" in captured.out
    assert "report" in captured.out


def test_cli_version_returns_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["--version"])
    assert exc_info.value.code == 0
    captured = capsys.readouterr()
    assert __version__ in captured.out


def test_doctor_success_with_mocked_environment() -> None:
    def fake_subprocess(args: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        if "--version" in args:
            return subprocess.CompletedProcess(args, 0, stdout="tesseract 5.5.0\n", stderr="")
        if "--list-langs" in args:
            return subprocess.CompletedProcess(
                args,
                0,
                stdout='List of available languages in "/usr/share/tessdata/" (2):\neng\nosd\n',
                stderr="",
            )
        return subprocess.CompletedProcess(args, 1, stdout="", stderr="unexpected")

    env = DoctorEnvironment(
        python_version=(3, 12, 4),
        sqlite_version="3.45.1",
        which=lambda cmd: "/usr/local/bin/tesseract" if cmd == "tesseract" else None,
        run_subprocess=fake_subprocess,
        import_module=lambda name: type("M", (), {"__version__": "1.0.0"})(),
    )
    checks = run_doctor_checks(env=env)
    assert all(c.passed for c in checks)


def test_doctor_missing_tesseract() -> None:
    env = DoctorEnvironment(
        python_version=(3, 12, 4),
        sqlite_version="3.45.1",
        which=lambda _cmd: None,
        run_subprocess=lambda args, _t: subprocess.CompletedProcess(args, 1, "", ""),
        import_module=lambda _name: object(),
    )
    checks = run_doctor_checks(env=env)
    by_name = {c.name: c for c in checks}
    assert not by_name["tesseract"].passed
    assert by_name["tesseract"].remediation is not None
    assert not by_name["tesseract_lang:eng"].passed


def test_doctor_missing_english_language() -> None:
    def fake_subprocess(args: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        if "--version" in args:
            return subprocess.CompletedProcess(args, 0, stdout="tesseract 5.5.0\n", stderr="")
        return subprocess.CompletedProcess(
            args,
            0,
            stdout="List of available languages:\nfra\n",
            stderr="",
        )

    env = DoctorEnvironment(
        python_version=(3, 12, 4),
        sqlite_version="3.45.1",
        which=lambda _cmd: "/usr/bin/tesseract",
        run_subprocess=fake_subprocess,
        import_module=lambda _name: object(),
    )
    checks = run_doctor_checks(env=env)
    by_name = {c.name: c for c in checks}
    assert by_name["tesseract"].passed
    assert not by_name["tesseract_lang:eng"].passed
    assert by_name["tesseract_lang:eng"].remediation is not None


def test_doctor_unsupported_sqlite_version() -> None:
    env = DoctorEnvironment(
        python_version=(3, 12, 4),
        sqlite_version="3.36.0",
        which=lambda _cmd: "/usr/bin/tesseract",
        run_subprocess=lambda args, _t: subprocess.CompletedProcess(
            args, 0, stdout="tesseract 5.5.0\neng\n", stderr=""
        ),
        import_module=lambda _name: object(),
    )
    checks = run_doctor_checks(env=env)
    by_name = {c.name: c for c in checks}
    assert not by_name["sqlite"].passed


def test_downloader_validates_png_and_generates_manifest(tmp_path: Path) -> None:
    png_bytes = _make_png_bytes(32, 24)
    expected_sha = hashlib.sha256(png_bytes).hexdigest()

    opener = _FakeOpener(
        lambda req, _t: _FakeResponse(png_bytes, url=req.full_url),
    )
    specs = (
        ("invoice-b.png", "https://example.com/invoice-b.png"),
        ("invoice-a.png", "https://example.com/invoice-a.png"),
    )
    outcomes = df.acquire_fixtures(tmp_path, specs=specs, opener=opener)  # type: ignore[arg-type]

    assert [o.filename for o in outcomes] == ["invoice-a.png", "invoice-b.png"]
    assert all(o.status == "downloaded" for o in outcomes)

    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["schema_version"] == 1
    assert [entry["filename"] for entry in manifest["fixtures"]] == [
        "invoice-a.png",
        "invoice-b.png",
    ]
    assert manifest["fixtures"][0]["sha256"] == expected_sha
    assert manifest["fixtures"][0]["width"] == 32
    assert manifest["fixtures"][0]["height"] == 24
    assert manifest["fixtures"][0]["format"] == "PNG"


def test_downloader_rejects_non_png_image_and_cleans_temp_files(tmp_path: Path) -> None:
    jpeg_bytes = _make_jpeg_bytes()
    dest = tmp_path / "invoice-101.png"
    opener = _FakeOpener(lambda req, _t: _FakeResponse(jpeg_bytes, url=req.full_url))

    with pytest.raises(df.FixtureDownloadError, match="Expected PNG"):
        df.download_single_fixture(
            "https://example.com/invoice-101.png",
            dest,
            opener=opener,  # type: ignore[arg-type]
        )

    assert not dest.exists()
    assert list(tmp_path.iterdir()) == []


def test_downloader_rejects_corrupted_png_and_preserves_existing(tmp_path: Path) -> None:
    valid_bytes = _make_png_bytes(10, 10)
    dest = tmp_path / "invoice-101.png"
    dest.write_bytes(valid_bytes)

    corrupt_bytes = b"\x89PNG\r\n\x1a\ncorrupted-data"
    opener = _FakeOpener(lambda req, _t: _FakeResponse(corrupt_bytes, url=req.full_url))

    outcomes = df.acquire_fixtures(
        tmp_path,
        specs=(("invoice-101.png", "https://example.com/invoice-101.png"),),
        opener=opener,  # type: ignore[arg-type]
    )
    assert len(outcomes) == 1
    assert outcomes[0].status == "verified_local"
    assert dest.read_bytes() == valid_bytes
    # Ensure no leftover .tmp files remain
    assert sorted(p.name for p in tmp_path.iterdir()) == ["invoice-101.png", "manifest.json"]


def test_downloader_enforces_size_limit_and_cleans_temp_files(tmp_path: Path) -> None:
    png_bytes = _make_png_bytes(64, 64)
    dest = tmp_path / "invoice-101.png"
    opener = _FakeOpener(lambda req, _t: _FakeResponse(png_bytes, url=req.full_url))

    with pytest.raises(df.FixtureDownloadError, match="exceeded limit"):
        df.download_single_fixture(
            "https://example.com/invoice-101.png",
            dest,
            max_bytes=100,
            opener=opener,  # type: ignore[arg-type]
        )

    assert not dest.exists()
    assert list(tmp_path.iterdir()) == []


def test_downloader_cleans_temp_files_on_network_error(tmp_path: Path) -> None:
    dest = tmp_path / "invoice-101.png"

    def fail_open(_req: Any, _t: float) -> _FakeResponse:
        raise urllib.error.URLError("connection refused")

    opener = _FakeOpener(fail_open)
    with pytest.raises(df.FixtureDownloadError, match="Download failed"):
        df.download_single_fixture(
            "https://example.com/invoice-101.png",
            dest,
            opener=opener,  # type: ignore[arg-type]
        )

    assert not dest.exists()
    assert list(tmp_path.iterdir()) == []


def test_downloader_rejects_insecure_redirect_url(tmp_path: Path) -> None:
    png_bytes = _make_png_bytes()
    dest = tmp_path / "invoice-101.png"
    opener = _FakeOpener(
        lambda _req, _t: _FakeResponse(
            png_bytes,
            url="http://insecure.example.com/invoice-101.png",
        )
    )
    with pytest.raises(df.FixtureDownloadError, match="insecure"):
        df.download_single_fixture(
            "https://example.com/invoice-101.png",
            dest,
            opener=opener,  # type: ignore[arg-type]
        )
    assert list(tmp_path.iterdir()) == []

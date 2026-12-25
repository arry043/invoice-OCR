"""Minimal CLI and environment doctor for invoice_ocr."""

from __future__ import annotations

import argparse
import importlib
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from invoice_ocr import __version__
from invoice_ocr.config import (
    DEFAULT_OCR_LANGUAGE,
    DEFAULT_SUBPROCESS_TIMEOUT_SECONDS,
    MIN_PYTHON_VERSION,
    MIN_SQLITE_VERSION,
)


@dataclass(frozen=True)
class DoctorCheck:
    """Result of a single environment diagnostic check."""

    name: str
    passed: bool
    detail: str
    remediation: str | None = None


@dataclass(frozen=True)
class DoctorEnvironment:
    """Injectable environment probes for testing the doctor command."""

    python_version: tuple[int, int, int]
    sqlite_version: str
    which: Callable[[str], str | None]
    run_subprocess: Callable[[list[str], float], subprocess.CompletedProcess[str]]
    import_module: Callable[[str], object]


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


def default_doctor_environment() -> DoctorEnvironment:
    """Build the default runtime environment probe."""
    return DoctorEnvironment(
        python_version=(
            sys.version_info.major,
            sys.version_info.minor,
            sys.version_info.micro,
        ),
        sqlite_version=sqlite3.sqlite_version,
        which=shutil.which,
        run_subprocess=_default_run_subprocess,
        import_module=importlib.import_module,
    )


def _parse_sqlite_version(version_str: str) -> tuple[int, int, int] | None:
    parts = version_str.strip().split(".")
    if len(parts) < 2:
        return None
    try:
        major = int(parts[0])
        minor = int(parts[1])
        patch = int(parts[2].split("-")[0]) if len(parts) >= 3 else 0
    except ValueError:
        return None
    return (major, minor, patch)


def _resolve_tesseract_executable(
    tesseract_cmd: str | None,
    env: DoctorEnvironment,
) -> tuple[str | None, str]:
    candidate = tesseract_cmd or "tesseract"
    if tesseract_cmd is not None and (
        "/" in tesseract_cmd or "\\" in tesseract_cmd or Path(tesseract_cmd).is_absolute()
    ):
        path = Path(tesseract_cmd)
        if path.is_file():
            return str(path), f"Configured path: {path}"
        return None, f"Configured path not found: {tesseract_cmd}"

    resolved = env.which(candidate)
    if resolved is None:
        return None, f"Executable '{candidate}' not found on PATH"
    return resolved, f"Found at {resolved}"


def run_doctor_checks(
    *,
    tesseract_cmd: str | None = None,
    lang: str = DEFAULT_OCR_LANGUAGE,
    env: DoctorEnvironment | None = None,
) -> list[DoctorCheck]:
    """Execute environment diagnostics and return structured check results."""
    probe = env or default_doctor_environment()
    checks: list[DoctorCheck] = []

    py_ver = probe.python_version
    py_ok = (py_ver[0], py_ver[1]) >= MIN_PYTHON_VERSION
    checks.append(
        DoctorCheck(
            name="python",
            passed=py_ok,
            detail=f"{py_ver[0]}.{py_ver[1]}.{py_ver[2]}",
            remediation=None
            if py_ok
            else "Install Python 3.12+ (macOS: brew install python@3.12; "
            "Ubuntu: sudo apt-get install python3.12)",
        )
    )

    parsed_sqlite = _parse_sqlite_version(probe.sqlite_version)
    sqlite_ok = parsed_sqlite is not None and parsed_sqlite >= MIN_SQLITE_VERSION
    checks.append(
        DoctorCheck(
            name="sqlite",
            passed=sqlite_ok,
            detail=f"{probe.sqlite_version} (minimum 3.37.0)",
            remediation=None
            if sqlite_ok
            else "Use a Python 3.12 build linked against SQLite >= 3.37.0 for STRICT tables.",
        )
    )

    for pkg_name, install_hint in (
        ("PIL", "pip install Pillow"),
        ("pytesseract", "pip install pytesseract"),
    ):
        try:
            mod = probe.import_module(pkg_name)
            mod_ver = getattr(mod, "__version__", "installed")
            checks.append(
                DoctorCheck(
                    name=f"package:{pkg_name}",
                    passed=True,
                    detail=str(mod_ver),
                )
            )
        except Exception as exc:
            checks.append(
                DoctorCheck(
                    name=f"package:{pkg_name}",
                    passed=False,
                    detail=f"Import failed: {exc}",
                    remediation=f"Install dependencies in your venv: {install_hint}",
                )
            )

    exe_path, exe_detail = _resolve_tesseract_executable(tesseract_cmd, probe)
    if exe_path is None:
        checks.append(
            DoctorCheck(
                name="tesseract",
                passed=False,
                detail=exe_detail,
                remediation="Install Tesseract OCR (macOS: brew install tesseract; "
                "Ubuntu/Debian: sudo apt-get install -y tesseract-ocr tesseract-ocr-eng)",
            )
        )
        checks.append(
            DoctorCheck(
                name=f"tesseract_lang:{lang}",
                passed=False,
                detail="Skipped because Tesseract executable is unavailable",
                remediation=f"Install Tesseract and language pack '{lang}'.",
            )
        )
        return checks

    try:
        ver_proc = probe.run_subprocess(
            [exe_path, "--version"],
            DEFAULT_SUBPROCESS_TIMEOUT_SECONDS,
        )
        if ver_proc.returncode == 0:
            first_line = (ver_proc.stdout or ver_proc.stderr).strip().splitlines()[0]
            checks.append(
                DoctorCheck(
                    name="tesseract",
                    passed=True,
                    detail=f"{first_line} ({exe_detail})",
                )
            )
        else:
            checks.append(
                DoctorCheck(
                    name="tesseract",
                    passed=False,
                    detail=f"tesseract --version exited with code {ver_proc.returncode}",
                    remediation="Verify your Tesseract installation or --tesseract-cmd path.",
                )
            )
    except (OSError, subprocess.SubprocessError, IndexError) as exc:
        checks.append(
            DoctorCheck(
                name="tesseract",
                passed=False,
                detail=f"Failed to run tesseract --version: {exc}",
                remediation="Verify your Tesseract installation or --tesseract-cmd path.",
            )
        )

    try:
        langs_proc = probe.run_subprocess(
            [exe_path, "--list-langs"],
            DEFAULT_SUBPROCESS_TIMEOUT_SECONDS,
        )
        if langs_proc.returncode != 0:
            checks.append(
                DoctorCheck(
                    name=f"tesseract_lang:{lang}",
                    passed=False,
                    detail=f"tesseract --list-langs exited with code {langs_proc.returncode}",
                    remediation=f"Ensure Tesseract tessdata includes '{lang}'.",
                )
            )
        else:
            raw_lines = [line.strip() for line in langs_proc.stdout.splitlines() if line.strip()]
            langs = [line for line in raw_lines if not line.lower().startswith("list of available")]
            has_lang = lang in langs
            checks.append(
                DoctorCheck(
                    name=f"tesseract_lang:{lang}",
                    passed=has_lang,
                    detail=f"available={','.join(langs) if langs else 'none'}",
                    remediation=None
                    if has_lang
                    else f"Install Tesseract '{lang}' language data "
                    f"(Ubuntu/Debian: sudo apt-get install -y tesseract-ocr-{lang}; "
                    "macOS: brew install tesseract-lang).",
                )
            )
    except (OSError, subprocess.SubprocessError) as exc:
        checks.append(
            DoctorCheck(
                name=f"tesseract_lang:{lang}",
                passed=False,
                detail=f"Failed to list Tesseract languages: {exc}",
                remediation=f"Verify Tesseract tessdata configuration for '{lang}'.",
            )
        )

    return checks


def build_parser() -> argparse.ArgumentParser:
    """Create the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="invoice-ocr",
        description="Invoice OCR & Validation CLI.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    subparsers = parser.add_subparsers(dest="command")

    doctor_parser = subparsers.add_parser(
        "doctor",
        help="Check Python, SQLite, Pillow, pytesseract, and Tesseract availability.",
    )
    doctor_parser.add_argument(
        "--tesseract-cmd",
        default=None,
        help="Optional path or command name for the Tesseract executable.",
    )
    doctor_parser.add_argument(
        "--lang",
        default=DEFAULT_OCR_LANGUAGE,
        help=f"Required Tesseract OCR language code (default: {DEFAULT_OCR_LANGUAGE}).",
    )
    return parser


def _handle_doctor(tesseract_cmd: str | None, lang: str) -> int:
    checks = run_doctor_checks(tesseract_cmd=tesseract_cmd, lang=lang)
    all_passed = True
    for check in checks:
        status = "PASS" if check.passed else "FAIL"
        print(f"[{status}] {check.name}: {check.detail}")
        if not check.passed:
            all_passed = False
            if check.remediation:
                print(f"       -> {check.remediation}")
    return 0 if all_passed else 1


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.command == "doctor":
        return _handle_doctor(
            tesseract_cmd=args.tesseract_cmd,
            lang=args.lang,
        )
    parser.print_help()
    return 0

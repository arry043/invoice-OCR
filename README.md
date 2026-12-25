# Invoice OCR & Validation CLI

A reproducible local Python CLI that converts invoice images into validated financial records, preserves raw OCR evidence, enforces exact monetary and date validation, persists unique valid invoices in SQLite, and exports a machine-readable review report.

## Assignment Scope & Current Status

This repository is being implemented phase-by-phase according to `docs/PRD.md` and `docs/IMPLEMENTATION.md`:

- **PHASE-00 (Bootstrap & Fixture Acquisition):** Implemented — Python 3.12 package configuration, secure fixture downloader with SHA-256 manifest, minimal CLI, environment `doctor`, and bootstrap tests.
- **PHASE-01 (Domain Models & Contracts):** Implemented / in progress — pure domain models, status/reason enums, OCR engine and repository protocols, and deterministic JSON serialization.
- **PHASE-02+ (OCR Adapter, Extraction, Normalization, Validation, SQLite Persistence, Pipeline, Reporting):** Not yet implemented.

## Prerequisites

- **Python:** 3.12+
- **SQLite:** >= 3.37.0 (for `STRICT` tables)
- **Tesseract OCR:** 5.x with English (`eng`) language data

### System Dependencies

```bash
# macOS
brew install tesseract

# Ubuntu/Debian
sudo apt-get update
sudo apt-get install -y tesseract-ocr tesseract-ocr-eng
```

> Note: Installation commands were verified on macOS Apple Silicon (Homebrew Tesseract 5.5.6). Ubuntu/Debian commands are provided from standard distribution packaging and have not been executed on a Linux host in this workspace.

## Python Environment & Installation

```bash
python3.12 -m venv .venv
source .venv/bin/activate

python -m pip install --upgrade pip
python -m pip install -e '.[dev]'
```

Pinned tested dependency versions are recorded in `requirements.lock.txt`.

## Fixture Acquisition

Download and verify the four original synthetic PNG fixtures into `fixtures/`:

```bash
python scripts/download_fixtures.py --output fixtures
```

This verifies HTTPS certificates, rejects non-HTTPS redirects, enforces a 30-second timeout and 10 MiB size limit, validates PNG integrity via Pillow, writes files atomically, and generates `fixtures/manifest.json` with SHA-256 checksums and image dimensions.

If the remote server is unavailable, place the four original PNG files manually into `fixtures/` and run:

```bash
python scripts/download_fixtures.py --output fixtures --verify-only
```

## Environment Verification

```bash
tesseract --version
tesseract --list-langs

python -m invoice_ocr doctor
python -m invoice_ocr --help
python -m invoice_ocr --version
```

The installed console entry point `invoice-ocr` is also available when the virtual environment is active:

```bash
invoice-ocr --help
invoice-ocr doctor
```

Use `--tesseract-cmd PATH` with `doctor` if `tesseract` is not on `PATH`, and `--lang CODE` to verify a specific OCR language pack (default: `eng`).

## Available CLI Commands

- `invoice-ocr --help` / `python -m invoice_ocr --help` — show CLI usage.
- `invoice-ocr --version` / `python -m invoice_ocr --version` — show package version.
- `invoice-ocr doctor [--tesseract-cmd PATH] [--lang eng]` — verify Python >= 3.12, SQLite >= 3.37.0, Pillow, pytesseract, Tesseract executable, and OCR language availability. Exit code `0` when all checks pass, `1` otherwise.

## Quality & Test Commands

```bash
python -m pytest
python -m ruff check .
python -m ruff format --check .
python -m mypy src
```

## Troubleshooting

- **`tesseract` not found:** Install Tesseract via Homebrew (`brew install tesseract`) or `apt-get`, or pass `--tesseract-cmd /path/to/tesseract` to `doctor`.
- **Missing `eng` language data:** Install `tesseract-ocr-eng` on Debian/Ubuntu or `tesseract-lang` on macOS if `eng` is missing.
- **SQLite version < 3.37.0:** Ensure Python 3.12 is linked against a modern SQLite library supporting `STRICT` tables.
- **Fixture download fails:** Check network connectivity or place the four original PNGs in `fixtures/` and run `python scripts/download_fixtures.py --output fixtures --verify-only`.

## Current Limitations

- Only PHASE-00 (bootstrap, fixture acquisition, `doctor` CLI) and PHASE-01 (domain models, contracts, serialization) are implemented at this stage.
- OCR execution, field extraction, financial validation, SQLite migrations/persistence, import orchestration, and report generation (`import`, `migrate`, `report`) are scheduled for subsequent phases.

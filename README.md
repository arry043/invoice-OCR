# Invoice OCR & Validation CLI

A reproducible local Python CLI that converts invoice images into validated financial records, preserves raw OCR evidence, enforces exact monetary and date validation, persists unique valid invoices in SQLite, and exports a machine-readable review report.

## Assignment Scope & Current Status

- **PHASE-00 (Bootstrap & Fixture Acquisition):** Implemented — Python 3.12 package configuration, secure fixture downloader with SHA-256 manifest, `doctor` CLI, and bootstrap tests.
- **PHASE-01 (Domain Models & Contracts):** Implemented — pure domain models, status/reason enums, OCR engine and repository protocols, and deterministic JSON serialization.
- **PHASE-02 (Discovery, Image Safety & Real OCR):** Implemented — deterministic symlink-safe discovery, bounded image loading/fingerprinting, EXIF/grayscale preprocessing, and `pytesseract` adapter.
- **PHASE-03 (Extraction & Normalization):** Implemented — anchored label extraction, Unicode vendor canonicalization, configurable date parsing, and strict `Decimal`/paise monetary grammar.
- **PHASE-04 (Validation Engine):** Implemented — pure financial validation with exact `subtotal_paise + tax_paise == total_paise` enforcement and `ValidatedInvoice` boundary.
- **PHASE-05 (Database & Migrations):** Implemented — SQLite `STRICT` schema, atomic packaged migrations with SHA-256 verification, and transactional duplicate resolution (`BEGIN IMMEDIATE`).
- **PHASE-06 (Import Orchestration & Fault Isolation):** Implemented — resilient per-file isolation, structured logging, interruption handling, and idempotent re-imports.
- **PHASE-07 (Reporting & Complete CLI):** Implemented — `doctor`, `migrate`, `import`, and `report` subcommands with atomic UTF-8 JSON report generation and regeneration.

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

If the remote server is unavailable, place the four original PNG files manually into `fixtures/` and run:

```bash
python scripts/download_fixtures.py --output fixtures --verify-only
```

## CLI Commands

### 1. Environment Doctor

```bash
python -m invoice_ocr doctor [--tesseract-cmd PATH] [--lang eng]
```

Verifies Python >= 3.12, SQLite >= 3.37.0, Pillow, pytesseract, Tesseract executable, and OCR language availability.

### 2. Database Migration

```bash
python -m invoice_ocr migrate --db data/invoices.sqlite3
```

Safely creates parent directories, applies pending packaged SQL migrations atomically, and verifies SHA-256 checksums of previously applied migrations.

### 3. Invoice Import

```bash
python -m invoice_ocr import \
  --input fixtures \
  --db data/invoices.sqlite3 \
  --report outputs/report.json \
  --date-order DMY
```

Supported options:
- `--input PATH`: Directory containing invoice images (PNG, JPEG, TIFF, WEBP).
- `--db PATH`: SQLite database file (migrations are auto-applied).
- `--report PATH` / `--output PATH`: Atomic JSON report destination.
- `--date-order {DMY,MDY,strict}`: Slash-date interpretation policy (default: `DMY`).
- `--ocr-timeout SECONDS`: Per-image OCR timeout (default: `30.0`).
- `--lang CODE`: Tesseract language code (default: `eng`).
- `--tesseract-cmd PATH`: Custom Tesseract executable path.
- `--recursive`: Recursively discover images in subdirectories.
- `--strict-exit`: Exit with code `2` if any record requires review or fails.
- `--log-level {DEBUG,INFO,WARNING,ERROR}`: Console logging level (default: `WARNING`).

### 4. Report Regeneration

```bash
python -m invoice_ocr report \
  --db data/invoices.sqlite3 \
  --run-id latest \
  --output outputs/regenerated.json
```

Reconstructs the versioned JSON report from persisted SQLite results without running OCR or reading original images.

## Exit Codes

- `0`: Command succeeded (including completed imports with `needs_review` or per-file `failed` records, unless `--strict-exit` is set).
- `1`: Fatal configuration, preflight, database, migration, or report publication failure.
- `2`: `--strict-exit` triggered by actionable review/failed records, or `argparse` usage error.
- `130`: Interrupted by user (`KeyboardInterrupt`).

If an import commits to SQLite but report publication fails, the CLI prints the `run_id` and the exact `report` recovery command so committed records are preserved.

## Architecture & Data Policies

- **Business identity:** `(vendor_key, invoice_number_key)` unique key in `invoices`. Vendor display capitalization does not create duplicates; differing amounts/dates on an existing key are routed to `needs_review` (`DUPLICATE_CONFLICT`) without overwriting the accepted invoice.
- **Source identity:** `(canonical_source_path, sha256)` in `source_scans`, kept independent from invoice identity.
- **Money & dates:** Exact integer paise (`0 <= amount <= 10^15`, `INR` only in v1) converted via `Decimal`, and `datetime.date` serialized as ISO `YYYY-MM-DD`. Missing or ambiguous values remain `null`.
- **Transactions & WAL:** `PRAGMA foreign_keys = ON`, `PRAGMA busy_timeout = 5000`, WAL mode on local disk (note: WAL requires local POSIX/Windows locking and is unsuitable for some network filesystems), and short `BEGIN IMMEDIATE` transactions (OCR never runs inside a write lock).

## Quality & Test Commands

```bash
python -m pytest -m 'not ocr'
python -m pytest -m ocr
python -m ruff check .
python -m ruff format --check .
python -m mypy src
```

# Invoice OCR & Validation CLI

A local Python CLI that converts invoice images into validated, auditable SQLite records, preserves raw OCR evidence, enforces exact monetary and date validation, prevents duplicate logical invoices across repeated imports, and exports deterministic JSON review reports.

## Overview & Capabilities

- **Local Tesseract OCR:** Runs single-pass local Tesseract OCR (`eng`, `--psm 6`) on PNG, JPEG, TIFF, and WebP images without cloud APIs or LLMs.
- **Seven-Field Extraction:** Anchored label extraction for `invoice_number`, `vendor`, `invoice_date`, `currency`, `subtotal`, `tax`, and `total`.
- **Exact Financial Validation:** `Decimal`-to-integer paise conversion (`INR` v1), strict calendar date parsing, and exact `subtotal_paise + tax_paise == total_paise` checks.
- **Honest Uncertainty Handling:** Missing, malformed, ambiguous, or conflicting fields are routed to `needs_review` with structured reason codes and raw evidence preserved.
- **Duplicate-Safe SQLite Persistence:** `STRICT` tables, `UNIQUE(vendor_key, invoice_number_key)`, `BEGIN IMMEDIATE` transactions, and independent source scan provenance.
- **Fault Isolation & Repeatable Imports:** Per-file errors are isolated and recorded as `failed` without halting remaining files; re-importing an unchanged directory inserts zero new invoices.

## Architecture

```text
Invoice images (PNG / JPEG / TIFF / WEBP)
      ↓
Safe image loading & SHA-256 fingerprinting (discovery.py, imaging.py)
      ↓
Local Tesseract OCR (ocr.py)
      ↓
Anchored label extraction (extraction.py)
      ↓
Strict date, money & identity normalization (normalization.py)
      ↓
Exact financial validation (validation.py)
      ↓
Transactional SQLite persistence (database.py, repository.py)
      ↓
Auditable JSON report (reporting.py, serialization.py)
```

Invalid or ambiguous candidates never construct a `ValidatedInvoice` and are routed to `needs_review`. Pre-OCR or OCR execution failures are isolated per file and recorded as `failed`.

## Quick Start

Install Tesseract OCR (`eng` language data) first before running `doctor` or `import`:

```bash
# macOS
brew install tesseract

# Ubuntu / Debian (unverified locally)
sudo apt-get update && sudo apt-get install -y tesseract-ocr tesseract-ocr-eng
```

Then clone the repository, set up Python 3.12, and run the CLI:

```bash
git clone https://github.com/arry043/invoice-OCR.git
cd invoice-OCR

python3.12 -m venv .venv
source .venv/bin/activate

python -m pip install -e '.[dev]'

python -m invoice_ocr doctor

python -m invoice_ocr import \
  --input fixtures \
  --db data/invoices.sqlite3 \
  --report outputs/first-import.json \
  --date-order DMY
```

## Technology Stack

- **Python:** 3.12+
- **OCR:** Tesseract 5.x (`eng`) via `pytesseract`
- **Imaging:** `Pillow`
- **Persistence:** Standard-library `sqlite3` (SQLite `>= 3.37.0` for `STRICT` tables)
- **Quality & Testing:** `pytest`, `pytest-cov`, `ruff`, `mypy`

## Prerequisites & System Installation

- Python 3.12+
- SQLite >= 3.37.0
- Tesseract OCR with English (`eng`) language data

### macOS (verified on Apple Silicon)

```bash
brew install tesseract
tesseract --version
tesseract --list-langs
```

### Ubuntu / Debian (unverified locally; standard distribution packages)

```bash
sudo apt-get update
sudo apt-get install -y tesseract-ocr tesseract-ocr-eng
tesseract --version
tesseract --list-langs
```

## Python Environment Setup

```bash
python3.12 -m venv .venv
source .venv/bin/activate

python -m pip install --upgrade pip
python -m pip install -e '.[dev]'

python -m invoice_ocr doctor
```

Tested dependency versions are pinned in `requirements.lock.txt` (generated via `python -m pip freeze --exclude-editable > requirements.lock.txt`).

## Fixture Acquisition

The four original synthetic PNG fixtures are stored in `fixtures/` with their SHA-256 manifest at `fixtures/manifest.json`:

- `https://thenightmarketer.com/client/hiring/fixtures/invoice-101.png`
- `https://thenightmarketer.com/client/hiring/fixtures/invoice-102.png`
- `https://thenightmarketer.com/client/hiring/fixtures/invoice-101-copy.png`
- `https://thenightmarketer.com/client/hiring/fixtures/invoice-103-review.png`

To re-download or verify them:

```bash
python scripts/download_fixtures.py --output fixtures
# Or verify manually placed PNGs offline:
python scripts/download_fixtures.py --output fixtures --verify-only
```

## Usage

### 1. Database Migration

`import` auto-applies pending migrations, or you can run migrations explicitly:

```bash
python -m invoice_ocr migrate --db data/invoices.sqlite3
```

### 2. First Import

```bash
python -m invoice_ocr import \
  --input fixtures \
  --db data/invoices.sqlite3 \
  --report outputs/first-import.json \
  --date-order DMY
```

### 3. Repeat Import

```bash
python -m invoice_ocr import \
  --input fixtures \
  --db data/invoices.sqlite3 \
  --report outputs/second-import.json \
  --date-order DMY
```

Re-importing the unchanged directory inserts zero new invoices and zero new source scans.

### 4. Report Regeneration

Regenerate a JSON report from persisted database results without running OCR or reading image files:

```bash
python -m invoice_ocr report \
  --db data/invoices.sqlite3 \
  --run-id latest \
  --output outputs/regenerated.json
```

If an import commits to SQLite but report publication fails, the CLI prints the `run_id` and exact `report` recovery command.

## Sample Results & Report Interpretation

Verified sample outputs from `data/acceptance.sqlite3` are committed at [`examples/first-import.json`](examples/first-import.json) and [`examples/second-import.json`](examples/second-import.json) (detailed in [`docs/ACCEPTANCE_REPORT.md`](docs/ACCEPTANCE_REPORT.md)):

- **First import:** `discovered=4, inserted=2, duplicate=1, already_imported=0, needs_review=1, failed=0`
- **Second import:** `discovered=4, inserted=0, duplicate=0, already_imported=3, needs_review=1, failed=0`

### Dispositions vs. Validation Status

- **Validation status:** `valid`, `invalid`, or `not_evaluated`.
- **Persistence disposition:**
  - `inserted`: New logical invoice persisted in `invoices`.
  - `duplicate`: New source scan matching an existing invoice's canonical key and payload.
  - `already_imported`: Unchanged `(source_path, sha256)` previously accepted for the same invoice.
  - `needs_review`: Missing/ambiguous/mismatched fields, or a mathematically valid scan whose payload conflicts with an existing invoice (`DUPLICATE_CONFLICT`).
  - `failed`: Pre-OCR file/image error or OCR execution/timeout failure.

## Data Model, Identity & Integrity

- **Six SQLite `STRICT` tables:** `invoices`, `import_runs`, `source_scans`, `scan_attempts`, `scan_results`, `schema_migrations`.
- **Business key:** `UNIQUE(vendor_key, invoice_number_key)` on `invoices`. Vendor display capitalization does not create duplicates, and identical invoice numbers across different vendors are allowed. *(Limitation: vendor names are not globally unique legal identifiers.)*
- **Source identity:** `(canonical_absolute_path, sha256)` in `source_scans`, kept separate from logical invoice identity.
- **Money & dates:** Monetary amounts are parsed via `Decimal` into integer paise (`0 <= amount <= 10^15`, `INR` v1) with exact `subtotal_paise + tax_paise = total_paise` enforced in both Python and SQL `CHECK` constraints. Slash dates default to `--date-order DMY` (`MDY` and `strict` also supported).
- **Transactions & WAL:** `PRAGMA foreign_keys = ON`, `PRAGMA busy_timeout = 5000`, WAL mode on local disk, and short `BEGIN IMMEDIATE` transactions.

## Exit Codes

| Code | Meaning |
|---:|---|
| `0` | Success (including completed imports with `needs_review` or per-file `failed` records) |
| `1` | Fatal configuration, preflight, database, migration, or report publication failure |
| `2` | `--strict-exit` triggered by actionable records, or `argparse` usage error |
| `130` | Interrupted by user (`KeyboardInterrupt`) |

## Testing & Quality Checks

```bash
python -m pytest -m 'not ocr'
python -m pytest -m ocr
python -m pytest -m 'not ocr' --cov=invoice_ocr --cov-branch --cov-report=term-missing
python -m ruff check .
python -m ruff format --check .
python -m mypy src/invoice_ocr
```

Latest verified local run: `144` deterministic tests passed, `2` real OCR tests passed (`90.70%` statement coverage, `82.45%` branch coverage, `88.83%` combined).

## Future Extensions

- **Human correction:** Store immutable correction events referencing the original `scan_results` row without overwriting `scan_attempts.raw_ocr_text`, re-run `validate_invoice`, and resolve transactionally.
- **OCR retry:** Bounded retry (`max_ocr_attempts`) is exposed in `pipeline.run_import` for recoverable OCR failures while preserving all attempts.

## Known Limitations

- Tesseract 5.5.6 recognized `11?0.00` in `invoice-103-review.png` as `1170.00`; validation still routed the invoice to `needs_review` via `MISSING_FIELD` and `TOTAL_MISMATCH`.
- Only `INR`, single-frame images (PNG/JPEG/TIFF/WEBP), and anchored `Label: Value` layouts are supported in v1.
- WAL mode requires local filesystem locking and is unsuitable for some network-mounted storage.
- Abrupt process termination can leave an `import_runs` row in `running` state.

## Troubleshooting

- **`tesseract` not found / missing `eng`:** Install Tesseract and `eng` data or pass `--tesseract-cmd PATH`.
- **Fixture download fails:** Place the 4 original PNGs in `fixtures/` and run `python scripts/download_fixtures.py --output fixtures --verify-only`.
- **Migration checksum mismatch:** Do not edit applied migration files under `src/invoice_ocr/migrations/`; create a new numbered migration instead.
- **Report write fails:** Re-run `python -m invoice_ocr report --db <db> --run-id <run_id> --output <path>`.

## Engineering Experience

See [`EXPERIENCE.md`](EXPERIENCE.md).

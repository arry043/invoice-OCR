# Acceptance Verification Report

## 1. Environment

- **Operating system:** Darwin 27.3.0 (macOS Apple Silicon `arm64`)
- **Python:** `3.12.14`
- **SQLite (via Python 3.12 `sqlite3`):** `3.54.1`
- **Tesseract:** `5.5.6` (`/opt/homebrew/bin/tesseract`)
- **OCR language:** `eng` (`eng`, `osd` installed)
- **Application version:** `0.1.0`
- **Key dependencies:** `Pillow==13.0.0`, `pytesseract==0.3.13`, `pytest==9.2.0`, `pytest-cov==7.1.0`, `ruff==0.17.8`, `mypy==2.5.0`

## 2. Fixture Verification

| Filename | Source URL | Dimensions | Size (bytes) | SHA-256 | Status |
|---|---|---|---:|---|---|
| `invoice-101-copy.png` | `https://thenightmarketer.com/client/hiring/fixtures/invoice-101-copy.png` | `1000x660` | 31199 | `0a1ab137d9830cab38378b364554f1a232466a3622b4575463551c13c8ddc1c2` | Verified PNG |
| `invoice-101.png` | `https://thenightmarketer.com/client/hiring/fixtures/invoice-101.png` | `1000x660` | 30680 | `9bf161d252777f970072379dec312b080e54b1263272395dbb9ed3612c0b38ca` | Verified PNG |
| `invoice-102.png` | `https://thenightmarketer.com/client/hiring/fixtures/invoice-102.png` | `1000x660` | 27921 | `12bd2a740feb5573ac69414f5ac1d28fe344fe3062875478dfcff64f891c531c` | Verified PNG |
| `invoice-103-review.png` | `https://thenightmarketer.com/client/hiring/fixtures/invoice-103-review.png` | `1000x660` | 28469 | `220bbf4b48801265b05ea44e8a1c115a6e33714a9cf1502c9d96f97c344eb020` | Verified PNG |

## 3. Test & Static Analysis Verification

- `python -m ruff check .` -> exit `0` (All checks passed)
- `python -m ruff format --check .` -> exit `0` (47 files formatted)
- `python -m mypy src/invoice_ocr` -> exit `0` (0 issues)
- `python -m pytest -m 'not ocr' --cov=invoice_ocr --cov-branch --cov-report=term-missing` -> exit `0`: `144 passed, 2 deselected`; `90.70%` statement coverage (`1512/1667`), `82.45%` branch coverage (`404/490`), `88.83%` combined.
- `python -m pytest -m ocr -v` -> exit `0`: `2 passed, 144 deselected`

## 4. Acceptance Imports (`data/acceptance.sqlite3`)

### First Import
- **Command:** `python -m invoice_ocr import --input fixtures --db data/acceptance.sqlite3 --report examples/first-import.json --date-order DMY`
- **Exit code:** `0`
- **Run ID:** `72a88419d18b45b9`
- **Summary:** `discovered=4, processed=4, inserted=2, duplicate=1, already_imported=0, needs_review=1, failed=0`
- **Report:** `examples/first-import.json`

### Second Import
- **Command:** `python -m invoice_ocr import --input fixtures --db data/acceptance.sqlite3 --report examples/second-import.json --date-order DMY`
- **Exit code:** `0`
- **Run ID:** `d816ab98861c4821`
- **Summary:** `discovered=4, processed=4, inserted=0, duplicate=0, already_imported=3, needs_review=1, failed=0`
- **Report:** `examples/second-import.json`

## 5. Database Verification (`data/acceptance.sqlite3`)

- `invoices`: `2` rows (`TNM-101` for `acme office supplies`: `120050 + 21609 = 141659`; `TNM-102` for `beta print studio`: `150000 + 27000 = 177000`; all monetary columns `typeof(...) == 'integer'`).
- `source_scans`: `4` rows. Both `invoice-101-copy.png` (`inserted`) and `invoice-101.png` (`duplicate`) link to `invoice_id = 1`.
- `import_runs`: `2` rows (`completed`).
- `scan_attempts`: `8` rows (4 per run under default re-OCR policy).
- `scan_results`: `8` rows.
- `schema_migrations`: `1` row (version `1`).
- `PRAGMA integrity_check;` -> `ok`
- `PRAGMA foreign_key_check;` -> `[]` (0 violations)

## 6. Review Verification & Known OCR Limitation

Raw OCR output for `invoice-103-review.png` (Tesseract 5.5.6, `--psm 6`, `eng`):

```text
SYNTHETIC TEST INVOICE
Invoice: TNM-103
Vendor: Gamma Paper Co
Date: [not supplied]
Currency: INR
Subtotal: 1000.00

Tax: 180.00

Total: 1170.00
```

- **Discrepancy:** The source image prints `11?0.00`, which Tesseract 5.5.6 recognized as `1170.00`.
- **Outcome:** Raw text was preserved unmodified. Validation rejected `invoice-103-review.png` with two independent reasons: `MISSING_FIELD` (`invoice_date`, evidence `[not supplied]`) and `TOTAL_MISMATCH` (`total`, evidence `117000`, expected `118000`). No row was inserted into `invoices`.

# Assignment Submission — Invoice OCR & Validation CLI

- **Applicant:** Mohd Arif Ansari
- **Applied Role:** Junior Python Developer – Data Digitization & Automation
- **GitHub Repository:** https://github.com/arry043/invoice-OCR
- **Submission Archive:** `Mohd-Arif-Ansari-Invoice-OCR-Assignment.zip`
- **Time Spent:** Approximately 5 hours (exceeding the suggested 2-hour timebox to implement full SQLite `STRICT` constraints, atomic migrations, concurrency tests, and verification)
- **AI-Assisted Development Tools:** ChatGPT and Antigravity

## Project Summary

A local Python 3.12 CLI (`invoice-ocr`) that extracts seven required invoice fields from synthetic invoice images using local Tesseract OCR, normalizes dates (`DMY`/`MDY`/`strict`) and monetary values (`Decimal` -> exact integer paise), validates exact `subtotal_paise + tax_paise == total_paise` arithmetic, persists unique valid invoices in SQLite `STRICT` tables, isolates per-file failures, and exports auditable JSON reports.

## Setup & Test Commands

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

python -m pytest -m 'not ocr'
python -m pytest -m ocr
```

## Actual Acceptance Results

- **First import (`data/final-acceptance.sqlite3`):** `discovered=4, inserted=2, duplicate=1, already_imported=0, needs_review=1, failed=0` (exit `0`).
- **Second import (same DB & fixtures):** `discovered=4, inserted=0, duplicate=0, already_imported=3, needs_review=1, failed=0` (exit `0`).
- **Database integrity:** `invoices=2`, `source_scans=4`, `scan_results=8`, `PRAGMA integrity_check=ok`, `PRAGMA foreign_key_check=[]`.
- **Automated tests:** `144` deterministic tests passed + `2` real OCR tests passed (`90.70%` statement coverage, `82.45%` branch coverage).

## Duplicate Key, Assumptions & Known Limitations

- **Business key:** `UNIQUE(vendor_key, invoice_number_key)` (canonical NFKC casefolded vendor + casefolded invoice number). Vendor capitalization does not create duplicates; differing amounts/dates on an existing key route to `needs_review` (`DUPLICATE_CONFLICT`) without overwriting.
- **Assumptions:** `INR` only in v1; slash dates default to `DMY` (`--date-order DMY`); single-frame images only.
- **Known OCR limitation:** On `invoice-103-review.png`, Tesseract 5.5.6 recognized `11?0.00` as `1170.00`. Raw text was preserved unmodified, and validation routed it to `needs_review` via `MISSING_FIELD` (`[not supplied]`) and `TOTAL_MISMATCH` (`100000 + 18000 != 117000`).
- **Unfinished / out-of-scope:** Human correction UI, multi-page PDF/TIFF, and non-INR currencies are documented as future extensions.

## AI Usage Disclosure

I used ChatGPT and Antigravity for requirements analysis, implementation assistance, debugging, test development, and documentation. The assignment took approximately five hours, exceeding the suggested two-hour timebox. The submission includes automated tests, local OCR execution results, and database integrity verification. I am available to explain the implementation and make changes during a technical walkthrough.

## Engineering Experience

See [`EXPERIENCE.md`](EXPERIENCE.md) for a verified backend/database issue from my FoodTalab project.

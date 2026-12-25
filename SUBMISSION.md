# Assignment Submission — Invoice OCR & Validation CLI

- **Applicant Name:** Mohd Arif Ansari
- **Applied Role:** `[USER_CONFIRMATION_REQUIRED: exact role title from job posting]`
- **Package / Archive:** `Mohd-Arif-Ansari-Invoice-OCR-Assignment.zip` (or repository)

## Project Summary

A local Python 3.12 CLI (`invoice-ocr`) that extracts seven required invoice fields from synthetic invoice images using local Tesseract OCR, normalizes dates (`DMY`/`MDY`/`strict`) and monetary values (`Decimal` -> exact integer paise), validates exact `subtotal_paise + tax_paise == total_paise` arithmetic, persists unique valid invoices in SQLite `STRICT` tables, isolates per-file failures, and exports auditable JSON reports.

## Setup & Test Commands

```bash
brew install tesseract                    # macOS (or apt-get install tesseract-ocr tesseract-ocr-eng on Ubuntu)
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
python -m invoice_ocr doctor
python -m invoice_ocr import --input fixtures --db data/invoices.sqlite3 --report outputs/report.json
python -m pytest -m 'not ocr'
python -m pytest -m ocr
```

## Actual Acceptance Results (`data/final-acceptance.sqlite3`)

- **First import (`4f400fbd80634df3`):** `discovered=4, inserted=2, duplicate=1, already_imported=0, needs_review=1, failed=0` (exit `0`).
- **Second import (`6b49793918a7413f`):** `discovered=4, inserted=0, duplicate=0, already_imported=3, needs_review=1, failed=0` (exit `0`).
- **Database integrity:** `invoices=2`, `source_scans=4`, `scan_results=8`, `PRAGMA integrity_check=ok`, `PRAGMA foreign_key_check=[]`.
- **Tests:** `144` deterministic tests passed + `2` real OCR tests passed (`90.70%` statement coverage, `82.45%` branch coverage).

## Duplicate Key & Assumptions

- **Business key:** `UNIQUE(vendor_key, invoice_number_key)` (canonical NFKC casefolded vendor + casefolded invoice number). Vendor capitalization does not create duplicates; differing amounts/dates on an existing key route to `needs_review` (`DUPLICATE_CONFLICT`) without overwriting.
- **Assumptions:** `INR` only in v1; slash dates default to `DMY` (`--date-order DMY`); single-frame images only.
- **Known OCR limitation:** On `invoice-103-review.png`, Tesseract 5.5.6 recognized `11?0.00` as `1170.00`. Raw text was preserved unmodified, and validation routed it to `needs_review` via `MISSING_FIELD` (`[not supplied]`) and `TOTAL_MISMATCH` (`100000 + 18000 != 117000`).

## Time Spent & AI Disclosure

- **Time spent:** `[USER_CONFIRMATION_REQUIRED: approximate active applicant hours]` (AI-assisted implementation and verification executed across `2026-12-25`).
- **AI disclosure:** I used AI-assisted development tools and technical documentation during requirements planning, implementation, debugging, test development, and code review. The submitted project was verified through local OCR execution, automated tests, and SQLite integrity checks. I am available to explain the implementation and make changes during a technical walkthrough.

## Engineering Experience

See [`EXPERIENCE.md`](EXPERIENCE.md) *(draft awaiting applicant confirmation of a specific prior project/database incident)*.

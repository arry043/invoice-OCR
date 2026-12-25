# PRD — Invoice OCR & Validation CLI

Version 1.0 | Status: proposed implementation specification | Target: hiring assessment

## 1. Purpose and scope
Build a reproducible local Python CLI that converts invoice images into validated financial records, preserves OCR evidence, persists unique valid invoices and exports a machine-readable review report. Prioritize correctness, auditability and repeatability over framework complexity. The supplied four synthetic invoices are acceptance fixtures, not runtime lookup data.

### Goals
- Perform real local OCR on every newly encountered scan; preserve raw text and filename even for rejected records.
- Extract invoice number, vendor, date, currency, subtotal, tax and total; normalize without guessing.
- Persist only valid financial records; retain every scan, including duplicate and invalid scans.
- Isolate individual image failures; produce deterministic, inspectable reports.
- Provide installation, migration, test and execution instructions and genuine personal engineering experience.

### Non-goals
Web UI, hosted API, authentication, LLM extraction, arbitrary invoice layouts, line-item extraction, tax-rate inference, currency conversion, distributed workers and automatic correction. Human correction is an extension point, not a required feature.

## 2. Technology and operating assumptions
Python 3.12, Tesseract 5.x with English language data, pytesseract, Pillow, argparse, dataclasses, Decimal, sqlite3, pytest, Ruff and mypy. JSON is the canonical report format. No network access is required during import. Support macOS and Linux first; document Windows executable configuration if tested. Use a virtual environment and pinned tested dependencies. SQLite is sufficient for a single local writer; avoid ORM and service overhead.

INR is the supported currency for v1; other currencies require explicit scale rules and enter review until supported. Nonnegative invoice amounts only; credit notes are outside scope. Slash dates use an explicitly documented DMY input policy for these Indian fixtures; ISO dates are supported. This is an assumption, not a universal date inference. Provide `--date-order DMY|MDY|strict` (default DMY); strict rejects slash dates where both interpretations are valid and differ. Do not infer missing dates from filenames, timestamps or other invoices.

## 3. Fixture acceptance matrix
Values below are manually inspected expectations from the supplied images, not OCR output. Verify original downloaded filenames and bytes during implementation; uploaded previews may not be byte-identical.

| Source | Number | Vendor | Date | Currency | Subtotal paise | Tax paise | Total paise | Expected |
|---|---|---|---|---|---:|---:|---:|---|
| invoice-101.png | TNM-101 | Acme Office Supplies | 2026-10-01 | INR | 120050 | 21609 | 141659 | valid |
| invoice-101-copy.png | TNM-101 | ACME OFFICE SUPPLIES | 2026-10-01 (DMY) | INR | 120050 | 21609 | 141659 | duplicate |
| invoice-102.png | TNM-102 | Beta Print Studio | 2026-10-02 | INR | 150000 | 27000 | 177000 | valid |
| invoice-103-review.png | TNM-103 | Gamma Paper Co | null | INR | 100000 | 18000 | null | needs_review |

TNM-103 contains `[not supplied]` and `11?0.00`. Record both missing date and ambiguous total. Never fill the total using arithmetic. On an empty database expect two invoice rows, four distinct source observations, one duplicate outcome and one review outcome. Which valid TNM-101 scan is inserted first depends on discovery order; define deterministic lexical ordering and do not assert a specific winner unless ordering is specified. Second identical import: zero new invoice rows, no new source identities, four new run observations if using run history. Preserve the original review reasons.

## 4. Functional requirements
| ID | Requirement | Acceptance |
|---|---|---|
| FR-01 | Discover supported files | Stable sorted order; case-insensitive PNG/JPEG/TIFF/WEBP; regular files only; no symlink traversal; nonrecursive default |
| FR-02 | OCR | Real Tesseract call, timeout, raw text persisted; no fixture-specific branches |
| FR-03 | Extract fields | Anchored label matching; retain original tokens, candidates and evidence |
| FR-04 | Normalize | ISO dates, exact integer paise, canonical identity keys; reject malformed tokens |
| FR-05 | Validate | All seven fields required; exact subtotal + tax = total; collect all independent issues |
| FR-06 | Persist | Atomic invoice and scan linkage; database unique key and constraints |
| FR-07 | Deduplicate | Same identity and same normalized payload links scan; differing payload goes to review |
| FR-08 | Report | One result per discovered file, raw OCR or reference, normalized values, reasons, status and counts |
| FR-09 | Fault isolation | Corrupt image, timeout or extraction failure does not prevent processing remaining files |
| FR-10 | Repeatability | Reimport never duplicates invoice or source identities; run history remains auditable |
| FR-11 | Reproducibility | README, dependency lock, migrations, tests, actual generated sample report and CI |

## 5. Pipeline and module boundaries
`discover → fingerprint → decode/preprocess → OCR → parse → normalize → validate → persist → report`.

Use dependency injection for OCR engine and repository in the orchestrator. Parser and validator are pure functions. OCR returns text, engine version, configuration and optional token confidence; retain exact engine output, not cleaned text. Preprocessing operates on a copy (EXIF orientation, grayscale, optional contrast); never modify input. Use one primary OCR attempt (`--psm 6`, English) and a bounded configurable fallback only when justified; preserve each attempt separately. Confidence is a heuristic, not proof; suspicious required tokens or conflicting OCR attempts require review. Do not choose a candidate just because arithmetic balances. Set image byte/pixel limits, OCR timeout and maximum attempts; reject unsupported multi-page TIFF rather than silently ignoring pages.

### Parsing rules
Match anchored labels case-insensitively: Invoice / Invoice No / Invoice Number; Vendor; Date / Invoice Date; Currency; Subtotal / Sub Total; Tax; Total / Grand Total. Split at the first colon; preserve full value. Ensure Total never matches Subtotal. Whitespace around labels is allowed. Missing, blank or explicit placeholders are missing. Repeated labels with conflicting values are ambiguous; identical normalized candidates may be accepted with evidence. No positional guesses or cross-file recovery. Unknown lines are preserved in OCR text but not mapped to required fields.

### Normalization rules
- Invoice number: trim, normalize case for identity; preserve display token. Accept documented ASCII alphanumeric identifiers with internal hyphens/slashes; reject questionable characters instead of silently removing them.
- Vendor: preserve display text; identity uses Unicode NFKC, whitespace collapse and casefold. Do not remove legal suffixes or punctuation or use fuzzy matching.
- Date: strict calendar parsing of YYYY-MM-DD or configured slash format with four-digit year. Invalid dates and ambiguous strict-mode dates are review issues.
- Currency: uppercase explicit INR; never infer from locale or amount.
- Money: validate entire token before removing grouping separators. Accept ungrouped digits or valid western comma grouping, optional one/two fractional digits; reject malformed grouping, scientific notation, signs, unknown glyphs and excess precision. Convert via Decimal and exact multiplication by 100, never float or rounding. Bound each amount to 10^15 paise to keep addition within SQLite signed integer range. Zero is valid; null is not zero.
- Preserve raw field tokens, normalized values or null, candidate list and reasons. No automatic O→0 or ?→8 substitutions.

### Validation reason contract
Stable codes with field, message and optional evidence: MISSING_FIELD, AMBIGUOUS_FIELD, INVALID_IDENTIFIER, INVALID_DATE, AMBIGUOUS_DATE, UNSUPPORTED_CURRENCY, INVALID_AMOUNT, AMBIGUOUS_AMOUNT, AMOUNT_OUT_OF_RANGE, TOTAL_MISMATCH, LOW_CONFIDENCE, DUPLICATE_CONFLICT, OCR_FAILED, IMAGE_INVALID, FILE_READ_FAILED, STORAGE_FAILED. Arithmetic runs only if all three amounts parsed; exact equality, no tolerance. Record every independently detectable issue. An OCR execution error is `failed`, not a valid invoice; include it in the report's actionable review collection.

## 6. Identity, data model and integrity
Business key: `(vendor_key, invoice_number_key)` unique. Invoice numbers may repeat across vendors; case and whitespace variations should not create duplicates. Date is not part of the key because conflicting dates for the same invoice should be flagged, not inserted. Assumes a vendor does not reuse invoice numbers; real-world extension uses verified vendor ID and fiscal numbering namespace. Compare currency, ISO date and all three amounts when key exists; if any differ, preserve existing invoice unchanged and flag conflict. Do not use image hash as invoice identity.

### Proposed schema (implement as versioned SQL)
```sql
CREATE TABLE invoices (
 id INTEGER PRIMARY KEY,
 vendor TEXT NOT NULL CHECK(length(trim(vendor)) > 0),
 vendor_key TEXT NOT NULL,
 invoice_number TEXT NOT NULL CHECK(length(trim(invoice_number)) > 0),
 invoice_number_key TEXT NOT NULL,
 invoice_date TEXT NOT NULL CHECK(length(invoice_date)=10),
 currency TEXT NOT NULL CHECK(currency='INR'),
 subtotal_paise INTEGER NOT NULL CHECK(subtotal_paise BETWEEN 0 AND 1000000000000000),
 tax_paise INTEGER NOT NULL CHECK(tax_paise BETWEEN 0 AND 1000000000000000),
 total_paise INTEGER NOT NULL CHECK(total_paise BETWEEN 0 AND 1000000000000000),
 created_at TEXT NOT NULL,
 UNIQUE(vendor_key, invoice_number_key),
 CHECK(subtotal_paise + tax_paise = total_paise)
) STRICT;
CREATE TABLE import_runs (
 id TEXT PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT,
 input_root TEXT NOT NULL, config_json TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('running','completed','failed'))
) STRICT;
CREATE TABLE source_scans (
 id INTEGER PRIMARY KEY, source_path TEXT NOT NULL, sha256 TEXT NOT NULL,
 first_seen_at TEXT NOT NULL,
 UNIQUE(source_path, sha256)
) STRICT;
CREATE TABLE scan_attempts (
 id INTEGER PRIMARY KEY,
 run_id TEXT NOT NULL REFERENCES import_runs(id),
 scan_id INTEGER REFERENCES source_scans(id),
 source_filename TEXT NOT NULL, source_path TEXT NOT NULL,
 attempt_no INTEGER NOT NULL CHECK(attempt_no > 0),
 engine TEXT, config_json TEXT, raw_ocr_text TEXT,
 error_json TEXT,
 UNIQUE(run_id, source_path, attempt_no)
) STRICT;
CREATE TABLE scan_results (
 id INTEGER PRIMARY KEY,
 run_id TEXT NOT NULL REFERENCES import_runs(id),
 scan_id INTEGER REFERENCES source_scans(id),
 invoice_id INTEGER REFERENCES invoices(id),
 source_path TEXT NOT NULL, source_filename TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('inserted','duplicate','already_imported','needs_review','failed')),
 extracted_json TEXT NOT NULL, reasons_json TEXT NOT NULL,
 UNIQUE(run_id, source_path),
 CHECK((status IN ('inserted','duplicate','already_imported') AND invoice_id IS NOT NULL AND scan_id IS NOT NULL)
 OR (status IN ('needs_review','failed') AND invoice_id IS NULL))
) STRICT;
CREATE INDEX idx_results_scan ON scan_results(scan_id);
CREATE INDEX idx_results_invoice ON scan_results(invoice_id);
CREATE INDEX idx_results_run_status ON scan_results(run_id,status);
```
Use SQLite >=3.37 for STRICT tables. Application validates real calendar dates and nonempty keys. Enable foreign keys on every connection, busy timeout, WAL on local filesystem; parameterize all queries. Maintain `schema_migrations(version, applied_at, checksum)`. Migrations are atomic and reject modified applied migrations.

Source identity is canonical absolute path plus SHA-256 of actual processed bytes; same bytes at another path retain distinct provenance, changed bytes at same path create a new identity. Use one bounded byte snapshot for hash and decode to avoid race. Unreadable files can have null scan_id but must have run result with filename and failure reason. Store OCR attempts before financial persistence; keep evidence even if financial transaction rolls back. Use BEGIN IMMEDIATE around lookup, comparison, insert/link and result; unique constraint is final guard. Roll back on failure; record failed outcome separately when database is writable. Do not use INSERT OR REPLACE. Existing successful source + same business payload yields already_imported; a new source with matching payload yields duplicate. Re-OCR on each run by default for simplicity and auditable engine changes; no cache required. If previously accepted scan now disagrees, flag review and preserve historical invoice.

## 7. CLI contract
```bash
python -m invoice_ocr doctor
python -m invoice_ocr migrate --db data/invoices.sqlite3
python -m invoice_ocr import --input fixtures --db data/invoices.sqlite3 --report outputs/report.json --date-order DMY
python -m invoice_ocr report --db data/invoices.sqlite3 --run-id latest --output outputs/report.json
```
Optional flags: `--ocr-timeout 30`, `--lang eng`, `--tesseract-cmd PATH`, `--recursive`, `--strict-exit`, `--log-level INFO`. Doctor verifies Tesseract, language data, SQLite version. Import auto-applies migrations or clearly requires migrate; choose auto-apply and document. Validate paths before processing; exclude output directories from discovery. No files found is a usage error. Exit 0 for completed run including review/individual failures; strict-exit returns 2 for any actionable record; 1 for fatal configuration/storage/report failure; argparse usage errors 2. Document distinction. If DB cannot persist evidence, do not claim success; abort or produce best-effort failure report and exit 1. Report regeneration reads persisted run results without OCR.

## 8. Report contract
JSON schema version 1; UTF-8; stable ordering; atomic write via temporary sibling and os.replace. Include run ID, UTC timestamps, input root, OCR version/config, summary and records. Each record: source_filename, source_path, sha256 (nullable), scan_id, invoice_id, status, validation (`valid`, `invalid`, `not_evaluated`), raw_ocr_text (nullable), attempts, raw_fields, normalized_fields, review_reasons. Amounts use integer paise with explicit currency. `needs_review` collection contains references to review and failed records, not a second divergent copy of data. Summary counters mutually exclusive: discovered = inserted + duplicate + already_imported + needs_review + failed. Report actual observed outcomes, never fabricate expected values. No raw OCR text in routine console logs; reports/database are sensitive artifacts.

Illustrative partial record (not generated OCR output):
```json
{"source_filename":"invoice-103-review.png","status":"needs_review","validation":"invalid","normalized_fields":{"invoice_number":"TNM-103","vendor":"Gamma Paper Co","invoice_date":null,"currency":"INR","subtotal_paise":100000,"tax_paise":18000,"total_paise":null},"review_reasons":[{"code":"MISSING_FIELD","field":"invoice_date"},{"code":"AMBIGUOUS_AMOUNT","field":"total","evidence":"11?0.00"}]}
```

## 9. Nonfunctional requirements
- Correctness: no float money; no silent repairs; no invalid invoice insert; exact equality.
- Reliability: per-file isolation, bounded OCR runtime, transactional writes, recoverable reports, interrupted runs visible as running/incomplete.
- Security: no shell=True, no untrusted executable arguments, parameterized SQL, image limits, no network during import, no secrets, no real invoice data committed.
- Performance: sequential processing is sufficient; measure elapsed time on actual hardware rather than invent SLA. Bound memory by processing one image at a time.
- Maintainability: type hints, narrow modules, structured errors, no fixture-specific code, documented public functions.
- Observability: run ID, source filename, stage, outcome, reason code, duration; never log full invoice text by default.
- Privacy: local-only, document retention/deletion and protect DB/report permissions; do not claim encryption at rest unless implemented.

## 10. Acceptance and test strategy
Unit tests: valid seven fields, date variants, impossible date, strict ambiguity, grouped amounts, malformed grouping, zero tax, precision rejection, arithmetic mismatch, missing fields, conflicting labels, total/subtotal collision, unsupported currency, overflow and unknown characters. Integration tests: repeated import, different scans same invoice, same number different vendors, same key different payload, changed bytes same path, identical bytes different paths, rollback, foreign keys, concurrent uniqueness, corrupt image alongside valid, OCR timeout, report totals, regeneration, migration replay. Use fake OCR returning fixed text for deterministic tests; actual Tesseract smoke test is separate and must run on original fixtures before submission. Test count is not a substitute for coverage of requirements.

Release gate: fresh environment setup succeeds; lint/type checks/tests pass; real OCR produces expected two unique invoices and review record; second run inserts zero; all source scans and raw text traceable; database integrity_check and foreign_key_check pass; sample output generated by CLI; no fixture hardcoding; README commands verified. If OCR differs, investigate and report honestly rather than editing output.

## 11. Submission and experience note
Submit source, pyproject.toml and tested lock/requirements, SQL migrations, tests, README, original synthetic fixtures or reproducible downloader, generated first/second-run reports, optionally sample SQLite DB, and EXPERIENCE.md. Explain key tradeoffs and limitations. EXPERIENCE.md must describe a real issue personally solved, context, diagnosis, own changes, team contributions, verified outcome and lesson. Do not invent Python/database experience or metrics. If no verified example exists, state that honestly and choose an actual relevant issue with explicit language/role boundaries.

## 12. Future extensions
Human correction: immutable correction event with original scan/result, reviewer, timestamp, reason and before/after fields; rerun validation and transactional duplicate resolution; never overwrite OCR evidence. Retry: new bounded OCR attempt with explicit config and history, not silent replacement. Vendor registry, currency scale support, fiscal numbering, multi-page extraction and encryption are later work.

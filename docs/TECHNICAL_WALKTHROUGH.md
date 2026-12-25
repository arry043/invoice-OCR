# Technical Walkthrough & Interview Preparation

## 1. High-Level Architecture

The CLI follows a clean, layered pipeline with strict separation between pure domain/business logic and external I/O:

1. **Entry point (`cli.py`, `__main__.py`):** Parses `doctor`, `migrate`, `import`, and `report` subcommands via `argparse`, validates paths, wires dependencies, and maps outcomes to exit codes (`0`, `1`, `2`, `130`).
2. **Discovery (`discovery.py`):** Scans the input directory with `os.scandir` in deterministic sorted order, filtering regular files by case-insensitive extension (`.png`, `.jpg`, `.jpeg`, `.tif`, `.tiff`, `.webp`) while skipping all symlinks.
3. **Safe Image Loading (`imaging.py`):** Opens each file with `O_NOFOLLOW`, reads bounded bytes (max 25 MiB), computes SHA-256 from those exact bytes, decodes with Pillow under a 25 MP decompression-bomb limit and `n_frames == 1` check, and applies EXIF orientation + grayscale to an in-memory copy.
4. **OCR Adapter (`ocr.py`):** Implements `OCREngine` using `pytesseract.image_to_string` (`lang="eng"`, `--psm 6`, `timeout=30.0`s), preserving raw OCR text untouched and mapping timeouts/errors to `OCRAttempt`.
5. **Extraction (`extraction.py`):** Splits lines on the first colon and matches anchored, case-insensitive labels for the 7 required fields, preserving 1-based line numbers and all repeated candidates.
6. **Normalization (`normalization.py`):** Normalizes vendor (`NFC` display, `NFKC` + whitespace-collapse + `casefold()` key), invoice number (ASCII alphanumeric + `-`/`/`), calendar dates (`YYYY-MM-DD` or `DD/MM/YYYY` under `DMY`/`MDY`/`strict`), currency (`INR`), and money (`Decimal` -> exact `int` paise).
7. **Validation (`validation.py`):** Pure validator requiring all 7 fields, `INR`, bounded non-negative paise, and exact `subtotal_paise + tax_paise == total_paise`. Constructs `ValidatedInvoice` only when zero review reasons exist.
8. **Persistence (`database.py`, `repository.py`, `migrations/001_initial.sql`):** SQLite `STRICT` schema with `PRAGMA foreign_keys = ON`, `PRAGMA busy_timeout = 5000`, WAL mode, atomic `BEGIN IMMEDIATE` transactions, and `UNIQUE(vendor_key, invoice_number_key)`.
9. **Orchestration (`pipeline.py`):** Coordinates preflight, run lifecycle, per-file fault isolation, and summary derivation from committed `scan_results`.
10. **Reporting (`reporting.py`, `serialization.py`):** Builds versioned JSON reports from persisted DB rows without running OCR and writes atomically via `tempfile` + `os.replace`.

---

## 2. Interview Q&A (25+ Questions)

1. **Why Tesseract instead of a cloud OCR API?**
   The assignment requires free, local OCR with no paid services or cloud/LLM APIs, and local Tesseract keeps sensitive invoice data offline and reproducible.
2. **How does `pytesseract` work?**
   It invokes the local `tesseract` binary as a subprocess, passing the image, `--psm`, `-l` language, and timeout, and returns stdout text.
3. **How do you handle inaccurate OCR?**
   We never guess or auto-fix uncertain characters. Missing, malformed, ambiguous, or arithmetically inconsistent records are routed to `needs_review` with raw OCR text and structured `ReviewReason`s preserved.
4. **Why preserve raw OCR text?**
   For auditability and debugging: reviewers can inspect what Tesseract actually saw alongside normalized values and review reasons, and future parser improvements can be evaluated against historical evidence.
5. **How do you extract fields?**
   `extract_fields` reads line by line, splits on the first colon only, canonicalizes the label, and looks it up in an explicit `_LABEL_ALIASES` dictionary.
6. **How do you distinguish `Subtotal` from `Total`?**
   By matching the entire anchored label before the first colon (`"subtotal"`, `"sub total"`, `"sub-total"` vs. `"total"`, `"grand total"`) rather than substring matching.
7. **How do you normalize dates?**
   `normalize_date` parses `YYYY-MM-DD` and `DD/MM/YYYY` / `MM/DD/YYYY` using `datetime.date` under `DateOrderPolicy` (`DMY`, `MDY`, or `strict`), rejecting impossible dates like `2025-02-29` without falling back across formats.
8. **Why is DMY an assumption?**
   A slash date like `01/10/2026` is inherently ambiguous between Jan 10 and Oct 1; DMY is an explicit, configurable policy (`--date-order`) appropriate for Indian INR invoices rather than something OCR can prove.
9. **Why not use `float` for money?**
   Binary floating-point cannot represent many base-10 decimals exactly (e.g., `0.1 + 0.2 != 0.3`), causing rounding drift in financial totals.
10. **Why use `Decimal` during normalization?**
    `Decimal` parses exact decimal strings (after strict regex grammar validation) and multiplies by `100` without binary rounding error.
11. **Why store integer paise?**
    Integer arithmetic in Python and SQLite `INTEGER` columns is exact, fast, and enforces `subtotal_paise + tax_paise = total_paise` in SQL `CHECK` constraints without precision loss.
12. **How do you validate financial arithmetic?**
    Only when all three monetary fields parsed cleanly without prior errors, `validate_invoice` checks `subtotal_paise + tax_paise == total_paise` with zero tolerance.
13. **Why not calculate a missing total?**
    Reconstructing a missing or ambiguous total from `subtotal + tax` hides OCR/document defects and violates honest uncertainty handling (e.g., `TNM-103` has `11?0.00`).
14. **Why SQLite?**
    The application is a single-writer local CLI; SQLite is built into Python's standard library, requires no external server, and supports `STRICT` tables, `CHECK` constraints, and `BEGIN IMMEDIATE` transactions.
15. **Why use a composite duplicate key `(vendor_key, invoice_number_key)`?**
    Invoice numbers are unique per vendor, not globally across all vendors. Including amounts or dates in the unique key would allow conflicting duplicates to be inserted as separate rows.
16. **Why not use an image hash as invoice identity?**
    Two different scans of the same invoice (like `invoice-101.png` and `invoice-101-copy.png`) have different bytes and SHA-256 hashes, yet represent the same logical invoice.
17. **What happens if two vendors use the same invoice number?**
    Because `vendor_key` is part of `UNIQUE(vendor_key, invoice_number_key)`, both are allowed as distinct invoices.
18. **What happens when duplicate amounts or dates conflict?**
    The existing invoice is preserved unchanged, and the incoming scan is recorded as `needs_review` with `DUPLICATE_CONFLICT` and `invoice_id = NULL`.
19. **Why preserve duplicate scans?**
    Every physical scan is recorded in `source_scans` and `scan_results` so auditors can trace which files were processed and which invoice they linked to.
20. **How do transactions prevent duplicate insertion?**
    `persist_validated_invoice` wraps lookup, comparison, insert, and `scan_results` linkage inside `BEGIN IMMEDIATE`, backed by the database's `UNIQUE(vendor_key, invoice_number_key)` constraint.
21. **What does `BEGIN IMMEDIATE` do?**
    It acquires SQLite's write lock at transaction start rather than upgrading mid-transaction, preventing two concurrent readers from both seeing "not found" and racing to insert.
22. **Why enable foreign keys?**
    SQLite disables `FOREIGN KEY` enforcement by default per connection; `connect_sqlite` executes `PRAGMA foreign_keys = ON;` on every connection to prevent orphan references.
23. **How do database constraints complement Python validation?**
    Even if Python validation is bypassed or modified, SQLite `STRICT`, `CHECK`, `UNIQUE`, and `FOREIGN KEY` constraints reject invalid, negative, or unbalanced financial rows.
24. **How do you isolate corrupt-image failures?**
    `run_import` catches `SourceReadError` and `ImageValidationError` per file, persists a `failed` `scan_results` row with `scan_id=None`, and continues to the next file.
25. **How can reports be regenerated without OCR?**
    `invoice-ocr report` queries `import_runs`, `scan_results`, `scan_attempts`, and `source_scans` from SQLite and serializes the historical outcomes directly.
26. **How would you add human correction?**
    Add an immutable `corrections` table referencing `scan_results.id`, validate the corrected candidate through `validate_invoice`, and resolve it via `persist_validated_invoice` without overwriting `scan_attempts.raw_ocr_text`.
27. **How would you implement OCR retries?**
    `run_import` already accepts `max_ocr_attempts`; increasing it (>1) retries recoverable `FAILED`/`TIMEOUT` OCR attempts with distinct `attempt_no` rows in `scan_attempts`.
28. **How did you test the application?**
    144 deterministic unit/integration tests using fake OCR and temporary SQLite DBs, plus 2 `@pytest.mark.ocr` tests running real Tesseract on `fixtures/`, and concurrency tests with `threading.Barrier(2)`.

---

## 3. Live-Change Readiness Exercises (Stage P)

| Exercise | Target File | Target Function / Symbol | Change | Tests & Command | Edge Cases |
|---|---|---|---|---|---|
| Add label alias (e.g. `Amount Due` -> `total`) | `src/invoice_ocr/extraction.py` | `_LABEL_ALIASES` | Add `"amount due": InvoiceField.TOTAL` | `pytest tests/unit/test_extraction.py` | Avoid substring collisions |
| Add date format (e.g. `DD-MM-YYYY`) | `src/invoice_ocr/normalization.py` | `normalize_date` | Add regex + `DateOrderPolicy` branch | `pytest tests/unit/test_dates.py` | `YYYY-MM-DD` vs `DD-MM-YYYY` disambiguation |
| Change default OCR timeout | `src/invoice_ocr/config.py` | `DEFAULT_OCR_TIMEOUT_SECONDS` | Update constant | `pytest tests/unit/test_ocr.py` | Must remain `> 0` |
| Add new review reason | `src/invoice_ocr/models.py` | `ReviewReasonCode` | Add enum member | `pytest tests/unit/test_domain_models.py` | DB `reasons_json` compatibility |
| Add report metadata field | `src/invoice_ocr/reporting.py` | `build_run_report` | Add key to returned dict | `pytest tests/unit/test_reporting.py tests/integration/test_report_regeneration.py` | Must be `JsonValue` (no `float` money) |
| Add unsupported-currency test | `tests/unit/test_normalization.py` | `test_currency_normalization` | Parameterize `"EUR"` / `"GBP"` | `pytest tests/unit/test_normalization.py` | Lowercase/whitespace handling |
| Add image validation rule (e.g. min width) | `src/invoice_ocr/imaging.py` | `load_image` | Check `width < min_width` -> `ImageValidationError` | `pytest tests/unit/test_imaging.py` | Synthetic test image dimensions |

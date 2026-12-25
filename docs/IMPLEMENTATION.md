# IMPLEMENTATION — Phase-wise engineering roadmap

Version 1.0 | Companion: PRD.md | Status: implemented and verified (PHASE-00 through PHASE-09)

## Execution rules
Complete phases in order unless dependencies allow parallel work. Each phase ends with working code, tests, documentation and a focused commit. Do not mark a gate complete without running its commands and recording results. Never hardcode fixture values in production modules. Prefer straightforward typed Python over abstraction for its own sake. Track actual blockers and deviations in IMPLEMENTATION.md. No fabricated benchmark, test count or OCR result.

## Target repository
```text
invoice-ocr-cli/
├── PRD.md
├── IMPLEMENTATION.md
├── README.md
├── EXPERIENCE.md
├── pyproject.toml
├── requirements.lock.txt
├── .gitignore
├── .github/workflows/ci.yml
├── scripts/download_fixtures.py
├── fixtures/                 # four synthetic originals
├── src/invoice_ocr/
│   ├── __init__.py
│   ├── __main__.py
│   ├── cli.py
│   ├── config.py
│   ├── models.py
│   ├── discovery.py
│   ├── imaging.py
│   ├── ocr.py
│   ├── extraction.py
│   ├── normalization.py
│   ├── validation.py
│   ├── database.py
│   ├── repository.py
│   ├── pipeline.py
│   ├── reporting.py
│   └── migrations/001_initial.sql
├── tests/
│   ├── conftest.py
│   ├── unit/
│   ├── integration/
│   └── e2e/
├── examples/                # generated synthetic reports
├── data/                    # ignored runtime database
└── outputs/                 # ignored runtime reports
```
Package migrations as package data so installed CLI works outside repository root. Use src layout, editable installation for development, console entrypoint `invoice-ocr = invoice_ocr.cli:main` and module entrypoint.

## PHASE-00 — Bootstrap and fixture acquisition
Depends: none. Goal: reproducible development environment and verified input.

- [x] Initialize Git, Python 3.12 virtual environment, pyproject with build backend, runtime dependencies Pillow/pytesseract and dev extras pytest/pytest-cov/Ruff/mypy. Pin tested dependency versions after installation; avoid invented lock versions.
- [x] Add README quickstart, .gitignore for venv/cache/runtime DB/WAL/SHM/reports; allow only synthetic sample artifacts in examples.
- [x] Implement downloader with four exact URLs from assignment, timeout, bounded response, HTTPS, atomic file writes and image verification. Never silently substitute uploaded previews for original PNGs. If downloads fail, document and allow manual placement.
- [x] Record SHA-256 manifest of actual fixture files; inspect filenames and image content. Keep expected fixture values in tests/docs only.
- [x] Verify Tesseract version, eng language, SQLite >=3.37 and Python version. Implement minimal doctor and CLI help.

Commands (target interface; verify when implemented):
```bash
# macOS
brew install tesseract
# Ubuntu/Debian alternative
sudo apt-get update && sudo apt-get install -y tesseract-ocr tesseract-ocr-eng
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e '.[dev]'
python scripts/download_fixtures.py --output fixtures
tesseract --version
tesseract --list-langs
python -m invoice_ocr doctor
python -m invoice_ocr --help
```
Gate: environment and doctor work; four originals present or documented blocker; no secrets; commit `chore: bootstrap invoice OCR CLI`.

## PHASE-01 — Domain models and contracts
Depends: 00. Goal: establish typed interfaces before infrastructure.

- [x] Define RawFieldCandidate(label, value, line_number, optional confidence), OCRAttempt(text, engine, config, error), ExtractedFields, NormalizedInvoice, ReviewReason, ValidationResult, ScanResult, ImportSummary, ImportConfig. Use dataclasses and enums; nullable values represent uncertainty, never sentinel zero.
- [x] Define OCR engine protocol `recognize(image, config) -> OCRAttempt`, repository boundary and report serializer. Inject fake engine for tests.
- [x] Define statuses and reason codes from PRD. Separate validation validity from persistence disposition. Duplicate conflict is review even when field arithmetic is valid.
- [x] Implement explicit JSON serialization of dates, enums and money; no float conversion. Validate summary invariant.
- [x] Test model serialization and null vs zero semantics.

Gate: pure models import without OCR binary or database; unit tests pass. Commit `feat: define invoice processing contracts`.

## PHASE-02 — Discovery, image safety and real OCR
Depends: 01. Goal: obtain actual raw evidence reliably.

- [x] Implement deterministic discovery, supported extension filter, regular files, no symlink traversal, optional recursive mode. Reject empty directory and invalid paths at CLI boundary.
- [x] Read bounded bytes once, compute SHA-256 and decode same bytes with Pillow. Enforce byte/pixel limits (proposed 25 MiB / 25 MP), handle decompression bomb, reject multi-page images, close resources.
- [x] Apply EXIF orientation and grayscale to copy; optional preprocessing configurable. Do not overwrite input.
- [x] Implement pytesseract adapter using English, PSM 6 and configurable timeout. Capture exact raw text and version/config. Optional confidence via TSV is an extension; if used, map confidence to field tokens and retain evidence.
- [x] Translate executable missing, timeout, decode error and read failure into typed errors. Missing OCR executable is a global preflight error; individual corrupt image is per-file failure.
- [x] Add fake adapter and tests for ordering, invalid files, uppercase extensions, limits, hash stability, timeout mapping. Run real OCR manually on all four fixtures and save diagnostic text for inspection (not final report yet).

Gate: real OCR executes, no hardcoded output; raw text observable; failures isolated by adapter contract. Commit `feat: implement local OCR and safe image discovery`.

## PHASE-03 — Extraction and normalization
Depends: 01, 02. Goal: convert raw OCR into evidence-backed candidate fields.

- [x] Implement anchored case-insensitive label aliases; split only first colon; preserve raw text, line numbers and all candidates. Ensure subtotal and total never collide.
- [x] Detect placeholders and empty fields. Resolve repeated candidates only when normalized values agree; otherwise emit ambiguity. No filename-based or cross-scan inference.
- [x] Implement vendor canonicalization and invoice number validation. Preserve display values separately from identity keys.
- [x] Implement ISO and configured DMY/MDY/strict slash dates using datetime.date; no fuzzy parser.
- [x] Implement strict money grammar, Decimal conversion and bounded integer paise. Validate grouping before comma removal; reject `11?0.00`, `1,20.50`, `1.234`, exponent and negative values.
- [x] Normalize currency explicitly. Preserve partial fields and structured reasons.
- [x] Add parameterized tests for valid formats, case variations, malformed tokens, impossible dates, conflicting labels, missing date and ambiguous total. Use fixed OCR text, not image filenames.

Gate: TNM-101 variants normalize identically under DMY; TNM-103 retains null date and total with two reasons. Commit `feat: parse and normalize invoice fields`.

## PHASE-04 — Validation engine
Depends: 03. Goal: no uncertain record can reach invoice persistence.

- [x] Implement pure validator that collects all independent errors; requires seven fields, supported currency, valid identity, calendar date and bounded nonnegative amounts.
- [x] Check exact subtotal + tax = total only when all three amounts exist. Do not calculate missing total or tax. No tolerance or rounding.
- [x] Expose validation result with typed valid invoice only when all checks pass; invalid result retains partial extraction and reasons.
- [x] Add valid-field test, zero tax, missing field matrix, mismatch by one paisa, ambiguity, overflow and unsupported currency. Assert invalid records cannot produce a valid typed payload.

Gate: deterministic tests cover FR-03–05; no float money anywhere in domain. Commit `feat: enforce exact financial validation`.

## PHASE-05 — Database and migrations
Depends: 01, 04. Goal: enforce durable integrity and traceability.

- [x] Implement schema from PRD: invoices, import_runs, source_scans, scan_attempts, scan_results, schema_migrations. Use STRICT, foreign keys, unique business key, exact arithmetic checks and indexes.
- [x] Configure every connection: foreign_keys ON, busy_timeout (proposed 5000ms), WAL on local disk. Explicit transaction management; parameterized SQL. Use UTC ISO timestamps.
- [x] Implement migration discovery, checksum, ordered application and atomic version record. Avoid executescript implicit-commit pitfalls: use explicitly controlled migration transaction and test rollback. Package SQL files.
- [x] Implement repository methods to start/finish run, upsert source identity, record OCR attempts, resolve invoice and record outcome, load run results. Keep OCR evidence committed before financial transaction.
- [x] Use BEGIN IMMEDIATE for business-key lookup and insert/link; compare normalized payload. Never overwrite an existing invoice on conflict. New matching scan = duplicate; previously successful same scan = already_imported; differing payload = needs_review.
- [x] Test database constraints directly, migration repeat, rollback, same invoice/different vendor, same identity/conflicting amounts, source path/hash semantics, two connections racing same key. Ensure no orphan links and no invalid invoice rows.

Gate: migration replay safe; unique key and CHECK constraints demonstrably enforced; duplicate test passes. Commit `feat: add transactional SQLite persistence`.

## PHASE-06 — Import orchestration and fault isolation
Depends: 02–05. Goal: complete end-to-end pipeline.

- [x] Implement import service with injected OCR and repository. Preflight config, start run, discover, process each file independently, finish run.
- [x] Per file: fingerprint/decode → persist source → OCR → persist raw attempt → extract → normalize → validate → transactionally persist result. Handle file read failures with nullable source ID and filename evidence.
- [x] Catch expected per-file exceptions at boundary, persist failed result and continue. Do not swallow KeyboardInterrupt/SystemExit or global DB failures. If evidence cannot be stored, exit fatal rather than pretending success.
- [x] Optional retry: maximum one additional configured OCR attempt on recoverable OCR failure; preserve both attempts. Do not retry genuine missing/ambiguous content automatically. Default no fallback until justified by measured fixture results.
- [x] Structured logs: run ID, filename, stage, elapsed ms, outcome/reason; no raw text in console. Mark interrupted runs incomplete and allow report recovery from committed results.
- [x] Integration tests with fake OCR: four fixtures represented by arbitrary temporary files and fixed OCR text, repeat import, invalid image among valid, OCR timeout, changed scan, conflicting duplicate, failure rollback.

Gate: fake OCR end-to-end import yields two invoices, four sources, one duplicate and one review; repeat adds zero invoices and zero source identities. Commit `feat: orchestrate resilient invoice imports`.

## PHASE-07 — Reporting and complete CLI
Depends: 06. Goal: usable reviewer-facing interface.

- [x] Implement argparse commands doctor, migrate, import, report with exact PRD flags. Validate input and output paths; create parent dirs safely; expose useful errors and exit codes.
- [x] Generate versioned JSON from persisted results, with source filename/path, raw OCR attempts, raw/normalized fields, validation status, review reasons, invoice linkage and mutually exclusive summary counters.
- [x] Write atomically using temporary sibling and os.replace; handle report failure without deleting committed records. Regenerate by run ID or latest completed run without OCR.
- [x] Print concise console summary and review count; strict-exit option for automation. Document default completed-with-review exit 0.
- [x] Test JSON shape, Unicode, nulls, exact paise, summary invariants, atomic write failure, report regeneration, CLI help/invalid arguments/exit codes.

Gate: reviewer can run one import command and inspect every source outcome; report regenerated from DB. Commit `feat: expose CLI and auditable JSON reports`.

## PHASE-08 — Comprehensive QA and actual fixture execution
Depends: 07. Goal: prove assignment requirements with real evidence.

- [x] Run unit/integration tests without Tesseract dependency; mark real OCR tests `ocr` and register marker. Real OCR tests must run in a dedicated environment with Tesseract installed; do not silently skip release gate.
- [x] Run lint/type checks and coverage. Target >=90% coverage of pure extraction/normalization/validation and meaningful branch coverage; report actual measurements, not invented numbers.
- [x] Execute first and second imports on a fresh sample database. Save actual reports under examples; preserve raw OCR and engine version. Inspect any OCR discrepancies before adjusting generic parsing or preprocessing.
- [x] Verify database row counts, source linkage, raw attempts, review reasons, exact totals and integrity. No manually edited report or DB.

```bash
python -m ruff check .
python -m ruff format --check .
python -m mypy src/invoice_ocr
python -m pytest -m 'not ocr' --cov=invoice_ocr --cov-report=term-missing
python -m pytest -m ocr
mkdir -p examples data
# Use a fresh, previously unused DB path for the acceptance run.
python -m invoice_ocr import --input fixtures --db data/acceptance.sqlite3 --report examples/first-import.json
python -m invoice_ocr import --input fixtures --db data/acceptance.sqlite3 --report examples/second-import.json
sqlite3 data/acceptance.sqlite3 'SELECT count(*) FROM invoices; SELECT count(*) FROM source_scans; PRAGMA integrity_check; PRAGMA foreign_key_check;'
```
Expected counts: invoices 2, source_scans 4, import_runs 2, scan_results 8; attempts >=8 if re-OCR each run. First report inserted 2, duplicate 1, review 1, failed 0. Second inserted 0, already_imported 3, review 1, failed 0. Actual outcomes may differ if OCR fails; investigate and document. If sqlite3 CLI unavailable use Python sqlite3 equivalent.

Gate: actual generated reports meet expected results or clearly documented partial completion; no hidden failures. Commit `test: verify real OCR and repeatable imports`.

## PHASE-09 — Documentation, CI and submission
Depends: 08. Goal: clean reviewer experience.

- [x] README: purpose, architecture, macOS/Linux OCR install, Python environment, exact download/migrate/import/test commands, report interpretation, database duplicate key, source identity, date/currency assumptions, limitations, retry/human correction extension, exit codes and troubleshooting.
- [x] GitHub Actions: Python 3.12, install dependencies, lint, typecheck, deterministic tests; separate real OCR job installs Tesseract/eng and runs smoke tests against original synthetic fixtures. If fixtures are not committed, document network dependency. Pin action versions and grant minimal permissions.
- [x] Verify fresh clone/install, package migration availability, no absolute local paths in instructions, no secrets or real invoice data. Generated reports may contain local paths; use a clean reproducible workspace or document them, never falsify evidence.
- [x] EXPERIENCE.md: choose a real issue you can defend. Describe context, symptom, diagnosis, your own changes, team contributions, evidence of outcome and lessons. Do not claim Python/database work you did not perform. If example was another language, state it and explain relevance rather than relabeling it Python. *(Verified FoodTalab Razorpay/MongoDB order-state issue.)*
- [x] Prepare final repository link or ZIP, source, dependencies, migrations, tests, generated sample reports and README. Optional sample DB only if synthetic and generated. Record known limitations and actual test results.

Gate: fresh reviewer can reproduce; all assignment deliverables present; no misleading claims. Commit `docs: finalize reproducible hiring submission`.

## Requirement traceability
| Requirement | Phases | Evidence |
|---|---|---|
| Real OCR and raw text | 02, 05, 06, 08 | OCR attempts + actual reports |
| Seven fields and normalization | 03, 04 | parser/validator tests |
| Honest review and exact arithmetic | 03, 04, 07 | reason codes + invalid fixture |
| Duplicate integrity and provenance | 05, 06, 08 | constraints + repeated import |
| JSON and failure isolation | 06, 07 | report + corrupt-image tests |
| Focused tests | 03–08 | pytest results |
| Reproducible deliverables | 00, 09 | README, CI, sample output |

## Suggested effort budget (estimate, not measured)
00–01: 1–2h; 02–04: 3–5h; 05–06: 3–5h; 07–08: 2–4h; 09: 1–2h. Total 10–18 focused hours, excluding unexpected OCR/setup problems. Prioritize mandatory behavior before optional confidence, retry, recursive discovery or extensive tooling.

## Final definition of done
- [x] Real OCR runs on all four originals; raw evidence retained.
- [x] Two unique valid invoices; duplicate scan linked; incomplete scan reviewed without guessing.
- [x] Repeat import inserts zero invoices; database checks pass.
- [x] Failed image does not stop remaining files.
- [x] At least three required focused tests pass; broader tests cover edge cases.
- [x] Actual generated sample outputs and exact verified commands included.
- [x] Experience explanation is truthful and separates personal/team contributions. *(FoodTalab Node.js/MongoDB issue verified from repository history.)*
- [x] Known limitations and any deviations documented.

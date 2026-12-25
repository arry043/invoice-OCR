-- 001_initial.sql: Initial strict SQLite schema for Invoice OCR & Validation CLI.

CREATE TABLE invoices (
    id INTEGER PRIMARY KEY,
    vendor TEXT NOT NULL CHECK(length(trim(vendor)) > 0),
    vendor_key TEXT NOT NULL CHECK(length(trim(vendor_key)) > 0),
    invoice_number TEXT NOT NULL CHECK(length(trim(invoice_number)) > 0),
    invoice_number_key TEXT NOT NULL CHECK(length(trim(invoice_number_key)) > 0),
    invoice_date TEXT NOT NULL CHECK(
        length(invoice_date) = 10
        AND invoice_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
    ),
    currency TEXT NOT NULL CHECK(currency = 'INR'),
    subtotal_paise INTEGER NOT NULL CHECK(subtotal_paise BETWEEN 0 AND 1000000000000000),
    tax_paise INTEGER NOT NULL CHECK(tax_paise BETWEEN 0 AND 1000000000000000),
    total_paise INTEGER NOT NULL CHECK(total_paise BETWEEN 0 AND 1000000000000000),
    created_at TEXT NOT NULL,
    UNIQUE(vendor_key, invoice_number_key),
    CHECK(subtotal_paise + tax_paise = total_paise)
) STRICT;

CREATE TABLE import_runs (
    id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    input_root TEXT NOT NULL,
    config_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('running', 'completed', 'failed', 'interrupted')),
    error_message TEXT
) STRICT;

CREATE TABLE source_scans (
    id INTEGER PRIMARY KEY,
    source_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    UNIQUE(source_path, sha256)
) STRICT;

CREATE TABLE scan_attempts (
    id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES import_runs(id) ON DELETE RESTRICT,
    scan_id INTEGER REFERENCES source_scans(id) ON DELETE RESTRICT,
    source_filename TEXT NOT NULL,
    source_path TEXT NOT NULL,
    attempt_no INTEGER NOT NULL CHECK(attempt_no > 0),
    outcome TEXT NOT NULL CHECK(outcome IN ('success', 'failed', 'timeout')),
    engine TEXT NOT NULL,
    engine_version TEXT,
    config_json TEXT NOT NULL,
    preprocessing_json TEXT NOT NULL,
    raw_ocr_text TEXT,
    error_message TEXT,
    duration_ms INTEGER,
    recorded_at TEXT NOT NULL,
    UNIQUE(run_id, source_path, attempt_no)
) STRICT;

CREATE TABLE scan_results (
    id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES import_runs(id) ON DELETE RESTRICT,
    scan_id INTEGER REFERENCES source_scans(id) ON DELETE RESTRICT,
    invoice_id INTEGER REFERENCES invoices(id) ON DELETE RESTRICT,
    source_path TEXT NOT NULL,
    source_filename TEXT NOT NULL,
    validation_status TEXT NOT NULL CHECK(validation_status IN ('valid', 'invalid', 'not_evaluated')),
    status TEXT NOT NULL CHECK(status IN ('inserted', 'duplicate', 'already_imported', 'needs_review', 'failed')),
    extracted_json TEXT NOT NULL,
    normalized_json TEXT NOT NULL,
    reasons_json TEXT NOT NULL,
    error_message TEXT,
    recorded_at TEXT NOT NULL,
    UNIQUE(run_id, source_path),
    CHECK(
        (status IN ('inserted', 'duplicate', 'already_imported') AND invoice_id IS NOT NULL AND scan_id IS NOT NULL)
        OR (status IN ('needs_review', 'failed') AND invoice_id IS NULL)
    )
) STRICT;

CREATE INDEX idx_results_scan ON scan_results(scan_id);
CREATE INDEX idx_results_invoice ON scan_results(invoice_id);
CREATE INDEX idx_results_run_status ON scan_results(run_id, status);
CREATE INDEX idx_attempts_scan ON scan_attempts(scan_id);
CREATE INDEX idx_attempts_run ON scan_attempts(run_id);
CREATE INDEX idx_runs_status ON import_runs(status, finished_at);

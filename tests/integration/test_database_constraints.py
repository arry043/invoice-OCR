"""Direct SQL tests verifying SQLite STRICT, CHECK, UNIQUE, and FK constraints."""

from __future__ import annotations

import sqlite3

import pytest

from invoice_ocr.database import apply_migrations, connect_sqlite


def _insert_valid_invoice(conn: sqlite3.Connection, *, vendor_key: str = "acme") -> None:
    conn.execute(
        """
        INSERT INTO invoices (
            vendor, vendor_key, invoice_number, invoice_number_key,
            invoice_date, currency, subtotal_paise, tax_paise, total_paise, created_at
        ) VALUES (
            ?, ?, 'TNM-101', 'tnm-101', '2026-10-01', 'INR',
            1000, 180, 1180, '2026-10-01T00:00:00+00:00'
        );
        """,
        ("Acme", vendor_key),
    )


def test_invoices_table_enforces_financial_and_identity_constraints() -> None:
    conn = connect_sqlite(":memory:")
    try:
        apply_migrations(conn)
        _insert_valid_invoice(conn)

        # Duplicate business key rejected
        with pytest.raises(sqlite3.IntegrityError):
            _insert_valid_invoice(conn)

        # Arithmetic mismatch rejected
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO invoices (
                    vendor, vendor_key, invoice_number, invoice_number_key,
                    invoice_date, currency, subtotal_paise, tax_paise, total_paise, created_at
                ) VALUES (
                    'B', 'b', 'TNM-2', 'tnm-2', '2026-10-01', 'INR',
                    1000, 180, 1181, '2026-10-01T00:00:00+00:00'
                );
                """
            )

        # Negative amount rejected
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO invoices (
                    vendor, vendor_key, invoice_number, invoice_number_key,
                    invoice_date, currency, subtotal_paise, tax_paise, total_paise, created_at
                ) VALUES (
                    'B', 'b', 'TNM-3', 'tnm-3', '2026-10-01', 'INR',
                    -10, 10, 0, '2026-10-01T00:00:00+00:00'
                );
                """
            )

        # Out-of-range amount rejected
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO invoices (
                    vendor, vendor_key, invoice_number, invoice_number_key,
                    invoice_date, currency, subtotal_paise, tax_paise, total_paise, created_at
                ) VALUES (
                    'B', 'b', 'TNM-4', 'tnm-4', '2026-10-01', 'INR',
                    1000000000000001, 0, 1000000000000001, '2026-10-01T00:00:00+00:00'
                );
                """
            )

        # Unsupported currency rejected
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO invoices (
                    vendor, vendor_key, invoice_number, invoice_number_key,
                    invoice_date, currency, subtotal_paise, tax_paise, total_paise, created_at
                ) VALUES (
                    'B', 'b', 'TNM-5', 'tnm-5', '2026-10-01', 'USD',
                    100, 0, 100, '2026-10-01T00:00:00+00:00'
                );
                """
            )

        # STRICT type enforcement rejects non-integer text in integer column
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO invoices (
                    vendor, vendor_key, invoice_number, invoice_number_key,
                    invoice_date, currency, subtotal_paise, tax_paise, total_paise, created_at
                ) VALUES (
                    'B', 'b', 'TNM-6', 'tnm-6', '2026-10-01', 'INR',
                    'not-an-int', 0, 0, '2026-10-01T00:00:00+00:00'
                );
                """
            )

        integrity = conn.execute("PRAGMA integrity_check;").fetchone()
        fk_check = conn.execute("PRAGMA foreign_key_check;").fetchall()
        assert integrity is not None and integrity[0] == "ok"
        assert fk_check == []
    finally:
        conn.close()


def test_foreign_keys_and_scan_results_linkage_constraints() -> None:
    conn = connect_sqlite(":memory:")
    try:
        apply_migrations(conn)
        # Orphan run_id rejected by FK
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO scan_results (
                    run_id, scan_id, invoice_id, source_path, source_filename,
                    validation_status, status, extracted_json, normalized_json,
                    reasons_json, error_message, recorded_at
                ) VALUES (
                    'missing-run', NULL, NULL, 'a.png', 'a.png',
                    'invalid', 'needs_review', '{}', '{}', '[]', NULL, '2026-10-01T00:00:00+00:00'
                );
                """
            )

        conn.execute(
            """
            INSERT INTO import_runs (id, started_at, input_root, config_json, status)
            VALUES ('run-1', '2026-10-01T00:00:00+00:00', 'fixtures', '{}', 'running');
            """
        )

        # Inserted status without invoice_id rejected by CHECK constraint
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO scan_results (
                    run_id, scan_id, invoice_id, source_path, source_filename,
                    validation_status, status, extracted_json, normalized_json,
                    reasons_json, error_message, recorded_at
                ) VALUES (
                    'run-1', NULL, NULL, 'a.png', 'a.png',
                    'valid', 'inserted', '{}', '{}', '[]', NULL, '2026-10-01T00:00:00+00:00'
                );
                """
            )
    finally:
        conn.close()

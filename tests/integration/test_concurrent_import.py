"""Concurrency tests with two independent SQLite connections racing on the same key."""

from __future__ import annotations

import threading
from datetime import date
from pathlib import Path

from invoice_ocr.database import apply_migrations, connect_sqlite
from invoice_ocr.models import PersistenceDisposition, ValidatedInvoice
from invoice_ocr.repository import SQLiteInvoiceRepository


def _make_invoice(*, total_paise: int = 141659) -> ValidatedInvoice:
    subtotal = 120050
    tax = total_paise - subtotal
    return ValidatedInvoice(
        invoice_number="TNM-101",
        invoice_number_key="tnm-101",
        vendor="Acme Office Supplies",
        vendor_key="acme office supplies",
        invoice_date=date(2026, 10, 1),
        currency="INR",
        subtotal_paise=subtotal,
        tax_paise=tax,
        total_paise=total_paise,
    )


def test_concurrent_matching_inserts_produce_single_invoice(tmp_path: Path) -> None:
    db_path = tmp_path / "concurrent_match.sqlite3"
    setup_conn = connect_sqlite(db_path)
    try:
        apply_migrations(setup_conn)
        setup_repo = SQLiteInvoiceRepository(setup_conn)
        setup_repo.start_run("run-1", "2026-10-01T00:00:00+00:00", "fixtures", "{}")
        setup_repo.start_run("run-2", "2026-10-01T00:00:00+00:00", "fixtures", "{}")
        scan1 = setup_repo.upsert_source_scan("/dir/a.png", "sha-a", "2026-10-01T00:00:00+00:00")
        scan2 = setup_repo.upsert_source_scan("/dir/b.png", "sha-b", "2026-10-01T00:00:00+00:00")
    finally:
        setup_conn.close()

    barrier = threading.Barrier(2)
    dispositions: list[PersistenceDisposition] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def worker(run_id: str, scan_id: int, fname: str) -> None:
        conn = connect_sqlite(db_path, busy_timeout_ms=5000)
        try:
            repo = SQLiteInvoiceRepository(conn)
            barrier.wait(timeout=5)
            outcome = repo.persist_validated_invoice(
                run_id,
                scan_id,
                fname,
                fname,
                _make_invoice(),
                "{}",
                "2026-10-01T00:00:00+00:00",
            )
            with lock:
                dispositions.append(outcome.disposition)
        except BaseException as exc:
            with lock:
                errors.append(exc)
        finally:
            conn.close()

    t1 = threading.Thread(target=worker, args=("run-1", scan1, "a.png"))
    t2 = threading.Thread(target=worker, args=("run-2", scan2, "b.png"))
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    assert not errors
    assert set(dispositions) == {
        PersistenceDisposition.INSERTED,
        PersistenceDisposition.DUPLICATE,
    }

    verify_conn = connect_sqlite(db_path)
    try:
        inv_count = verify_conn.execute("SELECT count(*) FROM invoices;").fetchone()
        scan_count = verify_conn.execute("SELECT count(*) FROM source_scans;").fetchone()
        fk_check = verify_conn.execute("PRAGMA foreign_key_check;").fetchall()
        assert inv_count is not None and int(inv_count[0]) == 1
        assert scan_count is not None and int(scan_count[0]) == 2
        assert fk_check == []
    finally:
        verify_conn.close()


def test_concurrent_conflicting_inserts_never_overwrite(tmp_path: Path) -> None:
    db_path = tmp_path / "concurrent_conflict.sqlite3"
    setup_conn = connect_sqlite(db_path)
    try:
        apply_migrations(setup_conn)
        setup_repo = SQLiteInvoiceRepository(setup_conn)
        setup_repo.start_run("run-1", "2026-10-01T00:00:00+00:00", "fixtures", "{}")
        setup_repo.start_run("run-2", "2026-10-01T00:00:00+00:00", "fixtures", "{}")
        scan1 = setup_repo.upsert_source_scan("/dir/a.png", "sha-a", "2026-10-01T00:00:00+00:00")
        scan2 = setup_repo.upsert_source_scan("/dir/b.png", "sha-b", "2026-10-01T00:00:00+00:00")
    finally:
        setup_conn.close()

    barrier = threading.Barrier(2)
    dispositions: list[PersistenceDisposition] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def worker(run_id: str, scan_id: int, fname: str, total: int) -> None:
        conn = connect_sqlite(db_path, busy_timeout_ms=5000)
        try:
            repo = SQLiteInvoiceRepository(conn)
            barrier.wait(timeout=5)
            outcome = repo.persist_validated_invoice(
                run_id,
                scan_id,
                fname,
                fname,
                _make_invoice(total_paise=total),
                "{}",
                "2026-10-01T00:00:00+00:00",
            )
            with lock:
                dispositions.append(outcome.disposition)
        except BaseException as exc:
            with lock:
                errors.append(exc)
        finally:
            conn.close()

    t1 = threading.Thread(target=worker, args=("run-1", scan1, "a.png", 141659))
    t2 = threading.Thread(target=worker, args=("run-2", scan2, "b.png", 141999))
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    assert not errors
    assert set(dispositions) == {
        PersistenceDisposition.INSERTED,
        PersistenceDisposition.NEEDS_REVIEW,
    }

    verify_conn = connect_sqlite(db_path)
    try:
        inv_count = verify_conn.execute("SELECT count(*) FROM invoices;").fetchone()
        assert inv_count is not None and int(inv_count[0]) == 1
    finally:
        verify_conn.close()

"""Integration tests for packaged SQL migrations, checksums, and atomic rollback."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from invoice_ocr.database import (
    MigrationFile,
    apply_migrations,
    connect_sqlite,
    discover_packaged_migrations,
    get_applied_migration_versions,
)
from invoice_ocr.errors import MigrationError


def test_packaged_migrations_apply_and_replay_safely(tmp_path: Path) -> None:
    discovered = discover_packaged_migrations()
    assert len(discovered) >= 1
    assert discovered[0].version == 1
    assert discovered[0].filename == "001_initial.sql"

    db_path = tmp_path / "app.sqlite3"
    conn = connect_sqlite(db_path)
    try:
        first = apply_migrations(conn)
        assert first.applied_versions == (1,)
        assert first.skipped_versions == ()
        assert get_applied_migration_versions(conn) == (1,)

        second = apply_migrations(conn)
        assert second.applied_versions == ()
        assert second.skipped_versions == (1,)

        tables = {
            str(r["name"])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table';").fetchall()
        }
        assert {
            "invoices",
            "import_runs",
            "source_scans",
            "scan_attempts",
            "scan_results",
            "schema_migrations",
        }.issubset(tables)
    finally:
        conn.close()


def test_migration_rejects_modified_checksum_and_duplicate_versions() -> None:
    conn = connect_sqlite(":memory:")
    try:
        m1 = MigrationFile(
            version=1,
            filename="001_test.sql",
            sql="CREATE TABLE t1 (id INTEGER PRIMARY KEY) STRICT;",
            checksum=hashlib.sha256(b"v1").hexdigest(),
        )
        apply_migrations(conn, migrations=[m1])

        m1_modified = MigrationFile(
            version=1,
            filename="001_test.sql",
            sql="CREATE TABLE t1 (id INTEGER PRIMARY KEY) STRICT;",
            checksum=hashlib.sha256(b"tampered").hexdigest(),
        )
        with pytest.raises(MigrationError, match="Checksum mismatch"):
            apply_migrations(conn, migrations=[m1_modified])

        m1_dup = MigrationFile(
            version=2,
            filename="002_a.sql",
            sql="SELECT 1;",
            checksum="a",
        )
        m2_dup = MigrationFile(
            version=2,
            filename="002_b.sql",
            sql="SELECT 1;",
            checksum="b",
        )
        with pytest.raises(MigrationError, match="Duplicate migration version"):
            apply_migrations(conn, migrations=[m1_dup, m2_dup])
    finally:
        conn.close()


def test_failing_migration_rolls_back_atomically() -> None:
    conn = connect_sqlite(":memory:")
    try:
        bad_sql = """
        CREATE TABLE partial_should_rollback (id INTEGER PRIMARY KEY) STRICT;
        CREATE TABLE invalid_syntax_here (;;;
        """
        bad_mig = MigrationFile(
            version=1,
            filename="001_bad.sql",
            sql=bad_sql,
            checksum=hashlib.sha256(bad_sql.encode("utf-8")).hexdigest(),
        )
        with pytest.raises(MigrationError, match="failed"):
            apply_migrations(conn, migrations=[bad_mig])

        assert get_applied_migration_versions(conn) == ()
        tbl = conn.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name = 'partial_should_rollback';"
        ).fetchone()
        assert tbl is None
    finally:
        conn.close()

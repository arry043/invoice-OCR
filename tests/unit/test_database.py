"""Unit tests for SQLite connection configuration, pragmas, and SQL splitting."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from invoice_ocr.database import (
    connect_sqlite,
    immediate_transaction,
    split_sql_statements,
)


def test_connect_sqlite_pragmas_and_wal_on_file(tmp_path: Path) -> None:
    db_file = tmp_path / "sub" / "test.sqlite3"
    conn = connect_sqlite(db_file, busy_timeout_ms=4200)
    try:
        fk = conn.execute("PRAGMA foreign_keys;").fetchone()
        timeout = conn.execute("PRAGMA busy_timeout;").fetchone()
        journal = conn.execute("PRAGMA journal_mode;").fetchone()
        assert fk is not None and int(fk[0]) == 1
        assert timeout is not None and int(timeout[0]) == 4200
        assert journal is not None and str(journal[0]).lower() == "wal"
    finally:
        conn.close()


def test_connect_sqlite_in_memory_and_explicit_rollback() -> None:
    conn = connect_sqlite(":memory:")
    try:
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, val TEXT) STRICT;")
        with immediate_transaction(conn):
            conn.execute("INSERT INTO t (id, val) VALUES (1, 'committed');")

        with pytest.raises(RuntimeError, match="boom"), immediate_transaction(conn):
            conn.execute("INSERT INTO t (id, val) VALUES (2, 'rolled_back');")
            raise RuntimeError("boom")

        rows = conn.execute("SELECT id, val FROM t;").fetchall()
        assert [(int(r["id"]), str(r["val"])) for r in rows] == [(1, "committed")]
    finally:
        conn.close()


def test_split_sql_statements_respects_strings_and_comments() -> None:
    sql = """
    -- Comment with ; semicolon
    CREATE TABLE a (x TEXT DEFAULT 'hello;world');
    /* Block comment
       with ; semicolon */
    INSERT INTO a (x) VALUES ('it''s;fine');
    """
    stmts = split_sql_statements(sql)
    assert len(stmts) == 2
    assert "'hello;world'" in stmts[0]
    assert "'it''s;fine'" in stmts[1]

    conn = sqlite3.connect(":memory:")
    try:
        for stmt in stmts:
            conn.execute(stmt)
        rows = conn.execute("SELECT x FROM a;").fetchall()
        assert [r[0] for r in rows] == ["it's;fine"]
    finally:
        conn.close()

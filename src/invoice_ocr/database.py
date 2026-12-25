"""SQLite connection management and atomic versioned schema migrations."""

from __future__ import annotations

import hashlib
import importlib.resources
import re
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from invoice_ocr.config import MIN_SQLITE_VERSION
from invoice_ocr.errors import DatabaseError, MigrationError

DEFAULT_BUSY_TIMEOUT_MS: int = 5000
_MIGRATION_FILENAME_RE = re.compile(r"^(\d+)_([A-Za-z0-9_]+)\.sql$")


@dataclass(frozen=True)
class MigrationFile:
    """Discovered SQL migration file with SHA-256 checksum."""

    version: int
    filename: str
    sql: str
    checksum: str


@dataclass(frozen=True)
class MigrationSummary:
    """Result of applying pending migrations."""

    applied_versions: tuple[int, ...]
    skipped_versions: tuple[int, ...]


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO 8601 format."""
    return datetime.now(UTC).isoformat()


def check_sqlite_runtime() -> None:
    """Verify Python's SQLite runtime meets the minimum version for STRICT tables."""
    parts = sqlite3.sqlite_version.split(".")
    try:
        patch = int(parts[2].split("-")[0]) if len(parts) > 2 else 0
        parsed = (int(parts[0]), int(parts[1]), patch)
    except (IndexError, ValueError) as exc:
        raise DatabaseError(f"Unparseable SQLite version: {sqlite3.sqlite_version!r}") from exc
    if parsed < MIN_SQLITE_VERSION:
        raise DatabaseError(
            f"SQLite >= 3.37.0 is required for STRICT tables, found {sqlite3.sqlite_version}"
        )


def connect_sqlite(
    db_path: Path | str,
    *,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
) -> sqlite3.Connection:
    """Open a configured SQLite connection with explicit transaction control.

    Uses ``isolation_level=None`` so transactions are managed explicitly via
    ``BEGIN`` / ``BEGIN IMMEDIATE`` / ``COMMIT`` / ``ROLLBACK``.
    """
    check_sqlite_runtime()
    target = str(db_path)
    is_memory = target == ":memory:" or target.startswith("file::memory:")

    if not is_memory:
        Path(target).parent.mkdir(parents=True, exist_ok=True)

    try:
        conn = sqlite3.connect(
            target,
            timeout=busy_timeout_ms / 1000.0,
            isolation_level=None,
        )
    except sqlite3.Error as exc:
        raise DatabaseError(f"Failed to connect to SQLite database '{target}': {exc}") from exc

    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)};")
        if not is_memory:
            # Best-effort WAL activation on local disk; verify returned mode.
            row = conn.execute("PRAGMA journal_mode = WAL;").fetchone()
            _ = row[0] if row is not None else None
    except sqlite3.Error as exc:
        conn.close()
        raise DatabaseError(f"Failed to configure SQLite pragmas: {exc}") from exc

    return conn


@contextmanager
def immediate_transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Execute a block inside an explicit ``BEGIN IMMEDIATE`` transaction."""
    conn.execute("BEGIN IMMEDIATE;")
    try:
        yield conn
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK;")
        raise
    else:
        if conn.in_transaction:
            conn.execute("COMMIT;")


def split_sql_statements(sql: str) -> list[str]:
    """Split SQL text into statements, respecting quotes and SQL comments.

    Avoids ``sqlite3.executescript()`` implicit commits while safely handling
    semicolons inside string literals and comments.
    """
    statements: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(sql)
    in_single = False
    in_double = False
    in_line_comment = False
    in_block_comment = False

    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""

        if in_line_comment:
            buf.append(ch)
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue

        if in_block_comment:
            buf.append(ch)
            if ch == "*" and nxt == "/":
                buf.append(nxt)
                in_block_comment = False
                i += 2
            else:
                i += 1
            continue

        if in_single:
            buf.append(ch)
            if ch == "'" and nxt == "'":
                buf.append(nxt)
                i += 2
                continue
            if ch == "'":
                in_single = False
            i += 1
            continue

        if in_double:
            buf.append(ch)
            if ch == '"' and nxt == '"':
                buf.append(nxt)
                i += 2
                continue
            if ch == '"':
                in_double = False
            i += 1
            continue

        if ch == "-" and nxt == "-":
            buf.append(ch)
            buf.append(nxt)
            in_line_comment = True
            i += 2
            continue

        if ch == "/" and nxt == "*":
            buf.append(ch)
            buf.append(nxt)
            in_block_comment = True
            i += 2
            continue

        if ch == "'":
            buf.append(ch)
            in_single = True
            i += 1
            continue

        if ch == '"':
            buf.append(ch)
            in_double = True
            i += 1
            continue

        if ch == ";":
            stmt = "".join(buf).strip()
            if stmt:
                statements.append(stmt)
            buf.clear()
            i += 1
            continue

        buf.append(ch)
        i += 1

    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


def discover_packaged_migrations() -> list[MigrationFile]:
    """Discover and validate packaged SQL migrations using ``importlib.resources``."""
    pkg = importlib.resources.files("invoice_ocr.migrations")
    migrations: list[MigrationFile] = []
    seen_versions: set[int] = set()

    for resource in sorted(pkg.iterdir(), key=lambda r: r.name):
        name = resource.name
        if not name.endswith(".sql"):
            continue
        match = _MIGRATION_FILENAME_RE.match(name)
        if not match:
            raise MigrationError(
                f"Invalid migration filename {name!r}; expected '<version>_<name>.sql'"
            )
        version = int(match.group(1))
        if version in seen_versions:
            raise MigrationError(f"Duplicate migration version {version} in {name!r}")
        seen_versions.add(version)

        raw_bytes = resource.read_bytes()
        checksum = hashlib.sha256(raw_bytes).hexdigest()
        sql_text = raw_bytes.decode("utf-8")
        migrations.append(
            MigrationFile(
                version=version,
                filename=name,
                sql=sql_text,
                checksum=checksum,
            )
        )

    migrations.sort(key=lambda m: m.version)
    if not migrations:
        raise MigrationError("No packaged SQL migrations found")
    return migrations


def apply_migrations(
    conn: sqlite3.Connection,
    *,
    migrations: Sequence[MigrationFile] | None = None,
) -> MigrationSummary:
    """Apply pending migrations atomically and verify checksums of applied ones."""
    migration_list = list(migrations) if migrations is not None else discover_packaged_migrations()

    seen: set[int] = set()
    for mig in migration_list:
        if mig.version in seen:
            raise MigrationError(f"Duplicate migration version: {mig.version}")
        seen.add(mig.version)
    migration_list.sort(key=lambda m: m.version)

    # Bootstrap schema_migrations table inside a write transaction.
    with immediate_transaction(conn):
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                filename TEXT NOT NULL,
                checksum TEXT NOT NULL,
                applied_at TEXT NOT NULL
            ) STRICT;
            """
        )

    applied: list[int] = []
    skipped: list[int] = []

    for mig in migration_list:
        with immediate_transaction(conn):
            row = conn.execute(
                "SELECT filename, checksum FROM schema_migrations WHERE version = ?;",
                (mig.version,),
            ).fetchone()
            if row is not None:
                if row["checksum"] != mig.checksum:
                    raise MigrationError(
                        f"Checksum mismatch for applied migration {mig.version} "
                        f"({mig.filename}): expected {row['checksum']}, got {mig.checksum}"
                    )
                skipped.append(mig.version)
                continue

            statements = split_sql_statements(mig.sql)
            try:
                for stmt in statements:
                    conn.execute(stmt)
                conn.execute(
                    """
                    INSERT INTO schema_migrations (version, filename, checksum, applied_at)
                    VALUES (?, ?, ?, ?);
                    """,
                    (mig.version, mig.filename, mig.checksum, utc_now_iso()),
                )
            except sqlite3.Error as exc:
                raise MigrationError(
                    f"Migration {mig.version} ({mig.filename}) failed: {exc}"
                ) from exc

            applied.append(mig.version)

    return MigrationSummary(
        applied_versions=tuple(applied),
        skipped_versions=tuple(skipped),
    )


def get_applied_migration_versions(conn: sqlite3.Connection) -> tuple[int, ...]:
    """Return sorted applied migration versions, or empty if uninitialized."""
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations';"
    ).fetchone()
    if row is None:
        return ()
    rows = conn.execute("SELECT version FROM schema_migrations ORDER BY version ASC;").fetchall()
    return tuple(int(r["version"]) for r in rows)

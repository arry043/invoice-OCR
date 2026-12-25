"""Unit tests for CLI argument parsing, migrate, and error exit codes."""

from __future__ import annotations

from pathlib import Path

import pytest

from invoice_ocr.cli import EXIT_FATAL, EXIT_OK, main


def test_cli_migrate_creates_and_replays_safely(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db_path = tmp_path / "nested" / "app.sqlite3"
    code1 = main(["migrate", "--db", str(db_path)])
    assert code1 == EXIT_OK
    out1 = capsys.readouterr().out
    assert "applied=[1]" in out1

    code2 = main(["migrate", "--db", str(db_path)])
    assert code2 == EXIT_OK
    out2 = capsys.readouterr().out
    assert "already_applied=[1]" in out2


def test_cli_import_rejects_report_db_collision_and_missing_input(tmp_path: Path) -> None:
    db_path = tmp_path / "db.sqlite3"
    input_dir = tmp_path / "in"
    input_dir.mkdir()

    # Collision between --db and --report
    code = main(
        [
            "import",
            "--input",
            str(input_dir),
            "--db",
            str(db_path),
            "--report",
            str(db_path),
        ]
    )
    assert code == EXIT_FATAL

    # Missing input directory
    code_missing = main(
        [
            "import",
            "--input",
            str(tmp_path / "missing"),
            "--db",
            str(db_path),
            "--report",
            str(tmp_path / "report.json"),
        ]
    )
    assert code_missing == EXIT_FATAL


def test_cli_report_fails_cleanly_on_missing_db(tmp_path: Path) -> None:
    code = main(
        [
            "report",
            "--db",
            str(tmp_path / "missing.sqlite3"),
            "--output",
            str(tmp_path / "out.json"),
        ]
    )
    assert code == EXIT_FATAL


def test_cli_subcommand_help_works(capsys: pytest.CaptureFixture[str]) -> None:
    for subcmd in ("doctor", "migrate", "import", "report"):
        with pytest.raises(SystemExit) as exc_info:
            main([subcmd, "--help"])
        assert exc_info.value.code == 0
    _ = capsys.readouterr()

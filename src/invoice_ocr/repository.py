"""Transactional SQLite repository implementing the InvoiceRepository contract."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from invoice_ocr.contracts import PersistedInvoice, PersistenceOutcome
from invoice_ocr.database import immediate_transaction, utc_now_iso
from invoice_ocr.errors import DatabaseError
from invoice_ocr.models import (
    ExtractedFields,
    InvoiceField,
    NormalizedInvoice,
    OCRAttempt,
    OCRConfig,
    OCROutcome,
    PersistenceDisposition,
    RawFieldCandidate,
    ReviewReason,
    ReviewReasonCode,
    RunStatus,
    ScanResult,
    ValidatedInvoice,
    ValidationStatus,
)
from invoice_ocr.serialization import dumps_json


@dataclass(frozen=True)
class RunMetadata:
    """Persisted metadata for an import run."""

    id: str
    started_at: str
    finished_at: str | None
    input_root: str
    config_json: str
    status: RunStatus
    error_message: str | None = None


def _row_to_persisted_invoice(row: sqlite3.Row) -> PersistedInvoice:
    return PersistedInvoice(
        id=int(row["id"]),
        vendor=str(row["vendor"]),
        vendor_key=str(row["vendor_key"]),
        invoice_number=str(row["invoice_number"]),
        invoice_number_key=str(row["invoice_number_key"]),
        invoice_date=date.fromisoformat(str(row["invoice_date"])),
        currency=str(row["currency"]),
        subtotal_paise=int(row["subtotal_paise"]),
        tax_paise=int(row["tax_paise"]),
        total_paise=int(row["total_paise"]),
        created_at=str(row["created_at"]),
    )


def _payload_conflicts(existing: PersistedInvoice, incoming: ValidatedInvoice) -> list[str]:
    diffs: list[str] = []
    if existing.invoice_date != incoming.invoice_date:
        diffs.append(
            "invoice_date "
            f"({existing.invoice_date.isoformat()} != {incoming.invoice_date.isoformat()})"
        )
    if existing.currency != incoming.currency:
        diffs.append(f"currency ({existing.currency} != {incoming.currency})")
    if existing.subtotal_paise != incoming.subtotal_paise:
        diffs.append(f"subtotal_paise ({existing.subtotal_paise} != {incoming.subtotal_paise})")
    if existing.tax_paise != incoming.tax_paise:
        diffs.append(f"tax_paise ({existing.tax_paise} != {incoming.tax_paise})")
    if existing.total_paise != incoming.total_paise:
        diffs.append(f"total_paise ({existing.total_paise} != {incoming.total_paise})")
    return diffs


def _deserialize_extracted_fields(raw_json: str) -> ExtractedFields | None:
    data: Any = json.loads(raw_json)
    if data is None:
        return None

    def _cands(key: str) -> tuple[RawFieldCandidate, ...]:
        items = data.get(key, [])
        return tuple(
            RawFieldCandidate(
                label=str(c["label"]),
                value=str(c["value"]),
                line_number=int(c["line_number"]),
                confidence=c.get("confidence"),
            )
            for c in items
        )

    return ExtractedFields(
        invoice_number=_cands("invoice_number"),
        vendor=_cands("vendor"),
        invoice_date=_cands("invoice_date"),
        currency=_cands("currency"),
        subtotal=_cands("subtotal"),
        tax=_cands("tax"),
        total=_cands("total"),
    )


def _deserialize_normalized_invoice(raw_json: str) -> NormalizedInvoice | None:
    data: Any = json.loads(raw_json)
    if data is None:
        return None
    raw_date = data.get("invoice_date")
    return NormalizedInvoice(
        invoice_number=data.get("invoice_number"),
        invoice_number_key=data.get("invoice_number_key"),
        vendor=data.get("vendor"),
        vendor_key=data.get("vendor_key"),
        invoice_date=date.fromisoformat(raw_date) if raw_date is not None else None,
        currency=data.get("currency"),
        subtotal_paise=data.get("subtotal_paise"),
        tax_paise=data.get("tax_paise"),
        total_paise=data.get("total_paise"),
    )


def _deserialize_review_reasons(raw_json: str) -> tuple[ReviewReason, ...]:
    items: list[dict[str, Any]] = json.loads(raw_json)
    return tuple(
        ReviewReason(
            code=ReviewReasonCode(item["code"]),
            field=InvoiceField(item["field"]) if item.get("field") is not None else None,
            message=str(item["message"]),
            evidence=item.get("evidence"),
        )
        for item in items
    )


class SQLiteInvoiceRepository:
    """SQLite implementation of ``InvoiceRepository`` with short atomic transactions."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def start_run(
        self,
        run_id: str,
        started_at: str,
        input_root: str,
        config_json: str,
    ) -> None:
        try:
            with immediate_transaction(self._conn):
                self._conn.execute(
                    """
                    INSERT INTO import_runs (id, started_at, input_root, config_json, status)
                    VALUES (?, ?, ?, ?, ?);
                    """,
                    (run_id, started_at, input_root, config_json, RunStatus.RUNNING.value),
                )
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to start import run '{run_id}': {exc}") from exc

    def finish_run(
        self,
        run_id: str,
        finished_at: str,
        status: RunStatus,
        *,
        error_message: str | None = None,
    ) -> None:
        try:
            with immediate_transaction(self._conn):
                cur = self._conn.execute(
                    """
                    UPDATE import_runs
                    SET finished_at = ?, status = ?, error_message = ?
                    WHERE id = ?;
                    """,
                    (finished_at, status.value, error_message, run_id),
                )
                if cur.rowcount != 1:
                    raise DatabaseError(f"Import run '{run_id}' does not exist")
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to finish import run '{run_id}': {exc}") from exc

    def get_run(self, run_id: str) -> RunMetadata | None:
        """Fetch metadata for a specific run ID."""
        row = self._conn.execute(
            """
            SELECT id, started_at, finished_at, input_root, config_json, status, error_message
            FROM import_runs
            WHERE id = ?;
            """,
            (run_id,),
        ).fetchone()
        if row is None:
            return None
        return RunMetadata(
            id=str(row["id"]),
            started_at=str(row["started_at"]),
            finished_at=row["finished_at"],
            input_root=str(row["input_root"]),
            config_json=str(row["config_json"]),
            status=RunStatus(row["status"]),
            error_message=row["error_message"],
        )

    def get_latest_completed_run(self) -> RunMetadata | None:
        """Return the most recently finished completed run, or None."""
        row = self._conn.execute(
            """
            SELECT id, started_at, finished_at, input_root, config_json, status, error_message
            FROM import_runs
            WHERE status = 'completed'
            ORDER BY finished_at DESC, started_at DESC
            LIMIT 1;
            """,
        ).fetchone()
        if row is None:
            return None
        return RunMetadata(
            id=str(row["id"]),
            started_at=str(row["started_at"]),
            finished_at=row["finished_at"],
            input_root=str(row["input_root"]),
            config_json=str(row["config_json"]),
            status=RunStatus(row["status"]),
            error_message=row["error_message"],
        )

    def upsert_source_scan(
        self,
        source_path: str,
        sha256: str,
        seen_at: str,
    ) -> int:
        try:
            with immediate_transaction(self._conn):
                row = self._conn.execute(
                    "SELECT id FROM source_scans WHERE source_path = ? AND sha256 = ?;",
                    (source_path, sha256),
                ).fetchone()
                if row is not None:
                    return int(row["id"])
                cur = self._conn.execute(
                    """
                    INSERT INTO source_scans (source_path, sha256, first_seen_at)
                    VALUES (?, ?, ?);
                    """,
                    (source_path, sha256, seen_at),
                )
                assert cur.lastrowid is not None
                return int(cur.lastrowid)
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to register source scan '{source_path}': {exc}") from exc

    def record_ocr_attempt(
        self,
        run_id: str,
        scan_id: int | None,
        source_filename: str,
        source_path: str,
        attempt: OCRAttempt,
    ) -> None:
        try:
            with immediate_transaction(self._conn):
                self._conn.execute(
                    """
                    INSERT INTO scan_attempts (
                        run_id, scan_id, source_filename, source_path, attempt_no,
                        outcome, engine, engine_version, config_json, preprocessing_json,
                        raw_ocr_text, error_message, duration_ms, recorded_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        run_id,
                        scan_id,
                        source_filename,
                        source_path,
                        attempt.attempt_no,
                        attempt.outcome.value,
                        attempt.engine,
                        attempt.engine_version,
                        dumps_json(attempt.config, indent=None),
                        dumps_json(list(attempt.preprocessing), indent=None),
                        attempt.raw_text,
                        attempt.error,
                        attempt.duration_ms,
                        utc_now_iso(),
                    ),
                )
        except sqlite3.Error as exc:
            raise DatabaseError(
                f"Failed to persist OCR attempt for '{source_filename}': {exc}"
            ) from exc

    def get_invoice_by_key(
        self,
        vendor_key: str,
        invoice_number_key: str,
    ) -> PersistedInvoice | None:
        row = self._conn.execute(
            """
            SELECT id, vendor, vendor_key, invoice_number, invoice_number_key,
                   invoice_date, currency, subtotal_paise, tax_paise, total_paise, created_at
            FROM invoices
            WHERE vendor_key = ? AND invoice_number_key = ?;
            """,
            (vendor_key, invoice_number_key),
        ).fetchone()
        return _row_to_persisted_invoice(row) if row is not None else None

    def persist_validated_invoice(
        self,
        run_id: str,
        scan_id: int,
        source_path: str,
        source_filename: str,
        invoice: ValidatedInvoice,
        extracted_json: str,
        created_at: str,
        *,
        normalized_json: str = "null",
    ) -> PersistenceOutcome:
        """Transactionally insert or resolve duplicate/conflict inside ``BEGIN IMMEDIATE``."""
        try:
            with immediate_transaction(self._conn):
                existing = self.get_invoice_by_key(
                    invoice.vendor_key,
                    invoice.invoice_number_key,
                )

                if existing is None:
                    cur = self._conn.execute(
                        """
                        INSERT INTO invoices (
                            vendor, vendor_key, invoice_number, invoice_number_key,
                            invoice_date, currency, subtotal_paise, tax_paise,
                            total_paise, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                        """,
                        (
                            invoice.vendor,
                            invoice.vendor_key,
                            invoice.invoice_number,
                            invoice.invoice_number_key,
                            invoice.invoice_date.isoformat(),
                            invoice.currency,
                            invoice.subtotal_paise,
                            invoice.tax_paise,
                            invoice.total_paise,
                            created_at,
                        ),
                    )
                    assert cur.lastrowid is not None
                    invoice_id = int(cur.lastrowid)
                    disposition = PersistenceDisposition.INSERTED
                    reasons: tuple[ReviewReason, ...] = ()
                    self._insert_scan_result(
                        run_id=run_id,
                        scan_id=scan_id,
                        invoice_id=invoice_id,
                        source_path=source_path,
                        source_filename=source_filename,
                        validation_status=ValidationStatus.VALID,
                        status=disposition,
                        extracted_json=extracted_json,
                        normalized_json=normalized_json,
                        reasons_json="[]",
                        error_message=None,
                    )
                    return PersistenceOutcome(
                        disposition=disposition,
                        invoice_id=invoice_id,
                        reasons=reasons,
                    )

                conflicts = _payload_conflicts(existing, invoice)
                if conflicts:
                    reason = ReviewReason(
                        code=ReviewReasonCode.DUPLICATE_CONFLICT,
                        field=None,
                        message=(
                            f"Conflicting duplicate for existing invoice id={existing.id}: "
                            + "; ".join(conflicts)
                        ),
                        evidence=f"existing_invoice_id={existing.id}",
                    )
                    reasons_json = dumps_json([reason], indent=None)
                    self._insert_scan_result(
                        run_id=run_id,
                        scan_id=scan_id,
                        invoice_id=None,
                        source_path=source_path,
                        source_filename=source_filename,
                        validation_status=ValidationStatus.VALID,
                        status=PersistenceDisposition.NEEDS_REVIEW,
                        extracted_json=extracted_json,
                        normalized_json=normalized_json,
                        reasons_json=reasons_json,
                        error_message=None,
                    )
                    return PersistenceOutcome(
                        disposition=PersistenceDisposition.NEEDS_REVIEW,
                        invoice_id=None,
                        reasons=(reason,),
                    )

                # Matching payload: check whether this exact source_scan was previously accepted.
                prev_accepted = self._conn.execute(
                    """
                    SELECT 1 FROM scan_results
                    WHERE scan_id = ?
                      AND invoice_id = ?
                      AND status IN ('inserted', 'duplicate', 'already_imported')
                    LIMIT 1;
                    """,
                    (scan_id, existing.id),
                ).fetchone()

                disposition = (
                    PersistenceDisposition.ALREADY_IMPORTED
                    if prev_accepted is not None
                    else PersistenceDisposition.DUPLICATE
                )
                self._insert_scan_result(
                    run_id=run_id,
                    scan_id=scan_id,
                    invoice_id=existing.id,
                    source_path=source_path,
                    source_filename=source_filename,
                    validation_status=ValidationStatus.VALID,
                    status=disposition,
                    extracted_json=extracted_json,
                    normalized_json=normalized_json,
                    reasons_json="[]",
                    error_message=None,
                )
                return PersistenceOutcome(
                    disposition=disposition,
                    invoice_id=existing.id,
                    reasons=(),
                )
        except sqlite3.Error as exc:
            raise DatabaseError(
                f"Failed to persist financial outcome for '{source_filename}': {exc}"
            ) from exc

    def _insert_scan_result(
        self,
        *,
        run_id: str,
        scan_id: int | None,
        invoice_id: int | None,
        source_path: str,
        source_filename: str,
        validation_status: ValidationStatus,
        status: PersistenceDisposition,
        extracted_json: str,
        normalized_json: str,
        reasons_json: str,
        error_message: str | None,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO scan_results (
                run_id, scan_id, invoice_id, source_path, source_filename,
                validation_status, status, extracted_json, normalized_json,
                reasons_json, error_message, recorded_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                run_id,
                scan_id,
                invoice_id,
                source_path,
                source_filename,
                validation_status.value,
                status.value,
                extracted_json,
                normalized_json,
                reasons_json,
                error_message,
                utc_now_iso(),
            ),
        )

    def record_non_inserted_result(
        self,
        run_id: str,
        scan_id: int | None,
        source_path: str,
        source_filename: str,
        status: PersistenceDisposition,
        extracted_json: str,
        reasons_json: str,
        *,
        validation_status: ValidationStatus = ValidationStatus.INVALID,
        normalized_json: str = "null",
        error_message: str | None = None,
    ) -> None:
        try:
            with immediate_transaction(self._conn):
                self._insert_scan_result(
                    run_id=run_id,
                    scan_id=scan_id,
                    invoice_id=None,
                    source_path=source_path,
                    source_filename=source_filename,
                    validation_status=validation_status,
                    status=status,
                    extracted_json=extracted_json,
                    normalized_json=normalized_json,
                    reasons_json=reasons_json,
                    error_message=error_message,
                )
        except sqlite3.Error as exc:
            raise DatabaseError(
                f"Failed to record non-inserted result for '{source_filename}': {exc}"
            ) from exc

    def load_run_results(self, run_id: str) -> tuple[ScanResult, ...]:
        """Load persisted scan results and linked OCR attempts for ``run_id``."""
        rows = self._conn.execute(
            """
            SELECT sr.id, sr.scan_id, sr.invoice_id, sr.source_path, sr.source_filename,
                   sr.validation_status, sr.status, sr.extracted_json, sr.normalized_json,
                   sr.reasons_json, sr.error_message,
                   ss.sha256
            FROM scan_results sr
            LEFT JOIN source_scans ss ON ss.id = sr.scan_id
            WHERE sr.run_id = ?
            ORDER BY sr.source_path ASC;
            """,
            (run_id,),
        ).fetchall()

        attempt_rows = self._conn.execute(
            """
            SELECT source_path, attempt_no, outcome, engine, engine_version,
                   config_json, preprocessing_json, raw_ocr_text, error_message, duration_ms
            FROM scan_attempts
            WHERE run_id = ?
            ORDER BY source_path ASC, attempt_no ASC;
            """,
            (run_id,),
        ).fetchall()

        attempts_by_path: dict[str, list[OCRAttempt]] = {}
        for a in attempt_rows:
            cfg_dict = json.loads(str(a["config_json"]))
            prep_list = json.loads(str(a["preprocessing_json"]))
            cfg = OCRConfig(
                language=str(cfg_dict["language"]),
                psm=int(cfg_dict["psm"]),
                timeout_seconds=float(cfg_dict["timeout_seconds"]),
                extra_args=tuple(cfg_dict.get("extra_args", ())),
            )
            attempt = OCRAttempt(
                attempt_no=int(a["attempt_no"]),
                outcome=OCROutcome(str(a["outcome"])),
                raw_text=a["raw_ocr_text"],
                engine=str(a["engine"]),
                engine_version=a["engine_version"],
                config=cfg,
                error=a["error_message"],
                duration_ms=a["duration_ms"],
                preprocessing=tuple(str(p) for p in prep_list),
            )
            attempts_by_path.setdefault(str(a["source_path"]), []).append(attempt)

        results: list[ScanResult] = []
        for row in rows:
            rel_path_str = str(row["source_path"])
            results.append(
                ScanResult(
                    source_filename=str(row["source_filename"]),
                    source_path=Path(rel_path_str),
                    sha256=row["sha256"],
                    attempts=tuple(attempts_by_path.get(rel_path_str, [])),
                    extracted_fields=_deserialize_extracted_fields(str(row["extracted_json"])),
                    normalized_fields=_deserialize_normalized_invoice(str(row["normalized_json"])),
                    validation_status=ValidationStatus(str(row["validation_status"])),
                    disposition=PersistenceDisposition(str(row["status"])),
                    review_reasons=_deserialize_review_reasons(str(row["reasons_json"])),
                    scan_id=int(row["scan_id"]) if row["scan_id"] is not None else None,
                    invoice_id=int(row["invoice_id"]) if row["invoice_id"] is not None else None,
                    error=row["error_message"],
                )
            )
        return tuple(results)

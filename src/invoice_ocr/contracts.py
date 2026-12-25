"""Protocol contracts for OCR engines, persistence repositories, and serializers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Protocol, runtime_checkable

from invoice_ocr.models import (
    ImageInput,
    OCRAttempt,
    OCRConfig,
    PersistenceDisposition,
    ReviewReason,
    RunStatus,
    ScanResult,
    ValidatedInvoice,
)


@dataclass(frozen=True)
class PersistedInvoice:
    """Stored invoice record returned by repository lookups."""

    id: int
    vendor: str
    vendor_key: str
    invoice_number: str
    invoice_number_key: str
    invoice_date: date
    currency: str
    subtotal_paise: int
    tax_paise: int
    total_paise: int
    created_at: str


@dataclass(frozen=True)
class PersistenceOutcome:
    """Outcome of transactional invoice resolution and scan linkage."""

    disposition: PersistenceDisposition
    invoice_id: int | None
    reasons: tuple[ReviewReason, ...] = ()


@runtime_checkable
class OCREngine(Protocol):
    """Contract for local OCR engine adapters."""

    def recognize(
        self,
        image: ImageInput,
        config: OCRConfig,
    ) -> OCRAttempt:
        """Run OCR on ``image`` with ``config`` and return an ``OCRAttempt``."""
        ...


@runtime_checkable
class InvoiceRepository(Protocol):
    """Transactional persistence contract for import runs, evidence, and invoices.

    Implementations must enforce database-level uniqueness on
    ``(vendor_key, invoice_number_key)`` and ``(source_path, sha256)`` and wrap
    lookup-compare-insert sequences in ``BEGIN IMMEDIATE`` transactions rather
    than relying on check-then-insert without locking.
    """

    def start_run(
        self,
        run_id: str,
        started_at: str,
        input_root: str,
        config_json: str,
    ) -> None:
        """Persist the start of a new import run."""
        ...

    def finish_run(
        self,
        run_id: str,
        finished_at: str,
        status: RunStatus,
    ) -> None:
        """Mark an import run as completed or failed."""
        ...

    def upsert_source_scan(
        self,
        source_path: str,
        sha256: str,
        seen_at: str,
    ) -> int:
        """Return existing or newly inserted source_scans.id for ``(source_path, sha256)``."""
        ...

    def record_ocr_attempt(
        self,
        run_id: str,
        scan_id: int | None,
        source_filename: str,
        source_path: str,
        attempt: OCRAttempt,
    ) -> None:
        """Persist raw OCR attempt evidence independently of financial insertion."""
        ...

    def get_invoice_by_key(
        self,
        vendor_key: str,
        invoice_number_key: str,
    ) -> PersistedInvoice | None:
        """Look up a validated invoice by canonical ``(vendor_key, invoice_number_key)``."""
        ...

    def persist_validated_invoice(
        self,
        run_id: str,
        scan_id: int,
        source_path: str,
        source_filename: str,
        invoice: ValidatedInvoice,
        extracted_json: str,
        created_at: str,
    ) -> PersistenceOutcome:
        """Transactionally insert a new invoice or resolve duplicate/conflict linkage."""
        ...

    def record_non_inserted_result(
        self,
        run_id: str,
        scan_id: int | None,
        source_path: str,
        source_filename: str,
        status: PersistenceDisposition,
        extracted_json: str,
        reasons_json: str,
    ) -> None:
        """Persist a ``needs_review`` or ``failed`` scan result."""
        ...

    def load_run_results(self, run_id: str) -> tuple[ScanResult, ...]:
        """Load persisted scan results for ``run_id`` without re-running OCR."""
        ...


@runtime_checkable
class ReportSerializer(Protocol):
    """Contract for deterministic JSON serialization of domain models."""

    def serialize(self, value: object) -> Any:
        """Convert a domain object into JSON-compatible primitives."""
        ...

    def dumps(self, value: object) -> str:
        """Serialize a domain object to a deterministic JSON string."""
        ...

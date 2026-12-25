"""Anchored, label-based field extraction from raw OCR text."""

from __future__ import annotations

from invoice_ocr.models import ExtractedFields, InvoiceField, RawFieldCandidate

_LABEL_ALIASES: dict[str, InvoiceField] = {
    "invoice": InvoiceField.INVOICE_NUMBER,
    "invoice number": InvoiceField.INVOICE_NUMBER,
    "invoice no": InvoiceField.INVOICE_NUMBER,
    "invoice no.": InvoiceField.INVOICE_NUMBER,
    "vendor": InvoiceField.VENDOR,
    "supplier": InvoiceField.VENDOR,
    "date": InvoiceField.INVOICE_DATE,
    "invoice date": InvoiceField.INVOICE_DATE,
    "currency": InvoiceField.CURRENCY,
    "subtotal": InvoiceField.SUBTOTAL,
    "sub total": InvoiceField.SUBTOTAL,
    "sub-total": InvoiceField.SUBTOTAL,
    "tax": InvoiceField.TAX,
    "gst": InvoiceField.TAX,
    "total": InvoiceField.TOTAL,
    "grand total": InvoiceField.TOTAL,
}


def _canonicalize_label(raw_label: str) -> str:
    return " ".join(raw_label.strip().casefold().split())


def extract_fields(raw_text: str) -> ExtractedFields:
    """Extract raw field candidates from ``raw_text`` using anchored label matching.

    Splits each non-empty line on the first colon only, preserves all repeated
    candidates with 1-based line numbers, and ignores unrelated lines.
    """
    buckets: dict[InvoiceField, list[RawFieldCandidate]] = {field: [] for field in InvoiceField}

    for line_number, line in enumerate(raw_text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or ":" not in stripped:
            continue

        raw_label, raw_value = stripped.split(":", 1)
        label_clean = raw_label.strip()
        if not label_clean:
            continue

        canonical = _canonicalize_label(label_clean)
        target_field = _LABEL_ALIASES.get(canonical)
        if target_field is None:
            continue

        buckets[target_field].append(
            RawFieldCandidate(
                label=label_clean,
                value=raw_value.strip(),
                line_number=line_number,
                confidence=None,
            )
        )

    return ExtractedFields(
        invoice_number=tuple(buckets[InvoiceField.INVOICE_NUMBER]),
        vendor=tuple(buckets[InvoiceField.VENDOR]),
        invoice_date=tuple(buckets[InvoiceField.INVOICE_DATE]),
        currency=tuple(buckets[InvoiceField.CURRENCY]),
        subtotal=tuple(buckets[InvoiceField.SUBTOTAL]),
        tax=tuple(buckets[InvoiceField.TAX]),
        total=tuple(buckets[InvoiceField.TOTAL]),
    )

"""Deterministic normalization of extracted invoice field candidates."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from datetime import date
from decimal import Decimal

from invoice_ocr.models import (
    MAX_AMOUNT_PAISE,
    SUPPORTED_CURRENCY,
    DateOrderPolicy,
    ExtractedFields,
    InvoiceField,
    NormalizedInvoice,
    RawFieldCandidate,
    ReviewReason,
    ReviewReasonCode,
)

MISSING_PLACEHOLDERS: frozenset[str] = frozenset(
    {
        "",
        "-",
        "--",
        "n/a",
        "na",
        "none",
        "null",
        "not supplied",
        "[not supplied]",
        "not available",
        "[not available]",
        "unknown",
        "[unknown]",
    }
)

_INVOICE_NUMBER_RE = re.compile(r"^[A-Za-z0-9]+(?:[-/][A-Za-z0-9]+)*$")
_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_SLASH_DATE_RE = re.compile(r"^(\d{2})/(\d{2})/(\d{4})$")
_UNGROUPED_AMOUNT_RE = re.compile(r"^\d+(?:\.\d+)?$")
_GROUPED_AMOUNT_RE = re.compile(r"^\d{1,3}(?:,\d{3})+(?:\.\d+)?$")
_MAX_VENDOR_LEN = 200
_MAX_INVOICE_NUMBER_LEN = 64
_MAX_AMOUNT_TOKEN_LEN = 64


def is_missing_placeholder(raw_value: str) -> bool:
    """Return True when ``raw_value`` is blank or an explicit missing placeholder."""
    return raw_value.strip().casefold() in MISSING_PLACEHOLDERS


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def normalize_vendor(raw_value: str) -> tuple[tuple[str, str] | None, ReviewReason | None]:
    """Normalize a vendor candidate into ``(display_name, vendor_key)``."""
    if is_missing_placeholder(raw_value):
        return None, ReviewReason(
            code=ReviewReasonCode.MISSING_FIELD,
            field=InvoiceField.VENDOR,
            message="Vendor name is missing",
            evidence=raw_value or None,
        )
    if _has_control_chars(raw_value):
        return None, ReviewReason(
            code=ReviewReasonCode.INVALID_IDENTIFIER,
            field=InvoiceField.VENDOR,
            message="Vendor name contains control characters",
            evidence=raw_value,
        )
    collapsed = " ".join(raw_value.split())
    if len(collapsed) > _MAX_VENDOR_LEN:
        return None, ReviewReason(
            code=ReviewReasonCode.INVALID_IDENTIFIER,
            field=InvoiceField.VENDOR,
            message=f"Vendor name exceeds maximum length of {_MAX_VENDOR_LEN}",
            evidence=raw_value,
        )
    display = unicodedata.normalize("NFC", collapsed)
    key = unicodedata.normalize("NFKC", collapsed).casefold()
    return (display, key), None


def normalize_invoice_number(
    raw_value: str,
) -> tuple[tuple[str, str] | None, ReviewReason | None]:
    """Normalize an invoice number into ``(display_number, invoice_number_key)``."""
    if is_missing_placeholder(raw_value):
        return None, ReviewReason(
            code=ReviewReasonCode.MISSING_FIELD,
            field=InvoiceField.INVOICE_NUMBER,
            message="Invoice number is missing",
            evidence=raw_value or None,
        )
    cleaned = raw_value.strip()
    if len(cleaned) > _MAX_INVOICE_NUMBER_LEN or not _INVOICE_NUMBER_RE.match(cleaned):
        return None, ReviewReason(
            code=ReviewReasonCode.INVALID_IDENTIFIER,
            field=InvoiceField.INVOICE_NUMBER,
            message="Invoice number contains invalid or ambiguous characters",
            evidence=raw_value,
        )
    return (cleaned, cleaned.casefold()), None


def _try_calendar_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def normalize_date(
    raw_value: str,
    *,
    policy: DateOrderPolicy = DateOrderPolicy.DMY,
) -> tuple[date | None, ReviewReason | None]:
    """Parse ISO or configured slash date strictly into ``datetime.date``."""
    if is_missing_placeholder(raw_value):
        return None, ReviewReason(
            code=ReviewReasonCode.MISSING_FIELD,
            field=InvoiceField.INVOICE_DATE,
            message="Invoice date is missing",
            evidence=raw_value or None,
        )

    cleaned = raw_value.strip()
    iso_match = _ISO_DATE_RE.match(cleaned)
    if iso_match:
        parsed = _try_calendar_date(
            int(iso_match.group(1)),
            int(iso_match.group(2)),
            int(iso_match.group(3)),
        )
        if parsed is None:
            return None, ReviewReason(
                code=ReviewReasonCode.INVALID_DATE,
                field=InvoiceField.INVOICE_DATE,
                message="Invalid calendar date",
                evidence=raw_value,
            )
        return parsed, None

    slash_match = _SLASH_DATE_RE.match(cleaned)
    if slash_match:
        p1 = int(slash_match.group(1))
        p2 = int(slash_match.group(2))
        year = int(slash_match.group(3))

        if policy == DateOrderPolicy.DMY:
            parsed = _try_calendar_date(year, p2, p1)
            if parsed is None:
                return None, ReviewReason(
                    code=ReviewReasonCode.INVALID_DATE,
                    field=InvoiceField.INVOICE_DATE,
                    message="Invalid DMY calendar date",
                    evidence=raw_value,
                )
            return parsed, None

        if policy == DateOrderPolicy.MDY:
            parsed = _try_calendar_date(year, p1, p2)
            if parsed is None:
                return None, ReviewReason(
                    code=ReviewReasonCode.INVALID_DATE,
                    field=InvoiceField.INVOICE_DATE,
                    message="Invalid MDY calendar date",
                    evidence=raw_value,
                )
            return parsed, None

        # Strict mode: accept only if unambiguous.
        dmy_date = _try_calendar_date(year, p2, p1)
        mdy_date = _try_calendar_date(year, p1, p2)
        if dmy_date is None and mdy_date is None:
            return None, ReviewReason(
                code=ReviewReasonCode.INVALID_DATE,
                field=InvoiceField.INVOICE_DATE,
                message="Invalid slash-formatted calendar date",
                evidence=raw_value,
            )
        if dmy_date is not None and mdy_date is not None and dmy_date != mdy_date:
            return None, ReviewReason(
                code=ReviewReasonCode.AMBIGUOUS_DATE,
                field=InvoiceField.INVOICE_DATE,
                message="Ambiguous slash date under strict date policy",
                evidence=raw_value,
            )
        return dmy_date or mdy_date, None

    return None, ReviewReason(
        code=ReviewReasonCode.INVALID_DATE,
        field=InvoiceField.INVOICE_DATE,
        message="Unsupported or malformed date format",
        evidence=raw_value,
    )


def normalize_currency(raw_value: str) -> tuple[str | None, ReviewReason | None]:
    """Normalize explicit currency code."""
    if is_missing_placeholder(raw_value):
        return None, ReviewReason(
            code=ReviewReasonCode.MISSING_FIELD,
            field=InvoiceField.CURRENCY,
            message="Currency is missing",
            evidence=raw_value or None,
        )
    cleaned = raw_value.strip().upper()
    if cleaned != SUPPORTED_CURRENCY:
        return None, ReviewReason(
            code=ReviewReasonCode.UNSUPPORTED_CURRENCY,
            field=InvoiceField.CURRENCY,
            message=(
                f"Unsupported currency {raw_value.strip()!r}; "
                f"only {SUPPORTED_CURRENCY} is supported"
            ),
            evidence=raw_value,
        )
    return SUPPORTED_CURRENCY, None


def normalize_money(
    raw_value: str,
    *,
    field: InvoiceField,
) -> tuple[int | None, ReviewReason | None]:
    """Parse a strict monetary token via ``Decimal`` into bounded integer paise."""
    if is_missing_placeholder(raw_value):
        return None, ReviewReason(
            code=ReviewReasonCode.MISSING_FIELD,
            field=field,
            message=f"Monetary field '{field.value}' is missing",
            evidence=raw_value or None,
        )

    cleaned = raw_value.strip()
    if len(cleaned) > _MAX_AMOUNT_TOKEN_LEN:
        return None, ReviewReason(
            code=ReviewReasonCode.INVALID_AMOUNT,
            field=field,
            message=f"Monetary token for '{field.value}' exceeds maximum length",
            evidence=raw_value,
        )

    if cleaned.startswith("-"):
        return None, ReviewReason(
            code=ReviewReasonCode.NEGATIVE_AMOUNT,
            field=field,
            message=f"Negative monetary amount is not permitted for '{field.value}'",
            evidence=raw_value,
        )

    if "?" in cleaned:
        return None, ReviewReason(
            code=ReviewReasonCode.AMBIGUOUS_AMOUNT,
            field=field,
            message=f"Ambiguous character in monetary amount for '{field.value}'",
            evidence=raw_value,
        )

    if not (_UNGROUPED_AMOUNT_RE.match(cleaned) or _GROUPED_AMOUNT_RE.match(cleaned)):
        return None, ReviewReason(
            code=ReviewReasonCode.INVALID_AMOUNT,
            field=field,
            message=f"Malformed monetary amount for '{field.value}'",
            evidence=raw_value,
        )

    if "." in cleaned:
        fractional = cleaned.split(".", 1)[1]
        if len(fractional) > 2:
            return None, ReviewReason(
                code=ReviewReasonCode.EXCESSIVE_PRECISION,
                field=field,
                message=f"Monetary amount for '{field.value}' has more than 2 decimal places",
                evidence=raw_value,
            )

    canonical_decimal = Decimal(cleaned.replace(",", ""))
    paise = int(canonical_decimal * Decimal(100))
    if paise < 0 or paise > MAX_AMOUNT_PAISE:
        return None, ReviewReason(
            code=ReviewReasonCode.AMOUNT_OUT_OF_RANGE,
            field=field,
            message=f"Monetary amount for '{field.value}' exceeds allowed bounds",
            evidence=raw_value,
        )
    return paise, None


def _resolve_field[T, K](
    candidates: tuple[RawFieldCandidate, ...],
    field: InvoiceField,
    parse_fn: Callable[[str], tuple[T | None, ReviewReason | None]],
    key_fn: Callable[[T], K],
) -> tuple[T | None, list[ReviewReason]]:
    """Resolve zero, one, or multiple candidates for a single field without guessing."""
    if not candidates:
        return None, [
            ReviewReason(
                code=ReviewReasonCode.MISSING_FIELD,
                field=field,
                message=f"Missing required field '{field.value}'",
            )
        ]

    parsed_items: list[T | None] = []
    item_reasons: list[ReviewReason] = []
    for cand in candidates:
        val, err = parse_fn(cand.value)
        parsed_items.append(val)
        if err is not None:
            item_reasons.append(err)

    if len(candidates) == 1:
        if item_reasons:
            return None, item_reasons
        return parsed_items[0], []

    if all(r.code == ReviewReasonCode.MISSING_FIELD for r in item_reasons) and len(
        item_reasons
    ) == len(candidates):
        return None, [item_reasons[0]]

    if item_reasons:
        return None, [
            *item_reasons,
            ReviewReason(
                code=ReviewReasonCode.CONFLICTING_FIELD_CANDIDATES,
                field=field,
                message=f"Conflicting or malformed repeated candidates for '{field.value}'",
                evidence=" | ".join(c.value for c in candidates),
            ),
        ]

    keys = {key_fn(item) for item in parsed_items if item is not None}
    if len(keys) != 1:
        return None, [
            ReviewReason(
                code=ReviewReasonCode.CONFLICTING_FIELD_CANDIDATES,
                field=field,
                message=f"Conflicting values for repeated field '{field.value}'",
                evidence=" | ".join(c.value for c in candidates),
            )
        ]

    return parsed_items[0], []


def normalize_extracted_fields(
    extracted: ExtractedFields,
    *,
    date_order: DateOrderPolicy = DateOrderPolicy.DMY,
) -> tuple[NormalizedInvoice, tuple[ReviewReason, ...]]:
    """Normalize all extracted field candidates and collect structured reasons."""
    reasons: list[ReviewReason] = []

    inv_pair, inv_reasons = _resolve_field(
        extracted.invoice_number,
        InvoiceField.INVOICE_NUMBER,
        normalize_invoice_number,
        lambda pair: pair[1],
    )
    reasons.extend(inv_reasons)
    invoice_number, invoice_number_key = inv_pair if inv_pair is not None else (None, None)

    vendor_pair, vendor_reasons = _resolve_field(
        extracted.vendor,
        InvoiceField.VENDOR,
        normalize_vendor,
        lambda pair: pair[1],
    )
    reasons.extend(vendor_reasons)
    vendor, vendor_key = vendor_pair if vendor_pair is not None else (None, None)

    invoice_date, date_reasons = _resolve_field(
        extracted.invoice_date,
        InvoiceField.INVOICE_DATE,
        lambda raw: normalize_date(raw, policy=date_order),
        lambda d: d,
    )
    reasons.extend(date_reasons)

    currency, curr_reasons = _resolve_field(
        extracted.currency,
        InvoiceField.CURRENCY,
        normalize_currency,
        lambda c: c,
    )
    reasons.extend(curr_reasons)

    subtotal_paise, sub_reasons = _resolve_field(
        extracted.subtotal,
        InvoiceField.SUBTOTAL,
        lambda raw: normalize_money(raw, field=InvoiceField.SUBTOTAL),
        lambda m: m,
    )
    reasons.extend(sub_reasons)

    tax_paise, tax_reasons = _resolve_field(
        extracted.tax,
        InvoiceField.TAX,
        lambda raw: normalize_money(raw, field=InvoiceField.TAX),
        lambda m: m,
    )
    reasons.extend(tax_reasons)

    total_paise, tot_reasons = _resolve_field(
        extracted.total,
        InvoiceField.TOTAL,
        lambda raw: normalize_money(raw, field=InvoiceField.TOTAL),
        lambda m: m,
    )
    reasons.extend(tot_reasons)

    normalized = NormalizedInvoice(
        invoice_number=invoice_number,
        invoice_number_key=invoice_number_key,
        vendor=vendor,
        vendor_key=vendor_key,
        invoice_date=invoice_date,
        currency=currency,
        subtotal_paise=subtotal_paise,
        tax_paise=tax_paise,
        total_paise=total_paise,
    )
    return normalized, tuple(reasons)

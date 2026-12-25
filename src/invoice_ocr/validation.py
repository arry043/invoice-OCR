"""Pure financial and business-rule validation engine."""

from __future__ import annotations

from invoice_ocr.models import (
    MAX_AMOUNT_PAISE,
    SUPPORTED_CURRENCY,
    InvoiceField,
    NormalizedInvoice,
    ReviewReason,
    ReviewReasonCode,
    ValidatedInvoice,
    ValidationResult,
    ValidationStatus,
)


def _deduplicate_reasons(reasons: list[ReviewReason]) -> tuple[ReviewReason, ...]:
    seen: set[tuple[ReviewReasonCode, InvoiceField | None, str, str | None]] = set()
    unique: list[ReviewReason] = []
    for reason in reasons:
        key = (reason.code, reason.field, reason.message, reason.evidence)
        if key not in seen:
            seen.add(key)
            unique.append(reason)
    return tuple(unique)


def validate_invoice(
    candidate: NormalizedInvoice,
    reasons: tuple[ReviewReason, ...] = (),
) -> ValidationResult:
    """Validate a normalized invoice candidate without automatic correction.

    Collects all independent issues across required fields, currency, bounds,
    and exact integer-paise arithmetic. Returns a ``ValidatedInvoice`` payload
    only when every check passes and no unresolved reasons exist.
    """
    collected: list[ReviewReason] = list(reasons)
    fields_with_prior_reasons = {r.field for r in reasons if r.field is not None}

    if (
        candidate.invoice_number is None
        or candidate.invoice_number_key is None
        or not candidate.invoice_number.strip()
        or not candidate.invoice_number_key.strip()
    ) and InvoiceField.INVOICE_NUMBER not in fields_with_prior_reasons:
        collected.append(
            ReviewReason(
                code=ReviewReasonCode.MISSING_FIELD,
                field=InvoiceField.INVOICE_NUMBER,
                message="Required field 'invoice_number' is missing or empty",
            )
        )

    if (
        candidate.vendor is None
        or candidate.vendor_key is None
        or not candidate.vendor.strip()
        or not candidate.vendor_key.strip()
    ) and InvoiceField.VENDOR not in fields_with_prior_reasons:
        collected.append(
            ReviewReason(
                code=ReviewReasonCode.MISSING_FIELD,
                field=InvoiceField.VENDOR,
                message="Required field 'vendor' is missing or empty",
            )
        )

    if (
        candidate.invoice_date is None
        and InvoiceField.INVOICE_DATE not in fields_with_prior_reasons
    ):
        collected.append(
            ReviewReason(
                code=ReviewReasonCode.MISSING_FIELD,
                field=InvoiceField.INVOICE_DATE,
                message="Required field 'invoice_date' is missing",
            )
        )

    if candidate.currency is None:
        if InvoiceField.CURRENCY not in fields_with_prior_reasons:
            collected.append(
                ReviewReason(
                    code=ReviewReasonCode.MISSING_FIELD,
                    field=InvoiceField.CURRENCY,
                    message="Required field 'currency' is missing",
                )
            )
    elif (
        candidate.currency != SUPPORTED_CURRENCY
        and InvoiceField.CURRENCY not in fields_with_prior_reasons
    ):
        collected.append(
            ReviewReason(
                code=ReviewReasonCode.UNSUPPORTED_CURRENCY,
                field=InvoiceField.CURRENCY,
                message=f"Unsupported currency {candidate.currency!r}",
                evidence=candidate.currency,
            )
        )

    monetary_fields = (
        (InvoiceField.SUBTOTAL, candidate.subtotal_paise),
        (InvoiceField.TAX, candidate.tax_paise),
        (InvoiceField.TOTAL, candidate.total_paise),
    )
    for field, amount in monetary_fields:
        if amount is None:
            if field not in fields_with_prior_reasons:
                collected.append(
                    ReviewReason(
                        code=ReviewReasonCode.MISSING_FIELD,
                        field=field,
                        message=f"Required monetary field '{field.value}' is missing",
                    )
                )
        elif (amount < 0 or amount > MAX_AMOUNT_PAISE) and field not in fields_with_prior_reasons:
            collected.append(
                ReviewReason(
                    code=ReviewReasonCode.AMOUNT_OUT_OF_RANGE,
                    field=field,
                    message=f"Monetary field '{field.value}' is out of bounds",
                    evidence=str(amount),
                )
            )

    # Exact arithmetic check runs only when all three amounts are present and reliable.
    if (
        candidate.subtotal_paise is not None
        and candidate.tax_paise is not None
        and candidate.total_paise is not None
        and InvoiceField.SUBTOTAL not in fields_with_prior_reasons
        and InvoiceField.TAX not in fields_with_prior_reasons
        and InvoiceField.TOTAL not in fields_with_prior_reasons
    ):
        expected_total = candidate.subtotal_paise + candidate.tax_paise
        if expected_total != candidate.total_paise:
            collected.append(
                ReviewReason(
                    code=ReviewReasonCode.TOTAL_MISMATCH,
                    field=InvoiceField.TOTAL,
                    message=(
                        f"Expected total {expected_total} paise "
                        f"({candidate.subtotal_paise} + {candidate.tax_paise}), "
                        f"got {candidate.total_paise} paise"
                    ),
                    evidence=str(candidate.total_paise),
                )
            )

    deduped = _deduplicate_reasons(collected)
    if deduped:
        return ValidationResult(
            status=ValidationStatus.INVALID,
            normalized=candidate,
            validated_invoice=None,
            reasons=deduped,
        )

    assert candidate.invoice_number is not None
    assert candidate.invoice_number_key is not None
    assert candidate.vendor is not None
    assert candidate.vendor_key is not None
    assert candidate.invoice_date is not None
    assert candidate.currency is not None
    assert candidate.subtotal_paise is not None
    assert candidate.tax_paise is not None
    assert candidate.total_paise is not None

    validated = ValidatedInvoice(
        invoice_number=candidate.invoice_number,
        invoice_number_key=candidate.invoice_number_key,
        vendor=candidate.vendor,
        vendor_key=candidate.vendor_key,
        invoice_date=candidate.invoice_date,
        currency=candidate.currency,
        subtotal_paise=candidate.subtotal_paise,
        tax_paise=candidate.tax_paise,
        total_paise=candidate.total_paise,
    )
    return ValidationResult(
        status=ValidationStatus.VALID,
        normalized=candidate,
        validated_invoice=validated,
        reasons=(),
    )

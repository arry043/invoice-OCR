"""Unit tests for the pure financial and business-rule validation engine."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from invoice_ocr.models import (
    MAX_AMOUNT_PAISE,
    InvoiceField,
    NormalizedInvoice,
    ReviewReason,
    ReviewReasonCode,
    ValidationStatus,
)
from invoice_ocr.validation import validate_invoice


def _valid_candidate(**overrides: object) -> NormalizedInvoice:
    base = NormalizedInvoice(
        invoice_number="TNM-101",
        invoice_number_key="tnm-101",
        vendor="Acme Office Supplies",
        vendor_key="acme office supplies",
        invoice_date=date(2026, 10, 1),
        currency="INR",
        subtotal_paise=120050,
        tax_paise=21609,
        total_paise=141659,
    )
    return replace(base, **overrides)  # type: ignore[arg-type]


def test_valid_invoice_and_zero_tax_and_zero_all() -> None:
    res = validate_invoice(_valid_candidate())
    assert res.status == ValidationStatus.VALID
    assert res.validated_invoice is not None
    assert res.reasons == ()

    zero_tax = validate_invoice(
        _valid_candidate(subtotal_paise=100000, tax_paise=0, total_paise=100000)
    )
    assert zero_tax.status == ValidationStatus.VALID
    assert zero_tax.validated_invoice is not None
    assert zero_tax.validated_invoice.tax_paise == 0

    zero_all = validate_invoice(_valid_candidate(subtotal_paise=0, tax_paise=0, total_paise=0))
    assert zero_all.status == ValidationStatus.VALID
    assert zero_all.validated_invoice is not None

    max_vals = validate_invoice(
        _valid_candidate(subtotal_paise=MAX_AMOUNT_PAISE, tax_paise=0, total_paise=MAX_AMOUNT_PAISE)
    )
    assert max_vals.status == ValidationStatus.VALID


@pytest.mark.parametrize(
    ("field_name", "expected_field"),
    [
        ("invoice_number", InvoiceField.INVOICE_NUMBER),
        ("vendor", InvoiceField.VENDOR),
        ("invoice_date", InvoiceField.INVOICE_DATE),
        ("currency", InvoiceField.CURRENCY),
        ("subtotal_paise", InvoiceField.SUBTOTAL),
        ("tax_paise", InvoiceField.TAX),
        ("total_paise", InvoiceField.TOTAL),
    ],
)
def test_missing_required_fields_matrix(field_name: str, expected_field: InvoiceField) -> None:
    candidate = _valid_candidate(**{field_name: None})
    res = validate_invoice(candidate)
    assert res.status == ValidationStatus.INVALID
    assert res.validated_invoice is None
    assert len(res.reasons) == 1
    assert res.reasons[0].code == ReviewReasonCode.MISSING_FIELD
    assert res.reasons[0].field == expected_field


def test_empty_identity_and_unsupported_currency() -> None:
    candidate = _valid_candidate(invoice_number="   ", vendor="", currency="USD")
    res = validate_invoice(candidate)
    assert res.status == ValidationStatus.INVALID
    assert res.validated_invoice is None
    assert {r.field for r in res.reasons} == {
        InvoiceField.INVOICE_NUMBER,
        InvoiceField.VENDOR,
        InvoiceField.CURRENCY,
    }


def test_exact_arithmetic_and_one_paisa_mismatch() -> None:
    mismatch = validate_invoice(_valid_candidate(total_paise=141660))
    assert mismatch.status == ValidationStatus.INVALID
    assert mismatch.validated_invoice is None
    assert len(mismatch.reasons) == 1
    assert mismatch.reasons[0].code == ReviewReasonCode.TOTAL_MISMATCH
    assert mismatch.reasons[0].evidence == "141660"


def test_arithmetic_evaluated_independently_of_missing_date_and_skipped_when_amount_missing() -> (
    None
):
    missing_date_and_mismatch = validate_invoice(
        _valid_candidate(invoice_date=None, total_paise=141660)
    )
    assert missing_date_and_mismatch.status == ValidationStatus.INVALID
    assert {r.code for r in missing_date_and_mismatch.reasons} == {
        ReviewReasonCode.MISSING_FIELD,
        ReviewReasonCode.TOTAL_MISMATCH,
    }

    missing_total = validate_invoice(_valid_candidate(total_paise=None))
    assert [r.code for r in missing_total.reasons] == [ReviewReasonCode.MISSING_FIELD]


def test_reason_deduplication_and_no_automatic_correction() -> None:
    prior = (
        ReviewReason(
            code=ReviewReasonCode.MISSING_FIELD,
            field=InvoiceField.INVOICE_DATE,
            message="Invoice date is missing",
            evidence="[not supplied]",
        ),
        ReviewReason(
            code=ReviewReasonCode.AMBIGUOUS_AMOUNT,
            field=InvoiceField.TOTAL,
            message="Ambiguous total",
            evidence="11?0.00",
        ),
    )
    candidate = _valid_candidate(
        invoice_number="TNM-103",
        invoice_number_key="tnm-103",
        vendor="Gamma Paper Co",
        vendor_key="gamma paper co",
        invoice_date=None,
        subtotal_paise=100000,
        tax_paise=18000,
        total_paise=None,
    )
    res = validate_invoice(candidate, prior)
    assert res.status == ValidationStatus.INVALID
    assert res.validated_invoice is None
    # Should preserve the 2 prior reasons without duplicating MISSING_FIELD for date/total
    assert res.reasons == prior
    assert res.normalized.total_paise is None
    assert res.normalized.invoice_date is None

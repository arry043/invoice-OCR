"""Unit tests for vendor/invoice normalization, candidate conflicts, and fixture texts."""

from __future__ import annotations

from datetime import date

import pytest

from invoice_ocr.extraction import extract_fields
from invoice_ocr.models import DateOrderPolicy, InvoiceField, ReviewReasonCode
from invoice_ocr.normalization import (
    normalize_currency,
    normalize_extracted_fields,
    normalize_invoice_number,
    normalize_vendor,
)


def test_vendor_normalization_and_unicode_folding() -> None:
    v1, e1 = normalize_vendor("ACME   OFFICE SUPPLIES")
    v2, e2 = normalize_vendor("Acme Office Supplies")
    assert e1 is None and e2 is None
    assert v1 is not None and v2 is not None
    assert v1[1] == "acme office supplies"
    assert v1[1] == v2[1]
    assert v1[0] == "ACME OFFICE SUPPLIES"
    assert v2[0] == "Acme Office Supplies"

    # Rejects control characters and placeholders
    bad, err = normalize_vendor("Acme\x00Co")
    assert bad is None and err is not None
    assert err.code == ReviewReasonCode.INVALID_IDENTIFIER


def test_invoice_number_normalization_preserves_leading_zeros_and_rejects_ambiguous() -> None:
    ok, err = normalize_invoice_number(" 007/TNM-101 ")
    assert err is None
    assert ok == ("007/TNM-101", "007/tnm-101")

    for bad_token in ("TNM-10?", "TNM 101", "TNM_101"):
        val, bad_err = normalize_invoice_number(bad_token)
        assert val is None and bad_err is not None
        assert bad_err.code == ReviewReasonCode.INVALID_IDENTIFIER


def test_currency_normalization() -> None:
    for valid in ("INR", "inr", " Inr "):
        val, err = normalize_currency(valid)
        assert val == "INR" and err is None

    val, err = normalize_currency("USD")
    assert val is None and err is not None
    assert err.code == ReviewReasonCode.UNSUPPORTED_CURRENCY


def test_repeated_candidates_agree_vs_conflict() -> None:
    agree_text = (
        "Invoice: TNM-101\n"
        "Vendor: Acme Office Supplies\n"
        "Vendor: ACME OFFICE SUPPLIES\n"
        "Date: 01/10/2026\n"
        "Date: 2026-10-01\n"
        "Currency: INR\n"
        "Subtotal: 1,200.50\n"
        "Subtotal: 1200.50\n"
        "Tax: 216.09\n"
        "Total: 1,416.59\n"
    )
    norm, reasons = normalize_extracted_fields(
        extract_fields(agree_text),
        date_order=DateOrderPolicy.DMY,
    )
    assert reasons == ()
    assert norm.vendor_key == "acme office supplies"
    assert norm.invoice_date == date(2026, 10, 1)
    assert norm.subtotal_paise == 120050

    conflict_text = (
        "Invoice: TNM-101\n"
        "Invoice: TNM-102\n"
        "Vendor: Acme Office Supplies\n"
        "Date: 2026-10-01\n"
        "Currency: INR\n"
        "Subtotal: 1200.50\n"
        "Tax: 216.09\n"
        "Total: 1416.59\n"
        "Total: 1416.69\n"
    )
    norm_bad, bad_reasons = normalize_extracted_fields(extract_fields(conflict_text))
    assert norm_bad.invoice_number is None
    assert norm_bad.total_paise is None
    assert {r.field for r in bad_reasons} == {InvoiceField.INVOICE_NUMBER, InvoiceField.TOTAL}
    assert all(r.code == ReviewReasonCode.CONFLICTING_FIELD_CANDIDATES for r in bad_reasons)


@pytest.mark.parametrize(
    ("ocr_text", "expected_date", "expected_total", "expected_codes"),
    [
        (
            "Invoice: TNM-101\nVendor: Acme Office Supplies\nDate: 2026-10-01\n"
            "Currency: INR\nSubtotal: 1200.50\nTax: 216.09\nTotal: 1416.59\n",
            date(2026, 10, 1),
            141659,
            set(),
        ),
        (
            "Invoice: TNM-101\nVendor: ACME OFFICE SUPPLIES\nDate: 01/10/2026\n"
            "Currency: INR\nSubtotal: 1,200.50\nTax: 216.09\nTotal: 1,416.59\n",
            date(2026, 10, 1),
            141659,
            set(),
        ),
        (
            "Invoice: TNM-102\nVendor: Beta Print Studio\nDate: 2026-10-02\n"
            "Currency: INR\nSubtotal: 1500.00\nTax: 270.00\nTotal: 1770.00\n",
            date(2026, 10, 2),
            177000,
            set(),
        ),
        (
            "Invoice: TNM-103\nVendor: Gamma Paper Co\nDate: [not supplied]\n"
            "Currency: INR\nSubtotal: 1000.00\nTax: 180.00\nTotal: 11?0.00\n",
            None,
            None,
            {ReviewReasonCode.MISSING_FIELD, ReviewReasonCode.AMBIGUOUS_AMOUNT},
        ),
    ],
)
def test_fixture_equivalent_ocr_text_normalization(
    ocr_text: str,
    expected_date: date | None,
    expected_total: int | None,
    expected_codes: set[ReviewReasonCode],
) -> None:
    norm, reasons = normalize_extracted_fields(
        extract_fields(ocr_text),
        date_order=DateOrderPolicy.DMY,
    )
    assert norm.invoice_date == expected_date
    assert norm.total_paise == expected_total
    assert {r.code for r in reasons} == expected_codes

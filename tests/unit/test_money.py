"""Unit tests for strict monetary grammar and exact integer paise conversion."""

from __future__ import annotations

import pytest

from invoice_ocr.models import InvoiceField, ReviewReasonCode
from invoice_ocr.normalization import normalize_money


@pytest.mark.parametrize(
    ("raw", "expected_paise"),
    [
        ("1200", 120000),
        ("1200.5", 120050),
        ("1200.50", 120050),
        ("1,200.50", 120050),
        ("0", 0),
        ("0.00", 0),
        ("216.09", 21609),
        ("1,416.59", 141659),
        ("10,000,000,000,000.00", 10**15),
    ],
)
def test_valid_money_to_paise(raw: str, expected_paise: int) -> None:
    paise, reason = normalize_money(raw, field=InvoiceField.TOTAL)
    assert paise == expected_paise
    assert reason is None


@pytest.mark.parametrize(
    ("raw", "expected_code"),
    [
        ("11?0.00", ReviewReasonCode.AMBIGUOUS_AMOUNT),
        ("1,20.50", ReviewReasonCode.INVALID_AMOUNT),
        ("12,00.50", ReviewReasonCode.INVALID_AMOUNT),
        ("1.234", ReviewReasonCode.EXCESSIVE_PRECISION),
        ("1.200,50", ReviewReasonCode.INVALID_AMOUNT),
        ("1e3", ReviewReasonCode.INVALID_AMOUNT),
        ("1E3", ReviewReasonCode.INVALID_AMOUNT),
        ("-100.00", ReviewReasonCode.NEGATIVE_AMOUNT),
        ("+100.00", ReviewReasonCode.INVALID_AMOUNT),
        ("NaN", ReviewReasonCode.INVALID_AMOUNT),
        ("Infinity", ReviewReasonCode.INVALID_AMOUNT),
        ("12..50", ReviewReasonCode.INVALID_AMOUNT),
        ("1 200.50", ReviewReasonCode.INVALID_AMOUNT),
        ("10,000,000,000,000.01", ReviewReasonCode.AMOUNT_OUT_OF_RANGE),
        ("9" * 100, ReviewReasonCode.INVALID_AMOUNT),
        ("", ReviewReasonCode.MISSING_FIELD),
        ("N/A", ReviewReasonCode.MISSING_FIELD),
    ],
)
def test_invalid_and_ambiguous_money(raw: str, expected_code: ReviewReasonCode) -> None:
    paise, reason = normalize_money(raw, field=InvoiceField.TOTAL)
    assert paise is None
    assert reason is not None
    assert reason.code == expected_code

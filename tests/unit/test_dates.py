"""Unit tests for strict calendar date normalization."""

from __future__ import annotations

from datetime import date

import pytest

from invoice_ocr.models import DateOrderPolicy, ReviewReasonCode
from invoice_ocr.normalization import normalize_date


@pytest.mark.parametrize(
    ("raw", "policy", "expected"),
    [
        ("2026-10-01", DateOrderPolicy.DMY, date(2026, 10, 1)),
        ("2026-10-01", DateOrderPolicy.STRICT, date(2026, 10, 1)),
        ("01/10/2026", DateOrderPolicy.DMY, date(2026, 10, 1)),
        ("01/10/2026", DateOrderPolicy.MDY, date(2026, 1, 10)),
        ("25/10/2026", DateOrderPolicy.STRICT, date(2026, 10, 25)),
        ("05/05/2026", DateOrderPolicy.STRICT, date(2026, 5, 5)),
        ("2024-02-29", DateOrderPolicy.DMY, date(2024, 2, 29)),
    ],
)
def test_valid_dates(raw: str, policy: DateOrderPolicy, expected: date) -> None:
    parsed, reason = normalize_date(raw, policy=policy)
    assert parsed == expected
    assert reason is None


@pytest.mark.parametrize(
    ("raw", "policy", "expected_code"),
    [
        ("01/10/2026", DateOrderPolicy.STRICT, ReviewReasonCode.AMBIGUOUS_DATE),
        ("31/02/2026", DateOrderPolicy.DMY, ReviewReasonCode.INVALID_DATE),
        ("2026-13-01", DateOrderPolicy.DMY, ReviewReasonCode.INVALID_DATE),
        ("2025-02-29", DateOrderPolicy.DMY, ReviewReasonCode.INVALID_DATE),
        ("01/10/26", DateOrderPolicy.DMY, ReviewReasonCode.INVALID_DATE),
        ("15/01/2026", DateOrderPolicy.MDY, ReviewReasonCode.INVALID_DATE),  # no DMY fallback
        ("2026/10/01", DateOrderPolicy.DMY, ReviewReasonCode.INVALID_DATE),
        ("[not supplied]", DateOrderPolicy.DMY, ReviewReasonCode.MISSING_FIELD),
        ("", DateOrderPolicy.DMY, ReviewReasonCode.MISSING_FIELD),
    ],
)
def test_invalid_and_ambiguous_dates(
    raw: str,
    policy: DateOrderPolicy,
    expected_code: ReviewReasonCode,
) -> None:
    parsed, reason = normalize_date(raw, policy=policy)
    assert parsed is None
    assert reason is not None
    assert reason.code == expected_code

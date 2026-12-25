"""Unit tests for anchored label-based field extraction."""

from __future__ import annotations

from invoice_ocr.extraction import extract_fields
from invoice_ocr.models import InvoiceField


def test_extract_all_seven_fields_with_aliases_and_line_numbers() -> None:
    text = (
        "SYNTHETIC TEST INVOICE\n"
        "  Invoice No.: TNM-101\n"
        "Supplier: Acme: Office Supplies\n"
        "Invoice Date: 2026-10-01\n"
        "Currency: INR\n"
        "Sub-total: 1,200.50\n"
        "GST: 216.09\n"
        "Grand Total: 1,416.59\n"
    )
    extracted = extract_fields(text)
    assert extracted.invoice_number[0].value == "TNM-101"
    assert extracted.invoice_number[0].label == "Invoice No."
    assert extracted.invoice_number[0].line_number == 2
    # Split on first colon only
    assert extracted.vendor[0].value == "Acme: Office Supplies"
    assert extracted.invoice_date[0].value == "2026-10-01"
    assert extracted.currency[0].value == "INR"
    assert extracted.subtotal[0].value == "1,200.50"
    assert extracted.tax[0].value == "216.09"
    assert extracted.total[0].value == "1,416.59"


def test_extract_does_not_collide_subtotal_total_or_unrelated_labels() -> None:
    text = (
        "GSTIN: 27ABCDE1234F1Z5\n"
        "Tax Rate: 18%\n"
        "Balance Due: 500.00\n"
        "Amount Paid: 0.00\n"
        "Subtotal: 1000.00\n"
        "Invoice Date: 2026-10-02\n"
    )
    extracted = extract_fields(text)
    assert len(extracted.subtotal) == 1
    assert extracted.total == ()
    assert len(extracted.invoice_date) == 1
    assert extracted.invoice_number == ()
    assert extracted.tax == ()


def test_extract_preserves_empty_placeholders_and_repeated_candidates() -> None:
    text = "Invoice: TNM-103\nDate: [not supplied]\nVendor:\nTotal: 1000.00\nGrand Total: 1000.00\n"
    extracted = extract_fields(text)
    assert extracted.invoice_date[0].value == "[not supplied]"
    assert extracted.vendor[0].value == ""
    assert len(extracted.candidates_for(InvoiceField.TOTAL)) == 2
    assert extracted.total[0].line_number == 4
    assert extracted.total[1].line_number == 5

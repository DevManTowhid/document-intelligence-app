import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.main import parse_decimal, parse_date, validate_invoice


def test_unambiguous_amounts():
    assert parse_decimal("1,000.00") == (parse_decimal("1000.00")[0], None)
    assert parse_decimal("1.000,00")[0] == parse_decimal("1000.00")[0]


def test_ambiguous_amount_rejected():
    value, error = parse_decimal("1,234")
    assert value is None
    assert error == "ambiguous_single_separator_three_digits"


def test_ambiguous_date_rejected():
    value, error = parse_date("03/04/2026")
    assert value is None
    assert error == "ambiguous_date_order"


def test_validation_never_repairs_total():
    fields = {
        "invoice_number": {"value": "INV-1", "status": "evidence_verified"},
        "invoice_date": {"value": "2026-12-01", "status": "evidence_verified"},
        "supplier_name": {"value": "Supplier Ltd", "status": "evidence_verified"},
        "customer_name": {"value": "Buyer Ltd", "status": "evidence_verified"},
        "subtotal": {"value": "100.00", "status": "evidence_verified"},
        "tax": {"value": "15.00", "status": "evidence_verified"},
        "total": {"value": "120.00", "status": "evidence_verified"},
        "currency": {"value": "USD", "status": "evidence_verified"},
    }
    result = validate_invoice({"fields": fields, "line_items": []}, "gemini_structured_output", [])
    assert any(issue["code"] == "subtotal_tax_total_mismatch" for issue in result["issues"])
    assert fields["total"]["value"] == "120.00"


def test_offline_extractor_reads_whitespace_aligned_line_item():
    from app.main import regex_extract
    source = """INVOICE
Invoice Number: INV-TEST-1
Invoice Date: 2026-12-01
Supplier: Example Supplier Ltd.
Bill To: Example Customer Ltd.
Currency: USD
Description                         Qty       Unit price       Amount
A4 paper box                         2          250.00          500.00
Subtotal: 500.00
Tax: 75.00
TOTAL: 575.00
"""
    result = regex_extract(source)
    assert result["fields"]["invoice_number"]["value"] == "INV-TEST-1"
    assert result["fields"]["supplier_name"]["value"] == "Example Supplier Ltd."
    assert len(result["line_items"]) == 1
    assert result["line_items"][0]["description"]["value"] == "A4 paper box"

from datetime import date
from decimal import Decimal
from hashlib import sha256
from io import BytesIO

import pytest
from PIL import Image, ImageDraw
from pypdf import PdfWriter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from fixtures.generate_invoice import SAMPLE_LINES, write_invoice
from src.invoice import DocumentError, parse_invoice, read_invoice


def test_extracts_actual_pdf_and_hashes_the_same_bytes(tmp_path, monkeypatch):
    pdf = tmp_path / "invoice.pdf"
    write_invoice(pdf)
    original = pdf.read_bytes()
    write_invoice(pdf)
    assert pdf.read_bytes() == original

    changed = tmp_path / "changed.pdf"
    write_invoice(changed, (*SAMPLE_LINES[:1], "Invoice Ref: DEMO-002", *SAMPLE_LINES[2:]))
    changed_bytes = changed.read_bytes()

    def read_then_replace(path):
        assert path == pdf
        path.write_bytes(changed_bytes)
        return original

    monkeypatch.setattr(type(pdf), "read_bytes", read_then_replace)
    digest, invoice = read_invoice(pdf)
    assert digest == sha256(original).digest()
    assert invoice.reference == "DEMO-001"
    assert invoice.invoice_date == date(2026, 1, 15)
    assert invoice.currency == "USD"
    assert (invoice.subtotal, invoice.tax, invoice.total) == (
        Decimal("0.10"), Decimal("0.20"), Decimal("0.30")
    )


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("Invoice Ref: DEMO-001", "", "missing or empty fields: Invoice Ref"),
        ("Currency: USD", "Currency:", "missing or empty fields: Currency"),
        ("Tax: 0.20", "Tax: 0.20\nTax: 0.20", "duplicate field: Tax"),
        ("Invoice Ref: DEMO-001", "Invoice Ref: bad ref", "invalid fields: Invoice Ref"),
        ("Invoice Date: 2026-01-15", "Invoice Date: 2026-02-29", "invalid fields: Invoice Date"),
        ("Invoice Date: 2026-01-15", "Invoice Date: 20260115", "invalid fields: Invoice Date"),
        ("Currency: USD", "Currency: KRW", "invalid fields: Currency"),
        ("Subtotal: 0.10", "Subtotal: 1e-1", "invalid fields: Subtotal"),
        ("Tax: 0.20", "Tax: -0.20", "invalid fields: Tax"),
        ("Tax: 0.20", "Tax: 0.200", "invalid fields: Tax"),
        ("Tax: 0.20", "Tax: NaN", "invalid fields: Tax"),
        ("Total: 0.30", "Total: 10000000000.00", "invalid fields: Total"),
        ("Total: 0.30", "Total: 0.31", "Total must equal Subtotal plus Tax"),
        ("SYNTHETIC INVOICE", "OTHER DOCUMENT", "expected SYNTHETIC INVOICE"),
        ("Tax: 0.20", "Discount: 0.20", "unexpected line in invoice layout"),
    ],
)
def test_rejects_invalid_fields(old, new, message):
    with pytest.raises(DocumentError, match=message):
        parse_invoice("\n".join(SAMPLE_LINES).replace(old, new))


def test_exact_upper_bound_and_zero_tax():
    invoice = parse_invoice(
        "\n".join((*SAMPLE_LINES[:4], "Subtotal: 9999999999.99", "Tax: 0.00", "Total: 9999999999.99"))
    )
    assert invoice.total == Decimal("9999999999.99")


@pytest.mark.parametrize("content", [b"", b"private input", b"%PDF-1.7\n1 0 obj\n<<"])
def test_rejects_malformed_pdf(tmp_path, content):
    path = tmp_path / "malformed.pdf"
    path.write_bytes(content)
    with pytest.raises(DocumentError, match="malformed or unreadable PDF"):
        read_invoice(path)


def test_rejects_unreadable_path(tmp_path):
    with pytest.raises(DocumentError, match="could not read the local PDF file"):
        read_invoice(tmp_path / "missing.pdf")


def test_rejects_image_only_pdf(tmp_path):
    path = tmp_path / "scan.pdf"
    raster = Image.new("RGB", (300, 40), "white")
    ImageDraw.Draw(raster).text((5, 5), SAMPLE_LINES[0], fill="black")
    pdf = canvas.Canvas(str(path), invariant=1)
    pdf.drawImage(ImageReader(raster), 72, 720)
    pdf.showPage()
    pdf.save()

    with pytest.raises(DocumentError, match="PDF has no extractable text"):
        read_invoice(path)


@pytest.mark.parametrize(("pages", "encrypted", "message"), [
    (2, False, "expected a single-page PDF"),
    (1, True, "encrypted PDFs are unsupported"),
])
def test_rejects_unsupported_pdfs(tmp_path, pages, encrypted, message):
    path = tmp_path / "unsupported.pdf"
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=612, height=792)
    if encrypted:
        writer.encrypt("synthetic-test-password")
    output = BytesIO()
    writer.write(output)
    path.write_bytes(output.getvalue())

    with pytest.raises(DocumentError, match=message):
        read_invoice(path)

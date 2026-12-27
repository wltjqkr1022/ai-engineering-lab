import argparse
from pathlib import Path

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas


SAMPLE_LINES = (
    "SYNTHETIC INVOICE",
    "Invoice Ref: DEMO-001",
    "Invoice Date: 2026-01-15",
    "Currency: USD",
    "Subtotal: 0.10",
    "Tax: 0.20",
    "Total: 0.30",
)


ITEMIZED_LINES = (
    *SAMPLE_LINES[:4],
    "Subtotal: 3.50",
    "Tax: 0.35",
    "Total: 3.85",
    "ITEMS",
    "Seed packet | 2 | 1.25 | 2.50",
    "Garden tag | 1 | 1.00 | 1.00",
)


def write_invoice(path: Path, lines: tuple[str, ...] = SAMPLE_LINES) -> None:
    pdf = canvas.Canvas(str(path), pagesize=letter, invariant=1)
    text = pdf.beginText(72, 720)
    text.setFont("Helvetica", 12)
    text.setLeading(20)
    for line in lines:
        text.textLine(line)
    pdf.drawText(text)
    pdf.showPage()
    pdf.save()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate a deterministic synthetic invoice.")
    parser.add_argument("output", type=Path, help="destination PDF path")
    parser.add_argument("--items", action="store_true", help="include two synthetic line items")
    args = parser.parse_args()
    write_invoice(args.output, ITEMIZED_LINES if args.items else SAMPLE_LINES)

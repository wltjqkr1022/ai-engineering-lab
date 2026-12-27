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
    write_invoice(parser.parse_args().output)

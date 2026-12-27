import re
from datetime import date
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator, model_validator
from pypdf import PdfReader


class DocumentError(Exception):
    """A safe diagnostic for a rejected document."""


HEADER = "SYNTHETIC INVOICE"
ITEMS_HEADER = "ITEMS"
FIELDS = {
    "Invoice Ref": "reference",
    "Invoice Date": "invoice_date",
    "Currency": "currency",
    "Subtotal": "subtotal",
    "Tax": "tax",
    "Total": "total",
}
LABELS = {name: label for label, name in FIELDS.items()}


def parse_amount(value: object) -> Decimal:
    if not isinstance(value, str) or not re.fullmatch(r"(?:0|[1-9][0-9]{0,9})\.[0-9]{2}", value):
        raise ValueError("invalid amount")
    return Decimal(value)


class Invoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reference: str
    invoice_date: date
    currency: Literal["USD", "EUR"]
    subtotal: Decimal
    tax: Decimal
    total: Decimal

    @field_validator("reference")
    @classmethod
    def validate_reference(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9-]{0,31}", value):
            raise ValueError("invalid invoice reference")
        return value

    @field_validator("invoice_date", mode="before", json_schema_input_type=str)
    @classmethod
    def validate_date(cls, value: object) -> date:
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError("invalid invoice date")
        return date.fromisoformat(value)

    @field_validator("subtotal", "tax", "total", mode="before", json_schema_input_type=str)
    @classmethod
    def validate_amount(cls, value: object) -> Decimal:
        return parse_amount(value)

    @model_validator(mode="after")
    def validate_total(self) -> Self:
        if self.subtotal + self.tax != self.total:
            raise ValueError("total does not equal subtotal plus tax")
        return self


def parse_invoice(text: str) -> Invoice:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        raise DocumentError("PDF has no extractable text")
    if lines[0] != HEADER:
        raise DocumentError("expected SYNTHETIC INVOICE as the first line")

    values = {}
    for line in lines[1:]:
        label, separator, value = line.partition(":")
        if not separator or label not in FIELDS:
            raise DocumentError("unexpected line in invoice layout")
        name = FIELDS[label]
        if name in values:
            raise DocumentError(f"duplicate field: {label}")
        values[name] = value.strip()

    missing = [label for label, name in FIELDS.items() if not values.get(name)]
    if missing:
        raise DocumentError(f"missing or empty fields: {', '.join(missing)}")
    try:
        return Invoice.model_validate(values)
    except ValidationError as error:
        details = error.errors(include_input=False, include_context=False, include_url=False)
        labels = [LABELS[item["loc"][0]] for item in details if item["loc"]]
        if labels:
            raise DocumentError(f"invalid fields: {', '.join(labels)}") from None
        raise DocumentError("Total must equal Subtotal plus Tax") from None


def split_invoice(text: str) -> tuple[str, list[str]]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if ITEMS_HEADER not in lines:
        return "\n".join(lines), []
    index = lines.index(ITEMS_HEADER)
    items = lines[index + 1:]
    if not 1 <= len(items) <= 20 or ITEMS_HEADER in items:
        raise DocumentError("expected one ITEMS section with 1 to 20 rows")
    return "\n".join(lines[:index]), items


def read_pdf_text(path: Path) -> tuple[bytes, str]:
    try:
        pdf = path.read_bytes()
    except OSError:
        raise DocumentError("could not read the local PDF file") from None

    try:
        reader = PdfReader(BytesIO(pdf), strict=True)
        if reader.is_encrypted:
            raise DocumentError("encrypted PDFs are unsupported")
        if len(reader.pages) != 1:
            raise DocumentError("expected a single-page PDF")
        text = reader.pages[0].extract_text()
    except DocumentError:
        raise
    except Exception:
        # Third-party PDF errors can include input data and vary by PDF structure.
        raise DocumentError("malformed or unreadable PDF") from None

    return sha256(pdf).digest(), text


def read_invoice(path: Path) -> tuple[bytes, Invoice]:
    digest, text = read_pdf_text(path)
    header, _ = split_invoice(text)
    return digest, parse_invoice(header)

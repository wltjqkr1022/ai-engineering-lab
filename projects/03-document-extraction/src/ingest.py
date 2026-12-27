import argparse
import json
import logging
import os
import sys
from contextlib import closing
from pathlib import Path

import psycopg

from src.invoice import DocumentError, Invoice, read_invoice, read_pdf_text
from src.llm import DEFAULT_MODEL, ExtractionError, LineItem, ModelAdapter, OpenAIResponses, extract_invoice


class DatabaseError(Exception):
    """A safe diagnostic for an unconfirmed write."""


INSERT_INVOICE = """
    INSERT INTO extracted_invoices
        (pdf_sha256, reference, invoice_date, currency, subtotal, tax, total)
    VALUES (%s, %s, %s, %s, %s, %s, %s)
    ON CONFLICT (pdf_sha256) DO NOTHING
"""


def store_items(connection, digest: bytes, header: tuple, items: list[LineItem]) -> bool:
    stored_header = connection.execute(
        """SELECT reference, invoice_date, currency, subtotal, tax, total
           FROM extracted_invoices WHERE pdf_sha256 = %s FOR UPDATE""",
        (digest,),
    ).fetchone()
    if stored_header != header:
        raise DatabaseError("existing invoice header disagrees with extracted header")

    expected = [
        (number, item.description, item.quantity, item.unit_amount, item.line_amount)
        for number, item in enumerate(items, start=1)
    ]
    existing = connection.execute(
        """SELECT line_number, description, quantity, unit_amount, line_amount
           FROM extracted_invoice_items WHERE pdf_sha256 = %s ORDER BY line_number""",
        (digest,),
    ).fetchall()
    if existing:
        if existing != expected:
            raise DatabaseError("existing line items disagree with extracted line items")
        return False

    with connection.cursor() as cursor:
        cursor.executemany(
            """INSERT INTO extracted_invoice_items
               (pdf_sha256, line_number, description, quantity, unit_amount, line_amount)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            [(digest, *row) for row in expected],
        )
    return True


def store_invoice(
    database_url: str, digest: bytes, invoice: Invoice, *, items: list[LineItem] | None = None
) -> str:
    try:
        connection = psycopg.connect(database_url, connect_timeout=5)
    except psycopg.Error:
        raise DatabaseError("could not connect to PostgreSQL; check DATABASE_URL") from None

    # Closing the connection rolls back any transaction that did not commit.
    with closing(connection):
        try:
            header = (
                invoice.reference, invoice.invoice_date, invoice.currency,
                invoice.subtotal, invoice.tax, invoice.total,
            )
            result = connection.execute(INSERT_INVOICE, (digest, *header))
            inserted = result.rowcount == 1
            enriched = items is not None and store_items(connection, digest, header, items)
        except psycopg.Error:
            raise DatabaseError("PostgreSQL rejected the write; check the schema and permissions") from None

        try:
            connection.commit()
        except psycopg.Error:
            raise DatabaseError("could not confirm PostgreSQL commit; retry the same PDF") from None
    if inserted:
        return "inserted"
    return "enriched" if enriched else "duplicate"


def main(argv: list[str] | None = None, *, adapter: ModelAdapter | None = None) -> int:
    parser = argparse.ArgumentParser(description="Extract and store a synthetic PDF invoice.")
    parser.add_argument("pdf", type=Path, help="path to a local PDF")
    parser.add_argument("--llm", action="store_true", help="send invoice text to OpenAI for item extraction")
    args = parser.parse_args(argv)

    # pypdf diagnostics can contain document data. The CLI prints safe errors.
    pdf_logger = logging.getLogger("pypdf")
    pdf_logger.addHandler(logging.NullHandler())
    pdf_logger.propagate = False

    try:
        items = None
        if args.llm:
            digest, text = read_pdf_text(args.pdf)
            if adapter is None:
                api_key = os.environ.get("OPENAI_API_KEY", "").strip()
                if not api_key:
                    raise ExtractionError("set OPENAI_API_KEY for --llm")
                model = os.environ.get("OPENAI_MODEL", "").strip() or DEFAULT_MODEL
                adapter = OpenAIResponses(model, api_key)
            extracted = extract_invoice(text, adapter)
            invoice, items = extracted.invoice, extracted.items
        else:
            digest, invoice = read_invoice(args.pdf)
        database_url = os.environ.get("DATABASE_URL", "").strip()
        if not database_url:
            raise DatabaseError("set DATABASE_URL to connect to PostgreSQL")
        status = store_invoice(database_url, digest, invoice, items=items)
    except (DocumentError, DatabaseError, ExtractionError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    print(json.dumps({"status": status}))
    return 0


if __name__ == "__main__":
    sys.exit(main())

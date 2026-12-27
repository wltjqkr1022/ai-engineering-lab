import argparse
import json
import logging
import os
import sys
from contextlib import closing
from pathlib import Path

import psycopg

from src.invoice import DocumentError, Invoice, read_invoice


class DatabaseError(Exception):
    """A safe diagnostic for an unconfirmed write."""


INSERT_INVOICE = """
    INSERT INTO extracted_invoices
        (pdf_sha256, reference, invoice_date, currency, subtotal, tax, total)
    VALUES (%s, %s, %s, %s, %s, %s, %s)
    ON CONFLICT (pdf_sha256) DO NOTHING
"""


def store_invoice(database_url: str, digest: bytes, invoice: Invoice) -> bool:
    try:
        connection = psycopg.connect(database_url, connect_timeout=5)
    except psycopg.Error:
        raise DatabaseError("could not connect to PostgreSQL; check DATABASE_URL") from None

    # Closing the connection rolls back any transaction that did not commit.
    with closing(connection):
        try:
            result = connection.execute(
                INSERT_INVOICE,
                (
                    digest,
                    invoice.reference,
                    invoice.invoice_date,
                    invoice.currency,
                    invoice.subtotal,
                    invoice.tax,
                    invoice.total,
                ),
            )
            inserted = result.rowcount == 1
        except psycopg.Error:
            raise DatabaseError("PostgreSQL rejected the write; check the schema and permissions") from None

        try:
            connection.commit()
        except psycopg.Error:
            raise DatabaseError("could not confirm PostgreSQL commit; retry the same PDF") from None
    return inserted


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract and store a synthetic PDF invoice.")
    parser.add_argument("pdf", type=Path, help="path to a local PDF")
    args = parser.parse_args()

    # pypdf diagnostics can contain document data. The CLI prints safe errors.
    pdf_logger = logging.getLogger("pypdf")
    pdf_logger.addHandler(logging.NullHandler())
    pdf_logger.propagate = False

    try:
        digest, invoice = read_invoice(args.pdf)
        database_url = os.environ.get("DATABASE_URL", "").strip()
        if not database_url:
            raise DatabaseError("set DATABASE_URL to connect to PostgreSQL")
        inserted = store_invoice(database_url, digest, invoice)
    except (DocumentError, DatabaseError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    print(json.dumps({"status": "inserted" if inserted else "duplicate"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())

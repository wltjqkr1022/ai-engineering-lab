import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from fixtures.generate_invoice import SAMPLE_LINES, write_invoice
from src import ingest
from src.invoice import read_invoice


PROJECT = Path(__file__).resolve().parents[1]
SCHEMA = (PROJECT / "schema.sql").read_text()


def run_cli(path, database_url):
    env = os.environ.copy()
    env["DATABASE_URL"] = database_url
    return subprocess.run(
        [sys.executable, "-m", "src.ingest", str(path)],
        cwd=PROJECT,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )


def status(result):
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    return json.loads(result.stdout)["status"]


@pytest.fixture
def database():
    test_url = os.environ.get("TEST_DATABASE_URL")
    if not test_url:
        pytest.skip("set TEST_DATABASE_URL to an isolated PostgreSQL test database")

    schema = f"invoice_test_{uuid4().hex}"
    with psycopg.connect(test_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            url = make_conninfo(test_url, options=f"-c search_path={schema}")
            with psycopg.connect(url) as conn:
                conn.execute(SCHEMA)
            yield url
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


@pytest.fixture
def invoice_pdf(tmp_path):
    path = tmp_path / "invoice.pdf"
    write_invoice(path)
    return path


def count_rows(database):
    with psycopg.connect(database) as conn:
        return conn.execute("SELECT count(*) FROM extracted_invoices").fetchone()[0]


def test_cli_validates_before_connecting(tmp_path):
    path = tmp_path / "invalid.pdf"
    write_invoice(path, (*SAMPLE_LINES[:-1], "Total: PRIVATE-INVALID-VALUE"))
    result = run_cli(path, "")
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == "error: invalid fields: Total\n"


def test_cli_reports_missing_config(invoice_pdf):
    result = run_cli(invoice_pdf, "")
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == "error: set DATABASE_URL to connect to PostgreSQL\n"


def test_cli_does_not_echo_bad_dsn(invoice_pdf):
    result = run_cli(invoice_pdf, "secret_option=PRIVATE-DSN-VALUE")
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == "error: could not connect to PostgreSQL; check DATABASE_URL\n"


def test_cli_persists_exact_fields_and_deduplicates_bytes(database, invoice_pdf, tmp_path):
    assert status(run_cli(invoice_pdf, database)) == "inserted"
    renamed = shutil.copyfile(invoice_pdf, tmp_path / "renamed.pdf")
    assert status(run_cli(renamed, database)) == "duplicate"

    with psycopg.connect(database) as conn:
        conn.execute(SCHEMA)
        rows = conn.execute("""
            SELECT pdf_sha256, reference, invoice_date, currency, subtotal, tax, total
            FROM extracted_invoices
        """).fetchall()
    assert rows == [(
        sha256(invoice_pdf.read_bytes()).digest(), "DEMO-001", date(2026, 1, 15),
        "USD", Decimal("0.10"), Decimal("0.20"), Decimal("0.30"),
    )]

    write_invoice(invoice_pdf, (*SAMPLE_LINES[:3], "Currency: EUR", *SAMPLE_LINES[4:]))
    assert status(run_cli(invoice_pdf, database)) == "inserted"
    assert status(run_cli(invoice_pdf, database)) == "duplicate"
    assert count_rows(database) == 2


def test_concurrent_cli_submissions_have_one_winner(database, invoice_pdf):
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: run_cli(invoice_pdf, database), range(6)))
    assert sorted(map(status, results)) == ["duplicate"] * 5 + ["inserted"]
    assert count_rows(database) == 1


def test_rejected_write_has_no_partial_row(database, invoice_pdf):
    with psycopg.connect(database) as conn:
        conn.execute("ALTER TABLE extracted_invoices ADD CHECK (currency = 'EUR')")
    result = run_cli(invoice_pdf, database)
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == "error: PostgreSQL rejected the write; check the schema and permissions\n"
    assert count_rows(database) == 0


def test_rollback_and_safe_cli_retry_after_commit_rejection(database, invoice_pdf):
    with psycopg.connect(database) as conn:
        conn.execute("CREATE TABLE allowed_references (reference text PRIMARY KEY)")
        conn.execute("""
            ALTER TABLE extracted_invoices ADD
                FOREIGN KEY (reference) REFERENCES allowed_references (reference)
                DEFERRABLE INITIALLY DEFERRED
        """)

    result = run_cli(invoice_pdf, database)
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == "error: could not confirm PostgreSQL commit; retry the same PDF\n"
    assert count_rows(database) == 0

    with psycopg.connect(database) as conn:
        conn.execute("INSERT INTO allowed_references VALUES (%s)", ("DEMO-001",))
    assert status(run_cli(invoice_pdf, database)) == "inserted"
    assert status(run_cli(invoice_pdf, database)) == "duplicate"
    assert count_rows(database) == 1


def test_retry_after_simulated_lost_commit_acknowledgement(database, invoice_pdf, monkeypatch):
    class LostAcknowledgement(psycopg.Connection):
        def commit(self):
            super().commit()
            raise psycopg.OperationalError("simulated lost acknowledgement")

    digest, invoice = read_invoice(invoice_pdf)
    with monkeypatch.context() as patch:
        patch.setattr(ingest.psycopg, "connect", LostAcknowledgement.connect)
        with pytest.raises(ingest.DatabaseError, match="could not confirm PostgreSQL commit"):
            ingest.store_invoice(database, digest, invoice)

    assert status(run_cli(invoice_pdf, database)) == "duplicate"
    assert count_rows(database) == 1

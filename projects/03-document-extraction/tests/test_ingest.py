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

from fixtures.generate_invoice import ITEMIZED_LINES, SAMPLE_LINES, write_invoice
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


@pytest.fixture
def itemized_pdf(tmp_path):
    path = tmp_path / "synthetic-itemized.pdf"
    write_invoice(path, ITEMIZED_LINES)
    return path


@pytest.fixture
def model_result():
    return {
        "invoice": {
            "reference": "DEMO-001", "invoice_date": "2026-01-15", "currency": "USD",
            "subtotal": "3.50", "tax": "0.35", "total": "3.85",
        },
        "items": [
            {"description": "Seed packet", "quantity": 2, "unit_amount": "1.25", "line_amount": "2.50"},
            {"description": "Garden tag", "quantity": 1, "unit_amount": "1.00", "line_amount": "1.00"},
        ],
    }


class FakeModel:
    def __init__(self, result):
        self.result = result

    def extract(self, text):
        assert text == "\n".join(ITEMIZED_LINES)
        return json.dumps(self.result)


def item_rows(database):
    with psycopg.connect(database) as conn:
        return conn.execute("""
            SELECT line_number, description, quantity, unit_amount, line_amount
            FROM extracted_invoice_items ORDER BY line_number
        """).fetchall()


def test_llm_cli_requires_key(itemized_pdf, monkeypatch, capsys):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert ingest.main(["--llm", str(itemized_pdf)]) == 1
    assert capsys.readouterr() == ("", "error: set OPENAI_API_KEY for --llm\n")


@pytest.mark.parametrize(("field", "value"), [
    ("quantity", True), ("quantity", 10001), ("description", ""),
    ("unit_amount", 1.25), ("unit_amount", "1.250"), ("line_amount", "2.49"),
])
def test_llm_rejects_invalid_item_fields(itemized_pdf, model_result, field, value, capsys):
    model_result["items"][0][field] = value
    assert ingest.main(["--llm", str(itemized_pdf)], adapter=FakeModel(model_result)) == 1
    assert capsys.readouterr() == (
        "", "error: model returned invalid invoice fields or inconsistent amounts\n"
    )


@pytest.mark.parametrize("case", ["line sum", "invoice sum", "header", "count", "missing field"])
def test_llm_rejects_inconsistent_extraction(itemized_pdf, model_result, case, capsys):
    if case == "line sum":
        model_result["items"][0].update(unit_amount="1.00", line_amount="2.00")
    elif case == "invoice sum":
        model_result["invoice"]["total"] = "4.00"
    elif case == "header":
        model_result["invoice"]["currency"] = "EUR"
    elif case == "count":
        model_result["items"] = [
            {"description": "Combined", "quantity": 1, "unit_amount": "3.50", "line_amount": "3.50"}
        ]
    else:
        del model_result["invoice"]["reference"]
    assert ingest.main(["--llm", str(itemized_pdf)], adapter=FakeModel(model_result)) == 1
    output, error = capsys.readouterr()
    assert output == ""
    assert "model" in error


def test_llm_schema_upgrade_enriches_existing_header(database, itemized_pdf, model_result, monkeypatch, capsys):
    with psycopg.connect(database) as conn:
        conn.execute("DROP TABLE extracted_invoice_items")
    assert status(run_cli(itemized_pdf, database)) == "inserted"
    with psycopg.connect(database) as conn:
        conn.execute(SCHEMA)
        conn.execute(SCHEMA)
    assert count_rows(database) == 1
    monkeypatch.setenv("DATABASE_URL", database)
    args = ["--llm", str(itemized_pdf)]
    assert ingest.main(args, adapter=FakeModel(model_result)) == 0
    assert json.loads(capsys.readouterr().out) == {"status": "enriched"}
    assert item_rows(database) == [
        (1, "Seed packet", 2, Decimal("1.25"), Decimal("2.50")),
        (2, "Garden tag", 1, Decimal("1.00"), Decimal("1.00")),
    ]
    assert ingest.main(args, adapter=FakeModel(model_result)) == 0
    assert json.loads(capsys.readouterr().out) == {"status": "duplicate"}
    assert status(run_cli(itemized_pdf, database)) == "duplicate"


def test_llm_adapter_uses_responses_transport(database, itemized_pdf, model_result, monkeypatch, capsys):
    from unittest.mock import Mock

    connection = Mock()
    connection.getresponse.return_value.status = 200
    connection.getresponse.return_value.read.return_value = json.dumps({
        "status": "completed",
        "output": [
            {"type": "reasoning"},
            {"type": "message", "role": "assistant", "status": "completed",
             "content": [{"type": "output_text", "text": json.dumps(model_result)}]},
        ],
    }).encode()
    factory = Mock(return_value=connection)
    openai_responses = ingest.OpenAIResponses
    monkeypatch.setattr(
        ingest, "OpenAIResponses",
        lambda model, api_key: openai_responses(model, api_key, factory),
    )
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-fake-key")
    monkeypatch.setenv("OPENAI_MODEL", "synthetic-fake-model")
    monkeypatch.setenv("DATABASE_URL", database)

    assert ingest.main(["--llm", str(itemized_pdf)]) == 0
    assert json.loads(capsys.readouterr().out) == {"status": "inserted"}
    factory.assert_called_once_with("api.openai.com", timeout=30)
    connection.close.assert_called_once()
    request = connection.request.call_args
    assert request.args == ("POST", "/v1/responses")
    payload = json.loads(request.kwargs["body"])
    assert payload["input"] == "\n".join(ITEMIZED_LINES)
    assert str(itemized_pdf) not in request.kwargs["body"]
    assert payload["store"] is False
    assert payload["model"] == "synthetic-fake-model"
    assert payload["text"]["format"]["strict"] is True
    assert len(item_rows(database)) == 2


@pytest.mark.parametrize("failure", ["malformed", "incomplete", "refusal", "timeout", "http", "invalid JSON"])
def test_llm_provider_errors_never_write(database, itemized_pdf, monkeypatch, capsys, failure):
    from unittest.mock import Mock

    connection = Mock()
    response = connection.getresponse.return_value
    response.status = 503 if failure == "http" else 200
    part = {"type": "refusal", "refusal": "PRIVATE"} if failure == "refusal" else {
        "type": "output_text", "text": "{PRIVATE"
    }
    response.read.return_value = b"PRIVATE" if failure == "malformed" else json.dumps({
        "status": "incomplete" if failure == "incomplete" else "completed",
        "output": [{"type": "message", "role": "assistant", "status": "completed", "content": [part]}],
    }).encode()
    if failure == "timeout":
        connection.request.side_effect = TimeoutError("PRIVATE")

    monkeypatch.setenv("DATABASE_URL", database)
    adapter = ingest.OpenAIResponses("fake-model", "fake-key", Mock(return_value=connection))
    assert ingest.main(["--llm", str(itemized_pdf)], adapter=adapter) == 1
    stdout, stderr = capsys.readouterr()
    assert stdout == ""
    assert stderr.startswith("error:")
    assert "PRIVATE" not in stderr
    assert count_rows(database) == 0
    assert item_rows(database) == []


@pytest.mark.parametrize("conflict", ["header", "items"])
def test_llm_rejects_conflicts_without_overwrite(database, itemized_pdf, model_result, monkeypatch, capsys, conflict):
    monkeypatch.setenv("DATABASE_URL", database)
    args = ["--llm", str(itemized_pdf)]
    if conflict == "header":
        assert status(run_cli(itemized_pdf, database)) == "inserted"
        with psycopg.connect(database) as conn:
            conn.execute("UPDATE extracted_invoices SET currency = 'EUR'")
    else:
        assert ingest.main(args, adapter=FakeModel(model_result)) == 0
        capsys.readouterr()
        model_result["items"][0]["description"] = "Different description"

    assert ingest.main(args, adapter=FakeModel(model_result)) == 1
    stdout, stderr = capsys.readouterr()
    assert stdout == ""
    assert "disagree" in stderr
    assert count_rows(database) == 1
    if conflict == "header":
        with psycopg.connect(database) as conn:
            assert conn.execute("SELECT currency FROM extracted_invoices").fetchone() == ("EUR",)
        assert item_rows(database) == []
    else:
        assert item_rows(database)[0][1] == "Seed packet"


@pytest.mark.parametrize("existing_header", [False, True])
def test_llm_line_failure_rolls_back_transaction(
    database, itemized_pdf, model_result, monkeypatch, capsys, existing_header
):
    if existing_header:
        assert status(run_cli(itemized_pdf, database)) == "inserted"
    with psycopg.connect(database) as conn:
        conn.execute("ALTER TABLE extracted_invoice_items ADD CONSTRAINT reject_second CHECK (line_number < 2)")
    monkeypatch.setenv("DATABASE_URL", database)
    args = ["--llm", str(itemized_pdf)]
    assert ingest.main(args, adapter=FakeModel(model_result)) == 1
    assert capsys.readouterr().out == ""
    assert count_rows(database) == int(existing_header)
    assert item_rows(database) == []

    with psycopg.connect(database) as conn:
        conn.execute("ALTER TABLE extracted_invoice_items DROP CONSTRAINT reject_second")
    assert ingest.main(args, adapter=FakeModel(model_result)) == 0
    assert json.loads(capsys.readouterr().out) == {
        "status": "enriched" if existing_header else "inserted"
    }
    assert len(item_rows(database)) == 2


def test_concurrent_llm_writes_have_one_winner(database, itemized_pdf, model_result):
    from src.invoice import read_pdf_text
    from src.llm import extract_invoice

    digest, text = read_pdf_text(itemized_pdf)
    result = extract_invoice(text, FakeModel(model_result))
    with ThreadPoolExecutor(max_workers=6) as pool:
        outcomes = list(pool.map(
            lambda _: ingest.store_invoice(database, digest, result.invoice, items=result.items), range(6)
        ))
    assert sorted(outcomes) == ["duplicate"] * 5 + ["inserted"]
    assert count_rows(database) == 1
    assert len(item_rows(database)) == 2


def test_llm_rejects_header_only_pdf_without_calling_model(invoice_pdf, capsys):
    assert ingest.main(["--llm", str(invoice_pdf)], adapter=FakeModel(None)) == 1
    assert capsys.readouterr() == ("", "error: LLM mode requires an ITEMS section\n")


def test_llm_rejects_duplicate_json_fields(itemized_pdf, model_result, capsys):
    from unittest.mock import Mock

    adapter = Mock()
    adapter.extract.return_value = json.dumps(model_result).replace(
        '"quantity": 2', '"quantity": 1, "quantity": 2'
    )
    assert ingest.main(["--llm", str(itemized_pdf)], adapter=adapter) == 1
    assert capsys.readouterr() == (
        "", "error: model returned invalid invoice fields or inconsistent amounts\n"
    )

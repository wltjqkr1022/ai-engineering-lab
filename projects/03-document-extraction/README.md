# Document Extraction & Idempotent Processing

This project extracts six header fields from a synthetic text-based invoice PDF with pypdf, validates them with Pydantic, and commits one PostgreSQL invoice per distinct PDF. The default CLI works locally without an API key. Explicitly opting into `--llm` also extracts and saves line items using OpenAI Responses.

## Set up locally

Use Python 3.11 or later, a running PostgreSQL instance, and the PostgreSQL command-line tools. From the repository root, create a virtual environment and a fresh database. The examples assume your local role can connect on port 5432 and create databases. Set `DATABASE_URL` for your own local instance and keep credentials out of the repository.

```sh
cd projects/03-document-extraction
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
createdb -h localhost document_extraction
export DATABASE_URL='postgresql://localhost:5432/document_extraction'
psql -X "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction -f schema.sql
```

For ingestion alone, install `requirements.txt`. The development requirements also install pytest and the synthetic fixture generator's PDF library. Reapply `schema.sql` to an initialized database with the same command. It preserves existing rows. For an existing Project 03 database, run the same command before using `--llm`. The upgrade adds `extracted_invoice_items` and leaves existing headers in place.

## Supported invoice layout

Use a single, unencrypted PDF page with selectable text in one column. The first nonblank line must be `SYNTHETIC INVOICE`. Each following nonblank line must contain one of the labels below, a colon, and its value. Fields may appear in any order and each must appear exactly once. The parser ignores blank lines and trims surrounding whitespace from lines and values. Labels and codes are case-sensitive.

```text
SYNTHETIC INVOICE
Invoice Ref: DEMO-001
Invoice Date: 2026-01-15
Currency: USD
Subtotal: 0.10
Tax: 0.20
Total: 0.30
```

| Field | Validation |
| --- | --- |
| Invoice Ref | 1–32 ASCII uppercase letters, digits or hyphens, starting with a letter or digit |
| Invoice Date | Calendar date in `YYYY-MM-DD` form |
| Currency | `USD` or `EUR` |
| Subtotal, Tax, Total | Nonnegative fixed-point amounts from `0.00` to `9999999999.99`, with two decimal places and no leading zeroes except for amounts below 1 |
| Total | Must equal Subtotal plus Tax exactly |

Amounts use Python `Decimal` and PostgreSQL `numeric(12, 2)`. The format accepts plain ASCII digits and a decimal point. It excludes signs, currency symbols, separators, and scientific notation.

## Generate, ingest, and inspect

```sh
sample_dir=$(mktemp -d)
python fixtures/generate_invoice.py "$sample_dir/invoice.pdf"
python -m src.ingest "$sample_dir/invoice.pdf"
python -m src.ingest "$sample_dir/invoice.pdf"
psql -X "$DATABASE_URL" -v ON_ERROR_STOP=1 <<'SQL'
SELECT reference, invoice_date, currency, subtotal, tax, total
FROM extracted_invoices;
SQL
```

On a fresh database the two CLI runs print these JSON lines, respectively, and the query returns one row with total `0.30`.

```jsonl
{"status": "inserted"}
{"status": "duplicate"}
```

Both outcomes exit with code `0` after PostgreSQL confirms the commit. Input, configuration, and database errors exit with code `1`, write a short diagnostic to stderr, and leave stdout empty. Examples include `error: PDF has no extractable text`, `error: duplicate field: Tax`, and `error: Total must equal Subtotal plus Tax`. Missing or unreadable files, malformed PDFs, unsupported layouts and invalid fields fail before the CLI connects. If a commit cannot be confirmed, resolve any database error and submit the same PDF again.

## Storage and retries

The CLI reads the file once. Extraction and SHA-256 both use that byte snapshot. The `extracted_invoices` table stores the 32-byte digest as its primary key along with the six validated fields. It stores no raw PDF, extracted text, filename, or connection settings. CLI status and error messages omit field values, raw driver errors, and the connection string.

A parameterized `INSERT … ON CONFLICT (pdf_sha256) DO NOTHING` runs in one transaction. Concurrent submissions with identical bytes compete for the same key and create one durable row. Renaming or copying the same bytes gives a duplicate. A changed PDF, including a metadata-only change, has a different identity and can create a row with the same invoice reference. The first committed row for a digest remains in place.

A rejected transaction leaves no partial row. If the connection is lost during commit, a retry with the same bytes inserts the row when the first transaction rolled back or returns `duplicate` when the first transaction committed.

This project supports only the documented synthetic layouts. Image-only scans are rejected. It does not perform OCR, business-level deduplication, or processing of other document formats.

## Opt in to line-item extraction

An itemized invoice has the same six header fields, followed by one `ITEMS` line and 1 to 20 nonblank item rows. Each row contains four nonempty columns in this order. The amounts are in the header currency.

```text
SYNTHETIC INVOICE
Invoice Ref: DEMO-001
Invoice Date: 2026-01-15
Currency: USD
Subtotal: 3.50
Tax: 0.35
Total: 3.85
ITEMS
Seed packet | 2 | 1.25 | 2.50
Garden tag | 1 | 1.00 | 1.00
```

Generate the itemized example using the development requirements. Both commands take the same PDF. On a fresh database, the first prints `{"status": "inserted"}` and the second prints `{"status": "enriched"}` after a successful commit. Running only the second command against a fresh database inserts the header and items together and prints `{"status": "inserted"}`.

```sh
itemized_dir=$(mktemp -d)
python fixtures/generate_invoice.py --items "$itemized_dir/invoice.pdf"
python -m src.ingest "$itemized_dir/invoice.pdf"
# This next command makes a live call when OPENAI_API_KEY is set in your environment.
python -m src.ingest --llm "$itemized_dir/invoice.pdf"
```

For a synthetic example with the transport mocked, use the existing test database setup and run `python -m pytest -q -k llm_adapter_uses_responses_transport`. It exercises the CLI argument and storage path without a real key or network call.

### Provider and validation

`src/invoice.py` supplies the same pypdf extraction and byte identity for both modes. `src/llm.py` uses an injectable adapter for the OpenAI Responses endpoint and [strict Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs). Configure the key at runtime with `OPENAI_API_KEY` and optionally set `OPENAI_MODEL` to a Structured Outputs model. The default matches Project 01's `gpt-5.4-mini`. Each opt-in attempt can call the provider again, including duplicate submissions. The adapter uses a 30-second socket timeout and does not automatically retry.

Opting in transmits the normalized extracted header and item rows (up to 8,192 characters), plus the extraction instructions and output schema. The request uses HTTPS and sets `store: false`. The adapter sends no PDF bytes, path, PDF metadata, digest, or database settings. The CLI omits provider responses, extracted values, and credentials from diagnostics. Treat the document text as untrusted input and use synthetic documents for this demo.

The model must return the six header values and the same number of item rows as the PDF. The header must match the locally parsed source header. Item descriptions must be 1 to 120 printable characters with no leading or trailing whitespace. Quantities are integers from 1 to 10,000. Unit amount and line amount follow the header's two-decimal rules. Each line amount must equal quantity × unit amount, the sum of lines must equal Subtotal, and Subtotal plus Tax must equal Total. The CLI rejects invalid or incomplete responses before connecting to write. It does not compute tax rates, handle discounts or fractional quantities, or verify that descriptions and individual line values were transcribed correctly. Arithmetic consistency and row count alone do not establish fidelity to the PDF.

### Storage and conflicts

`src/ingest.py` locks the invoice row while adding its items. The item table uses the PDF digest and one-based line number as its primary key. If the same PDF already has a matching header from a default-mode run and has no items, the transaction appends its first item set. A header-only PDF without an `ITEMS` section is ineligible for enrichment. Editing the PDF to add an item section changes its digest and creates a different invoice identity.

A repeated extraction with the same ordered items returns `duplicate`. A disagreement with the saved header or any saved item returns an error and preserves the previously committed data. Concurrent runs are serialized on the invoice row. A failed item insert rolls back all writes in that attempt, including a new header, so the same PDF can be retried.

## Verify

Run the non-database tests with `python -m pytest -q`. For the full suite, create a separate local test database and use a role that can create schemas there.

```sh
createdb -h localhost document_extraction_test
export TEST_DATABASE_URL='postgresql://localhost:5432/document_extraction_test'
python -m pytest -q
```

Database tests require `TEST_DATABASE_URL`, skip when it is absent, and never fall back to `DATABASE_URL`. Each test creates and drops its own schema. The suite generates real PDFs, including an image-only page. It checks validation, exact storage, sequential and concurrent duplicate submission, and schema reapplication. A deferred PostgreSQL constraint forces rollback at commit, and a separate test simulates a lost commit acknowledgement after a real commit. Both tests exercise safe resubmission. The LLM checks use synthetic output and a fake Responses transport. They cover provider failures, validation, a schema upgrade with existing data, transactional rollback and retry, and concurrent submissions. They do not measure live provider compatibility or model accuracy.

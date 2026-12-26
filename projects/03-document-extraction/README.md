# Document Extraction & Idempotent Processing

Extract structured fields from synthetic documents, validate them, and store accepted records consistently across retries.

## Planned milestones

1. Start with text-based PDFs and extract text with pypdf.
2. Define a Pydantic schema for LLM-assisted extraction and validate required fields and amounts.
3. Store validated records in PostgreSQL and verify that repeated processing does not create duplicate records.
4. Use pytest to cover malformed documents, missing fields, inconsistent totals, and repeated input.

Use `src/` for the pipeline, `tests/` for validation and persistence tests, and `fixtures/` for synthetic documents.

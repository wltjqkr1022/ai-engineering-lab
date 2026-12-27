CREATE TABLE IF NOT EXISTS extracted_invoices (
    pdf_sha256 bytea PRIMARY KEY CHECK (octet_length(pdf_sha256) = 32),
    reference text NOT NULL CHECK (reference ~ '^[A-Z0-9][A-Z0-9-]{0,31}$'),
    invoice_date date NOT NULL,
    currency text NOT NULL CHECK (currency IN ('USD', 'EUR')),
    subtotal numeric(12, 2) NOT NULL CHECK (subtotal BETWEEN 0 AND 9999999999.99),
    tax numeric(12, 2) NOT NULL CHECK (tax BETWEEN 0 AND 9999999999.99),
    total numeric(12, 2) NOT NULL CHECK (total BETWEEN 0 AND 9999999999.99),
    CHECK (total = subtotal + tax)
);

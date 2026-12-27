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

CREATE TABLE IF NOT EXISTS extracted_invoice_items (
    pdf_sha256 bytea NOT NULL REFERENCES extracted_invoices (pdf_sha256),
    line_number smallint NOT NULL CHECK (line_number BETWEEN 1 AND 20),
    description text NOT NULL CHECK (char_length(description) BETWEEN 1 AND 120),
    quantity integer NOT NULL CHECK (quantity BETWEEN 1 AND 10000),
    unit_amount numeric(12, 2) NOT NULL CHECK (unit_amount BETWEEN 0 AND 9999999999.99),
    line_amount numeric(12, 2) NOT NULL CHECK (line_amount BETWEEN 0 AND 9999999999.99),
    PRIMARY KEY (pdf_sha256, line_number),
    CHECK (line_amount = quantity * unit_amount)
);

-- Datenmodell Rechnungs-Sortierer (SQLite)
-- Alle Stammdaten haben UUID, Zeitstempel und Herkunftsrechner,
-- damit sich Datenbanken mehrerer Rechner spaeter zusammenfuehren lassen.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

-- Dokumenttypen: frei definierbar (Rechnung, Vertrag, Mahnung, ...)
CREATE TABLE IF NOT EXISTS document_types (
    id               TEXT PRIMARY KEY,
    name             TEXT NOT NULL,
    name_template    TEXT NOT NULL DEFAULT '{Datum}_{Lieferant}',
    folder_template  TEXT NOT NULL DEFAULT '{Lieferant}',
    keywords         TEXT NOT NULL DEFAULT '',      -- kommagetrennt: Rechnung, Invoice
    active           INTEGER NOT NULL DEFAULT 1,
    updated_at       TEXT NOT NULL,
    origin_machine   TEXT NOT NULL
);

-- Felder pro Dokumenttyp: frei definierbar
CREATE TABLE IF NOT EXISTS field_definitions (
    id               TEXT PRIMARY KEY,
    document_type_id TEXT NOT NULL REFERENCES document_types(id),
    key              TEXT NOT NULL,                 -- Platzhalter, z.B. Rechnungsnummer
    label            TEXT NOT NULL,
    data_type        TEXT NOT NULL DEFAULT 'text',  -- text | date | daterange | amount | number
    required         INTEGER NOT NULL DEFAULT 0,
    sort_order       INTEGER NOT NULL DEFAULT 0,
    active           INTEGER NOT NULL DEFAULT 1,
    updated_at       TEXT NOT NULL,
    origin_machine   TEXT NOT NULL,
    UNIQUE (document_type_id, key)
);

CREATE TABLE IF NOT EXISTS suppliers (
    id               TEXT PRIMARY KEY,
    name             TEXT NOT NULL,
    folder_name      TEXT,                          -- Ordnername in der Ablage
    ocr_language     TEXT,                          -- gelernt, z.B. 'eng'
    active           INTEGER NOT NULL DEFAULT 1,
    updated_at       TEXT NOT NULL,
    origin_machine   TEXT NOT NULL
);

-- Schreibvarianten und Erkennungsmerkmale (IBAN, USt-ID, Briefkopf-Stichwort)
CREATE TABLE IF NOT EXISTS supplier_identifiers (
    id               TEXT PRIMARY KEY,
    supplier_id      TEXT NOT NULL REFERENCES suppliers(id),
    kind             TEXT NOT NULL,                 -- alias | iban | vat_id | keyword
    value            TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    origin_machine   TEXT NOT NULL,
    UNIQUE (supplier_id, kind, value)
);

-- Gelernte Regeln: pro Lieferant (oder global) und Feld
CREATE TABLE IF NOT EXISTS field_rules (
    id               TEXT PRIMARY KEY,
    supplier_id      TEXT REFERENCES suppliers(id), -- NULL = global
    document_type_id TEXT REFERENCES document_types(id),
    field_key        TEXT NOT NULL,
    rule_type        TEXT NOT NULL,                 -- keyword | regex | position
    params           TEXT NOT NULL,                 -- JSON
    hits             INTEGER NOT NULL DEFAULT 0,
    misses           INTEGER NOT NULL DEFAULT 0,
    active           INTEGER NOT NULL DEFAULT 1,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    origin_machine   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS source_files (
    id               TEXT PRIMARY KEY,
    original_name    TEXT NOT NULL,
    sha256           TEXT NOT NULL,
    page_count       INTEGER NOT NULL,
    archived_path    TEXT,
    imported_at      TEXT NOT NULL,
    origin_machine   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_source_sha ON source_files(sha256);

-- Ein Dokument = Seitenbereich einer Quelldatei
CREATE TABLE IF NOT EXISTS documents (
    id               TEXT PRIMARY KEY,
    source_file_id   TEXT NOT NULL REFERENCES source_files(id),
    page_from        INTEGER NOT NULL,              -- 1-basiert
    page_to          INTEGER NOT NULL,
    document_type_id TEXT REFERENCES document_types(id),
    supplier_id      TEXT REFERENCES suppliers(id),
    status           TEXT NOT NULL DEFAULT 'proposed', -- proposed | confirmed | stored | rejected
    target_path      TEXT,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    origin_machine   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS document_values (
    id               TEXT PRIMARY KEY,
    document_id      TEXT NOT NULL REFERENCES documents(id),
    field_key        TEXT NOT NULL,
    detected_value   TEXT,
    confirmed_value  TEXT,
    source           TEXT,                          -- rule | llm | manual
    confidence       REAL,
    UNIQUE (document_id, field_key)
);

-- Rohmaterial zum Lernen: Vorschlag vs. deine Korrektur
CREATE TABLE IF NOT EXISTS corrections (
    id               TEXT PRIMARY KEY,
    document_id      TEXT REFERENCES documents(id),
    field_key        TEXT NOT NULL,
    proposed_value   TEXT,
    corrected_value  TEXT,
    context          TEXT,                          -- JSON: Position, Stichwort, Textumfeld
    created_at       TEXT NOT NULL,
    origin_machine   TEXT NOT NULL
);

-- Volltextsuche ueber den erkannten Text
CREATE VIRTUAL TABLE IF NOT EXISTS document_fts USING fts5(
    document_id UNINDEXED,
    text
);

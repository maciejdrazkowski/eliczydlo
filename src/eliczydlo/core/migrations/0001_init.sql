-- Migracja 0001: fundament — rejestr migracji (prowadzony przez db.py)
-- i dziennik zdarzeń (append-only, audytowy —).
--
-- schema_migrations jest tworzona ręcznie przez runner przed pierwszym
-- zastosowaniem migracji; ta migracja tworzy tylko dziennik_zdarzen.

CREATE TABLE IF NOT EXISTS dziennik_zdarzen (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    operacja TEXT NOT NULL,
    encja TEXT NOT NULL,
    dane_przed TEXT,
    dane_po TEXT
);

CREATE INDEX IF NOT EXISTS idx_dziennik_zdarzen_encja
    ON dziennik_zdarzen (encja);

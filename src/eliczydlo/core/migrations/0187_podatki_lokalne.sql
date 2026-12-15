-- Migracja 0187: decyzje i deklaracje podatków lokalnych JDG (podatek od nieruchomości,
-- podatek od środków transportowych) z ich ratami.
-- Program nie liczy stawek i nie sprawdza górnych granic: kwoty i terminy rat wpisuje człowiek
-- z decyzji gminy albo deklaracji. Każda rata to termin przesuwany na dzień roboczy (art. 12 OP)
-- i koszt. Jedna decyzja na rok i podatek: korekta zastępuje wiersze, dawny stan zostaje
-- w dzienniku zdarzeń (`podatek_lokalny.zapisz_decyzje`, dane_przed).

BEGIN;

CREATE TABLE IF NOT EXISTS podatek_lokalny_decyzja (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rok INTEGER NOT NULL CHECK (rok BETWEEN 2000 AND 2100),
    podatek TEXT NOT NULL CHECK (podatek IN ('nieruchomosci', 'srodki_transportowe')),
    dokument TEXT NOT NULL CHECK (dokument IN ('decyzja', 'deklaracja')),
    wpisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (rok, podatek)
);

CREATE TABLE IF NOT EXISTS podatek_lokalny_rata (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    decyzja_id INTEGER NOT NULL REFERENCES podatek_lokalny_decyzja (id),
    termin TEXT NOT NULL CHECK (termin GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    kwota_grosze INTEGER NOT NULL CHECK (kwota_grosze > 0),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (decyzja_id, termin)
);

CREATE INDEX IF NOT EXISTS idx_podatek_lokalny_rata_decyzja
    ON podatek_lokalny_rata (decyzja_id);

-- Znacznik podmiotu na każdym wierszu (migracja 0016): wyzwalacz wpisuje go sam.
CREATE TRIGGER IF NOT EXISTS trg_podatek_lokalny_decyzja_entity_id
AFTER INSERT ON podatek_lokalny_decyzja
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE podatek_lokalny_decyzja
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER IF NOT EXISTS trg_podatek_lokalny_rata_entity_id
AFTER INSERT ON podatek_lokalny_rata
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE podatek_lokalny_rata
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

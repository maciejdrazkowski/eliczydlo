-- Migracja 0160: wniosek pracownika o PIT-11 (art. 39 ust. 2 ustawy o PIT).
--
-- Gdy obowiązek poboru zaliczek ustał w ciągu roku, płatnik na pisemny wniosek
-- podatnika w ciągu 14 dni od jego złożenia wystawia i przekazuje informację.
-- Termin liczy się od daty wniosku, więc wniosek jest zapisywany z tą datą
-- (ISO RRRR-MM-DD). Jeden wniosek na osobę i rok: drugi wniosek to decyzja
-- człowieka, a nie automat, więc program go odmawia.

BEGIN;

CREATE TABLE IF NOT EXISTS wniosek_pit11 (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    rok INTEGER NOT NULL CHECK (rok BETWEEN 2024 AND 2050),
    ubezpieczony_id INTEGER NOT NULL REFERENCES ubezpieczony (id),

    data_wniosku TEXT NOT NULL
        CHECK (data_wniosku GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    UNIQUE (rok, ubezpieczony_id)
);

CREATE TRIGGER IF NOT EXISTS trg_wniosek_pit11_entity_id
AFTER INSERT ON wniosek_pit11
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE wniosek_pit11
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

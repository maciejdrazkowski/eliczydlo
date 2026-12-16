-- Odsetki od pożyczki udzielonej spółce przez wspólnika (PIT art. 30a ust. 1 pkt 1,
-- pobór 19 % przy wypłacie, art. 41 ust. 4). Kwoty w groszach, daty ISO RRRR-MM-DD.
-- Podatek zapisany przy wpisie, jak przy dywidendzie (migracja 0176).

BEGIN;

CREATE TABLE IF NOT EXISTS odsetki_wspolnika (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    wspolnik TEXT NOT NULL CHECK (length(trim(wspolnik)) > 0),
    kwota_grosze INTEGER NOT NULL CHECK (kwota_grosze > 0),
    data_wyplaty TEXT NOT NULL
        CHECK (data_wyplaty GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    pit_grosze INTEGER NOT NULL CHECK (pit_grosze >= 0),
    termin_wplaty TEXT NOT NULL
        CHECK (termin_wplaty GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_odsetki_wspolnika_entity_id
AFTER INSERT ON odsetki_wspolnika
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE odsetki_wspolnika
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

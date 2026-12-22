-- Migracja 0296: korekta informacji PIT-11 wystawionej przez płatnika.
--
-- Wystawiona informacja zostaje bez zmian w `informacja_pit11_wydana`. Gdy po niej zmienią się
-- wypłaty albo dane osoby, płatnik składa korektę (cel złożenia 2), a każda korekta ma tu własny
-- wiersz z kolejnym numerem i SHA-256 pliku. Adres pliku wynika z numeru, więc korekta nie
-- nadpisuje ani pierwszej informacji, ani poprzedniej korekty.

BEGIN;

CREATE TABLE IF NOT EXISTS korekta_pit11_wydana (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    rok INTEGER NOT NULL,
    ubezpieczony_id INTEGER NOT NULL,
    numer INTEGER NOT NULL CHECK (numer >= 1),

    sha256 TEXT NOT NULL CHECK (length(sha256) = 64 AND sha256 NOT GLOB '*[^0-9a-f]*'),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    UNIQUE (rok, ubezpieczony_id, numer),
    FOREIGN KEY (rok, ubezpieczony_id) REFERENCES informacja_pit11_wydana (rok, ubezpieczony_id)
);

CREATE TRIGGER IF NOT EXISTS trg_korekta_pit11_wydana_entity_id
AFTER INSERT ON korekta_pit11_wydana
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE korekta_pit11_wydana
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

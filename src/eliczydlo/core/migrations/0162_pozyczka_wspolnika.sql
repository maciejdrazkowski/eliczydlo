-- Migracja 0162: pożyczka między spółką a wspólnikiem, wpisywana przez człowieka.
-- Kierunek mówi, kto pożycza: wspólnik spółce (zwolnienie z PCC, art. 9 pkt 10 lit. i)
-- albo spółka wspólnikowi (0,5 % płaci wspólnik, art. 4 pkt 7). Spółka nie ma pozycji PCC
-- w żadnym kierunku, więc wiersz nie tworzy terminu. Kwota w groszach, data ISO RRRR-MM-DD.

BEGIN;

CREATE TABLE IF NOT EXISTS pozyczka_wspolnika (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kierunek TEXT NOT NULL CHECK (kierunek IN ('od_wspolnika', 'dla_wspolnika')),
    wspolnik TEXT NOT NULL CHECK (length(trim(wspolnik)) > 0),
    data TEXT NOT NULL CHECK (data GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    kwota_grosze INTEGER NOT NULL CHECK (kwota_grosze > 0),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_pozyczka_wspolnika_entity_id
AFTER INSERT ON pozyczka_wspolnika
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE pozyczka_wspolnika
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

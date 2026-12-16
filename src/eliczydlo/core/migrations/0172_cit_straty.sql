-- Migracja 0172: straty CIT z lat ubiegłych (art. 7 ust. 5 ustawy o CIT).
-- `cit_strata` to strata roku, z którego człowiek wpisuje lata sprzed programu, a program
-- zapisuje sam po zamknięciu roku (zrodlo = 'zamkniety_rok'). `cit_odliczenie_straty` to
-- kwota obniżenia dochodu w kolejnym roku, najwyżej 50 % straty i w ciągu 5 lat.
-- Jedna strata na rok powstania: korekta zastępuje wiersz, dawny stan zostaje w dzienniku zdarzeń.

BEGIN;

CREATE TABLE IF NOT EXISTS cit_strata (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rok_powstania INTEGER NOT NULL CHECK (rok_powstania BETWEEN 2000 AND 2100),
    kwota_grosze INTEGER NOT NULL CHECK (kwota_grosze > 0),
    zrodlo TEXT NOT NULL CHECK (zrodlo IN ('wpis_czlowieka', 'zamkniety_rok')),
    wpisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (rok_powstania)
);

CREATE TABLE IF NOT EXISTS cit_odliczenie_straty (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    strata_id INTEGER NOT NULL REFERENCES cit_strata (id),
    rok INTEGER NOT NULL CHECK (rok BETWEEN 2000 AND 2100),
    kwota_grosze INTEGER NOT NULL CHECK (kwota_grosze > 0),
    -- 1: odliczenie jednorazowe (art. 7 ust. 5 pkt 2), 0: do 50% straty w roku (pkt 1).
    jednorazowe INTEGER NOT NULL DEFAULT 0 CHECK (jednorazowe IN (0, 1)),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (strata_id, rok)
);

CREATE INDEX IF NOT EXISTS idx_cit_odliczenie_straty_strata
    ON cit_odliczenie_straty (strata_id);

-- Znacznik podmiotu na każdym wierszu (migracja 0016): wyzwalacz wpisuje go sam.
CREATE TRIGGER IF NOT EXISTS trg_cit_strata_entity_id
AFTER INSERT ON cit_strata
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE cit_strata
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER IF NOT EXISTS trg_cit_odliczenie_straty_entity_id
AFTER INSERT ON cit_odliczenie_straty
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE cit_odliczenie_straty
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

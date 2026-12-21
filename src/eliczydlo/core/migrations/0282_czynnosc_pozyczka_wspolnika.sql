-- Migracja 0282: pożyczka zaciągnięta od wspólnika spółki cywilnej (art. 1 ust. 3 pkt 1 ustawy
-- o PCC) to zmiana umowy spółki: 0,5 % od całej kwoty (art. 6 ust. 1 pkt 8 lit. d i art. 7 ust. 1
-- pkt 9), bez progu 1000 zł i bez zwolnienia z I grupy. Kolumna `pozyczkodawca` musi przyjąć
-- `wspolnik`, bo inaczej taka czynność nie da się wpisać ani policzyć.
--
-- POWÓD przebudowy: SQLite nie zmienia CHECK w istniejącej tabeli. Tabela idzie przez przebudowę
-- jak w 0203 i 0214: nowa tabela z tymi samymi kolumnami, wartościami `id` i danymi, licznik
-- AUTOINCREMENT przeniesiony (numer usuniętego wpisu nie wraca do innej czynności), wyzwalacz
-- `entity_id` odtworzony. Żadna tabela nie ma klucza obcego do `czynnosc_cywilnoprawna`.

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE czynnosc_cywilnoprawna_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('zakup_od_osoby_prywatnej', 'pozyczka_zaciagnieta', 'pozyczka_udzielona')),
    data TEXT NOT NULL CHECK (data GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    wartosc_grosze INTEGER NOT NULL CHECK (wartosc_grosze > 0),
    -- Kto pożycza: tylko przy pożyczce zaciągniętej. `inny` (art. 9 pkt 10 lit. d) albo `wspolnik`
    -- (spółka cywilna, art. 1 ust. 3 pkt 1). Pożyczka od osoby z I grupy nie trafia tutaj.
    pozyczkodawca TEXT CHECK (pozyczkodawca IS NULL OR pozyczkodawca IN ('inny', 'wspolnik')),
    wpisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK ((rodzaj = 'pozyczka_zaciagnieta') = (pozyczkodawca IS NOT NULL))
);

-- Licznik idzie przed danymi: wiersze z jawnym `id` podnoszą go tylko do największego numeru,
-- a numery usuniętych ostatnich wierszy mają zostać zajęte.
INSERT INTO sqlite_sequence (name, seq)
SELECT 'czynnosc_cywilnoprawna_nowa', seq FROM sqlite_sequence WHERE name = 'czynnosc_cywilnoprawna';

INSERT INTO czynnosc_cywilnoprawna_nowa (id, rodzaj, data, wartosc_grosze, pozyczkodawca, wpisano_ts, entity_id)
SELECT id, rodzaj, data, wartosc_grosze, pozyczkodawca, wpisano_ts, entity_id FROM czynnosc_cywilnoprawna;

DROP TABLE czynnosc_cywilnoprawna;
ALTER TABLE czynnosc_cywilnoprawna_nowa RENAME TO czynnosc_cywilnoprawna;

-- Znacznik podmiotu na każdym wierszu (migracja 0016): wyzwalacz wpisuje go sam.
CREATE TRIGGER IF NOT EXISTS trg_czynnosc_cywilnoprawna_entity_id
AFTER INSERT ON czynnosc_cywilnoprawna
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE czynnosc_cywilnoprawna
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

PRAGMA foreign_keys = ON;

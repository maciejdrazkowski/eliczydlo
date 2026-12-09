-- Migracja 0076: informacja PIT-11 wystawiana przez płatnika (listy płac).
--
-- PIT-11 idzie do podatnika i do urzędu według miejsca zamieszkania podatnika
-- (art. 39 ust. 1 i art. 42g ust. 1 ustawy o PIT), więc osoba zgłaszana przez
-- płatnika dostaje adres zamieszkania i kod urzędu skarbowego. Program nie
-- zgaduje kodu urzędu z adresu: pole wpisuje właściciel, a wykaz urzędów
-- sprawdza jego poprawność przy zapisie.
--
-- Adres dotyczy tylko podatnika rezydenta w Polsce (kraj jest stały w wzorze
-- PIT-11 dla programu); nierezydent nie ma tu adresu i nie dostaje informacji.
--
-- `informacja_pit11_wydana` to dowód wystawienia: jeden wiersz na osobę i rok,
-- z SHA-256 zapisanego pliku. Identyfikatorem jest numer osoby w kartotece,
-- nie PESEL, więc rejestr złożeń ani dziennik nie dostają numeru z pliku.
--
-- Uwaga składni: ograniczenia tabelowe stoją po definicjach kolumn, bo SQLite
-- nie przyjmuje kolumny po ograniczeniu tabelowym.

BEGIN;

ALTER TABLE ubezpieczony ADD COLUMN adres_wojewodztwo TEXT
    CHECK (adres_wojewodztwo IS NULL OR trim(adres_wojewodztwo) <> '');
ALTER TABLE ubezpieczony ADD COLUMN adres_powiat TEXT
    CHECK (adres_powiat IS NULL OR trim(adres_powiat) <> '');
ALTER TABLE ubezpieczony ADD COLUMN adres_gmina TEXT
    CHECK (adres_gmina IS NULL OR trim(adres_gmina) <> '');
ALTER TABLE ubezpieczony ADD COLUMN adres_miejscowosc TEXT
    CHECK (adres_miejscowosc IS NULL OR trim(adres_miejscowosc) <> '');
ALTER TABLE ubezpieczony ADD COLUMN adres_ulica TEXT
    CHECK (adres_ulica IS NULL OR trim(adres_ulica) <> '');
ALTER TABLE ubezpieczony ADD COLUMN adres_nr_domu TEXT
    CHECK (adres_nr_domu IS NULL OR trim(adres_nr_domu) <> '');
ALTER TABLE ubezpieczony ADD COLUMN adres_nr_lokalu TEXT
    CHECK (adres_nr_lokalu IS NULL OR trim(adres_nr_lokalu) <> '');
ALTER TABLE ubezpieczony ADD COLUMN adres_kod_pocztowy TEXT
    CHECK (adres_kod_pocztowy IS NULL OR adres_kod_pocztowy GLOB '[0-9][0-9]-[0-9][0-9][0-9]');
ALTER TABLE ubezpieczony ADD COLUMN kod_urzedu_skarbowego TEXT
    CHECK (kod_urzedu_skarbowego IS NULL OR kod_urzedu_skarbowego GLOB '[0-9][0-9][0-9][0-9]');

CREATE TABLE IF NOT EXISTS informacja_pit11_wydana (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    rok INTEGER NOT NULL CHECK (rok BETWEEN 2024 AND 2050),
    ubezpieczony_id INTEGER NOT NULL REFERENCES ubezpieczony (id),

    -- SHA-256 zapisanego pliku XML (małe litery hex), dowód co wyszło z programu.
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64 AND sha256 NOT GLOB '*[^0-9a-f]*'),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    -- Druga informacja za ten sam rok i osobę to decyzja, nie automat: program
    -- odmawia, zamiast zgadywać numer korekty.
    UNIQUE (rok, ubezpieczony_id)
);

CREATE TRIGGER IF NOT EXISTS trg_informacja_pit11_wydana_entity_id
AFTER INSERT ON informacja_pit11_wydana
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE informacja_pit11_wydana
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

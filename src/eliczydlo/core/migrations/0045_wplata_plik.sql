-- Migracja 0045: plik potwierdzenia przelewu przy wpłacie.
--
-- `podatki wplata dodaj --plik POTWIERDZENIE.pdf` kopiuje plik do
-- `dane/zalaczniki/` przez rejestr dokumentów (`uslugi.dokumenty
-- .zarejestruj_kopie`) i zapisuje tu wskazanie na wiersz `dokument`.
-- Kolumna jest opcjonalna: wpłata wpisana bez potwierdzenia (stare
-- wiersze, wpis z pamięci) zostaje wpłatą, a brak pliku widać jako NULL
-- — program nie udaje, że potwierdzenie istnieje.
--
-- Wskazanie, nie kopia ścieżki: ta sama ścieżka żyje w `dokument.sciezka`
-- i `serwis przepisz-sciezki` przepisuje ją w jednym miejscu.

BEGIN;

ALTER TABLE wplata ADD COLUMN dokument_id INTEGER REFERENCES dokument (id);

CREATE INDEX IF NOT EXISTS idx_wplata_dokument
    ON wplata (dokument_id) WHERE dokument_id IS NOT NULL;

COMMIT;

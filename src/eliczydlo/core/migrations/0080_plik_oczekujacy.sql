-- Migracja 0080: pliki czekające na zapis po zatwierdzeniu wpisu dziennika.
--
-- Plik wynikowy (XML dla urzędu, UPO, PDF, eksport) zapisuje się dopiero
-- PO commicie wpisu w `dziennik_zdarzen`. Gdy zapis na dysk się nie uda
-- (plik otwarty w innym programie, brak miejsca), wpis zostaje, więc ten
-- wiersz trzyma bajty pliku do ponowienia (`eliczydlo plik ponow`).
--
-- Bajty trafiają do bazy w TEJ SAMEJ transakcji co wpis. Inaczej wpis
-- mógłby istnieć bez niczego, co pozwala go dokończyć. Wiersz znika po
-- udanym zapisie pliku. To nie jest zapis domenowy, więc bez `entity_id`.

BEGIN;

CREATE TABLE IF NOT EXISTS plik_oczekujacy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    wpis_id INTEGER NOT NULL REFERENCES dziennik_zdarzen (id),
    sciezka TEXT NOT NULL,
    bajty BLOB NOT NULL,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_plik_oczekujacy_wpis
    ON plik_oczekujacy (wpis_id);

COMMIT;

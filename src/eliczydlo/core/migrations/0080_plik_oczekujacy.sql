-- Migracja 0080: pliki czekające na zapis po zatwierdzeniu wpisu dziennika.
--
-- Plik wynikowy (XML dla urzędu, UPO, PDF, eksport) zapisuje się dopiero
-- PO commicie wpisu w `dziennik_zdarzen`. Gdy zapis na dysk się nie uda
-- (plik otwarty w innym programie, brak miejsca), wpis zostaje, więc ten
-- wiersz trzyma bajty pliku do ponowienia (`eliczydlo plik ponow`).
--
-- Bajty trafiają do bazy w TEJ SAMEJ transakcji co wpis. Inaczej wpis
-- mógłby istnieć bez niczego, co pozwala go dokończyć. Wiersz znika po
-- udanym zapisie pliku.
--
-- Wiersz niesie bajty konkretnego podmiotu (XML, UPO), więc ma `entity_id`
-- i wyzwalacz jak każda tabela biznesowa. Bez tego przy scaleniu baz
-- oczekujący plik jednego podmiotu trafiłby pod NIP drugiego.

BEGIN;

CREATE TABLE plik_oczekujacy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    wpis_id INTEGER NOT NULL REFERENCES dziennik_zdarzen (id),
    sciezka TEXT NOT NULL,
    bajty BLOB NOT NULL,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX idx_plik_oczekujacy_wpis
    ON plik_oczekujacy (wpis_id);

CREATE TRIGGER trg_plik_oczekujacy_entity_id
AFTER INSERT ON plik_oczekujacy
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE plik_oczekujacy
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

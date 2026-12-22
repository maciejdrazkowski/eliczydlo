-- Migracja 0427: trwałe potwierdzenie zerowej sprzedaży VAT za rok (limit małego podatnika).
--
-- Podatnik, który w roku `rok` nie miał żadnej sprzedaży, nie ma rejestru sprzedaży ani raportu kasy, więc
-- program nie odróżnia zera od braku danych i odmawia rozliczenia kwartalnego (JPK_V7K) i metody kasowej.
-- Ten wiersz to świadome potwierdzenie człowieka. Program przyjmuje zero za pewne tylko przy tym wierszu
-- i tylko wtedy, gdy za ten rok nie ma żadnego wpisu sprzedaży. Gdy sprzedaż się pojawi, wiersz przestaje
-- działać, bo wtedy liczy się ewidencja.

CREATE TABLE IF NOT EXISTS zerowa_sprzedaz_vat (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    -- Rok, za który sprzedaż była zerowa. Jedno potwierdzenie na rok.
    rok INTEGER NOT NULL UNIQUE CHECK (rok BETWEEN 2000 AND 2999),
    potwierdzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_zerowa_sprzedaz_vat_entity_id
AFTER INSERT ON zerowa_sprzedaz_vat
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zerowa_sprzedaz_vat
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

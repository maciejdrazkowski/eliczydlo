-- Przychód roku potwierdzony kwotą przez człowieka dla limitu małego podatnika (art. 5a pkt 20 ustawy o PIT).
-- Gdy baza nie ma KPiR, zamknięcia roku ani rejestru VAT za rok, program nie zna przychodu i bez tej kwoty nie
-- wie, czy zaliczki kwartalne przysługują. Kwota to wartość sprzedaży wraz z należnym VAT (przy zwolnieniu z VAT
-- przychód bez VAT). Jeden wiersz na rok: ponowne potwierdzenie zastępuje wiersz, a dawna kwota zostaje w dzienniku.
-- `rok` to rok przychodu, czyli rok poprzedni względem roku zaliczek.

BEGIN;

CREATE TABLE IF NOT EXISTS maly_podatnik_przychod (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rok INTEGER NOT NULL CHECK (rok BETWEEN 2000 AND 2100),
    kwota TEXT NOT NULL CHECK (kwota GLOB '[0-9]*'),
    wpisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (rok)
);

-- Znacznik podmiotu na każdym wierszu (migracja 0016): wyzwalacz wpisuje go sam.
CREATE TRIGGER IF NOT EXISTS trg_maly_podatnik_przychod_entity_id
AFTER INSERT ON maly_podatnik_przychod
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE maly_podatnik_przychod
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

-- Kurs euro potwierdzony przez człowieka dla statusu małego podatnika w danym roku podatkowym.
-- Limit z przepisów (art. 5a pkt 20 ustawy o PIT, art. 2 pkt 25 ustawy o VAT) przelicza się kursem NBP
-- z pierwszego dnia roboczego października roku poprzedzającego rok podatkowy. Jeden wiersz na rok:
-- ponowne potwierdzenie zastępuje wiersz, a dawny kurs zostaje w dzienniku zdarzeń.

BEGIN;

CREATE TABLE IF NOT EXISTS maly_podatnik_kurs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rok INTEGER NOT NULL CHECK (rok BETWEEN 2000 AND 2100),
    dzien_kursu TEXT NOT NULL CHECK (dzien_kursu GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    kurs TEXT NOT NULL,
    tabela TEXT NOT NULL,
    data_publikacji TEXT NOT NULL CHECK (data_publikacji GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    wpisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (rok)
);

-- Znacznik podmiotu na każdym wierszu (migracja 0016): wyzwalacz wpisuje go sam.
CREATE TRIGGER IF NOT EXISTS trg_maly_podatnik_kurs_entity_id
AFTER INSERT ON maly_podatnik_kurs
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE maly_podatnik_kurs
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

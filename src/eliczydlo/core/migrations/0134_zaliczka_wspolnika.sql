-- Zaliczka PIT wspólnika spółki cywilnej za miesiąc (art. 44 ust. 3f ustawy o PIT, liczona
-- narastająco i pomniejszana o zaliczki już zapłacone w roku). Zapisana zaliczka jest dowodem:
-- następny miesiąc odejmuje ją, a nie liczy od nowa. Kwoty w groszach jak w reszcie bazy.

BEGIN;

CREATE TABLE IF NOT EXISTS zaliczka_wspolnika (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    wspolnik_id INTEGER NOT NULL REFERENCES wspolnik_spolki (id),
    miesiac TEXT NOT NULL CHECK (miesiac GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    dochod_udzialu_grosze INTEGER NOT NULL,
    podstawa_narastajaco_zl INTEGER NOT NULL CHECK (podstawa_narastajaco_zl >= 0),
    zaliczka_narastajaco_grosze INTEGER NOT NULL CHECK (zaliczka_narastajaco_grosze >= 0),
    zaliczka_grosze INTEGER NOT NULL CHECK (zaliczka_grosze >= 0),
    stawka TEXT NOT NULL,
    wpisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (wspolnik_id, miesiac)
);

-- Znacznik podmiotu na każdym wierszu (migracja 0016): wyzwalacz wpisuje go sam.
CREATE TRIGGER IF NOT EXISTS trg_zaliczka_wspolnika_entity_id
AFTER INSERT ON zaliczka_wspolnika
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zaliczka_wspolnika
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

-- Historia zwolnienia SME (art. 113b ustawy o VAT): wiele numerów EX i wiele okresów na państwo.
--
-- Dotąd `zwolnienie_sme` miało jeden wiersz (id = 1), a `zwolnienie_sme_panstwo` jeden wiersz na państwo
-- (klucz `panstwo`). Ponowny zapis państwa po rezygnacji nadpisywał jego okres, a nowy numer EX kasował wszystkie
-- okresy. Teraz:
-- - `zwolnienie_sme`: każdy numer EX z początkiem (`numer_od`) i końcem (`numer_do`, dezaktywacja z art. 113b
--   ust. 11-12), a także datą uprzedniego powiadomienia (`uprzednie_powiadomienie`, art. 113b ust. 16). Brak daty
--   to stary profil: program jej nie zgaduje. Numer EX jest unikalny, bo dezaktywowanego nie wpisuje się ponownie.
-- - `zwolnienie_sme_panstwo`: okresy państw należące do numeru (`numer_id`). Jedno państwo może mieć kilka okresów
--   (rezygnacja, potem ponowne zgłoszenie), które nie mogą się nakładać. Nakładania pilnuje `uslugi.sme`; baza
--   odrzuca tylko drugi okres z tym samym numerem, państwem i dniem `od`.
--
-- Istniejące wiersze przechodzą bez zmiany znaczenia: jedyny numer dostaje id 1, a każdy okres państwa dostaje
-- ten numer. Przebudowa jak w 0367: nowa tabela, kopia, usunięcie starej, zmiana nazwy.

CREATE TABLE zwolnienie_sme_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    numer_ex TEXT NOT NULL UNIQUE CHECK (numer_ex GLOB 'PL[A-Z0-9]*EX' AND length(numer_ex) BETWEEN 4 AND 24),
    numer_od TEXT NOT NULL CHECK (date(numer_od) IS numer_od),
    numer_do TEXT CHECK (numer_do IS NULL OR (date(numer_do) IS numer_do AND numer_do >= numer_od)),
    uprzednie_powiadomienie TEXT CHECK (
        uprzednie_powiadomienie IS NULL
        OR (date(uprzednie_powiadomienie) IS uprzednie_powiadomienie AND uprzednie_powiadomienie <= numer_od)
    ),
    entity_id TEXT NOT NULL DEFAULT ''
);

INSERT INTO zwolnienie_sme_nowa (id, numer_ex, numer_od, numer_do, uprzednie_powiadomienie, entity_id)
SELECT id, numer_ex, numer_od, numer_do, NULL, entity_id FROM zwolnienie_sme;

CREATE TABLE zwolnienie_sme_panstwo_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    numer_id INTEGER NOT NULL,
    panstwo TEXT NOT NULL CHECK (length(panstwo) = 2 AND panstwo = upper(panstwo) AND panstwo <> 'PL'),
    od TEXT NOT NULL CHECK (date(od) IS od),
    do TEXT CHECK (do IS NULL OR (date(do) IS do AND do >= od)),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (numer_id, panstwo, od)
);

INSERT INTO zwolnienie_sme_panstwo_nowa (numer_id, panstwo, od, do, entity_id)
SELECT z.id, p.panstwo, p.od, p.do, p.entity_id
  FROM zwolnienie_sme_panstwo AS p
  JOIN zwolnienie_sme AS z ON z.id = 1;

DROP TABLE zwolnienie_sme_panstwo;
DROP TABLE zwolnienie_sme;
ALTER TABLE zwolnienie_sme_nowa RENAME TO zwolnienie_sme;
ALTER TABLE zwolnienie_sme_panstwo_nowa RENAME TO zwolnienie_sme_panstwo;

CREATE TRIGGER IF NOT EXISTS trg_zwolnienie_sme_entity_id
AFTER INSERT ON zwolnienie_sme
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zwolnienie_sme
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER IF NOT EXISTS trg_zwolnienie_sme_panstwo_entity_id
AFTER INSERT ON zwolnienie_sme_panstwo
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zwolnienie_sme_panstwo
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

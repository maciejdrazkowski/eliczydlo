-- Zwolnienie SME: daty osobno dla każdego państwa i koniec numeru EX (art. 113b ust. 7-12 ustawy o VAT).
--
-- Dotąd `zwolnienie_sme` miało jedną datę `od` dla wszystkich państw i listę państw w jednym tekście,
-- więc nowe państwo przesuwało start pozostałych, a rezygnacja nie miała gdzie się zapisać. Teraz:
-- - `zwolnienie_sme`: numer EX z początkiem (`numer_od`, niezmienny przy zmianie listy państw) i końcem
--   (`numer_do`, dezaktywacja z art. 113b ust. 11-12; `NULL`, gdy numer czynny),
-- - `zwolnienie_sme_panstwo`: jeden wiersz na państwo z dniem `od` i ostatnim dniem `do` (włącznie),
--   `do` jest `NULL`, gdy zwolnienie w tym państwie trwa bez końca.
-- Istniejące wiersze przechodzą bez zmiany znaczenia: `od` było początkiem numeru i dniem każdego państwa.
-- Przebudowa jak w 0041: nowa tabela, kopia, usunięcie starej, zmiana nazwy.

CREATE TABLE zwolnienie_sme_nowa (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    numer_ex TEXT NOT NULL CHECK (numer_ex GLOB 'PL[A-Z0-9]*EX' AND length(numer_ex) BETWEEN 4 AND 24),
    numer_od TEXT NOT NULL CHECK (date(numer_od) IS numer_od),
    numer_do TEXT CHECK (numer_do IS NULL OR (date(numer_do) IS numer_do AND numer_do >= numer_od)),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TABLE zwolnienie_sme_panstwo (
    panstwo TEXT PRIMARY KEY CHECK (length(panstwo) = 2 AND panstwo = upper(panstwo) AND panstwo <> 'PL'),
    od TEXT NOT NULL CHECK (date(od) IS od),
    do TEXT CHECK (do IS NULL OR (date(do) IS do AND do >= od)),
    entity_id TEXT NOT NULL DEFAULT ''
);

-- Państwa ze starej listy tekstowej: rozbicie po przecinkach, każde z dniem `od` numeru i bez końca.
WITH RECURSIVE kody(reszta, kod) AS (
    SELECT panstwa || ',', NULL FROM zwolnienie_sme
    UNION ALL
    SELECT substr(reszta, instr(reszta, ',') + 1), substr(reszta, 1, instr(reszta, ',') - 1)
      FROM kody
     WHERE reszta <> ''
)
INSERT INTO zwolnienie_sme_panstwo (panstwo, od, do, entity_id)
SELECT kody.kod, z.od, NULL, z.entity_id
  FROM kody, zwolnienie_sme AS z
 WHERE kody.kod IS NOT NULL;

INSERT INTO zwolnienie_sme_nowa (id, numer_ex, numer_od, numer_do, entity_id)
SELECT id, numer_ex, od, NULL, entity_id FROM zwolnienie_sme;

DROP TABLE zwolnienie_sme;
ALTER TABLE zwolnienie_sme_nowa RENAME TO zwolnienie_sme;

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

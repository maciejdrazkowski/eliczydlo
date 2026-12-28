-- Układ ratalny na zaliczkę CIT wpisuje się jak pozostałe zobowiązania organu. CHECK w `zobowiazanie`
-- nie da się zmienić bez nowej tabeli, więc `decyzja_organu` jest przebudowywana.
--
-- Kolejność jest celowa. `PRAGMA foreign_keys` musi być wyłączone PRZED `BEGIN`: PRAGMA w transakcji nic nie robi,
-- a DROP tabeli nadrzędnej przy włączonych kluczach obcych skasowałby raty i wpłaty przez ON DELETE CASCADE.

PRAGMA foreign_keys = OFF;
BEGIN;

CREATE TABLE decyzja_organu_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    -- Zobowiązanie, którego dotyczy dokument. Klucze zamknięte, bo lista zaległości
    -- dopasowuje po nich pozycje (`uslugi.zaleglosci`).
    zobowiazanie TEXT NOT NULL CHECK (zobowiazanie IN (
        'vat', 'zaliczka-pit', 'zaliczka-cit', 'skladka-zdrowotna', 'zus-dra', 'doplata-zeznania'
    )),
    -- Okres 'RRRR-MM' albo 'RRRR' (dopłata z zeznania rocznego).
    okres TEXT NOT NULL CHECK (length(okres) IN (4, 7)),
    -- Rodzaj ulgi wyznacza podstawę prawną: podatek i zaległość z art. 67a § 1 OP, składka z SUS.
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('podatek', 'zaleglosc', 'skladka')),
    podstawa TEXT NOT NULL CHECK (podstawa IN (
        'art. 67a § 1 pkt 1 OP', 'art. 67a § 1 pkt 2 OP', 'art. 29 ust. 1 SUS'
    )),
    data_decyzji TEXT NOT NULL CHECK (length(data_decyzji) = 10),
    -- Data doręczenia decyzji. Potrzebna tylko do terminu z art. 49 § 2 OP po niezapłaconej racie.
    doreczono TEXT CHECK (doreczono IS NULL OR length(doreczono) = 10),
    kwota TEXT NOT NULL CHECK (length(kwota) > 0),
    -- Opłata prolongacyjna wpisana z dokumentu, bez wyliczania przez program.
    oplata_prolongacyjna TEXT CHECK (oplata_prolongacyjna IS NULL OR length(oplata_prolongacyjna) > 0),
    uwagi TEXT,
    -- Znacznik podmiotu jak w migracji 0016: tabela biznesowa nosi `entity_id`.
    entity_id TEXT NOT NULL DEFAULT ''
);

INSERT INTO decyzja_organu_nowa (
    id, zobowiazanie, okres, rodzaj, podstawa, data_decyzji, doreczono, kwota,
    oplata_prolongacyjna, uwagi, entity_id
)
SELECT
    id, zobowiazanie, okres, rodzaj, podstawa, data_decyzji, doreczono, kwota,
    oplata_prolongacyjna, uwagi, entity_id
FROM decyzja_organu;

DROP TABLE decyzja_organu;

ALTER TABLE decyzja_organu_nowa RENAME TO decyzja_organu;

CREATE TRIGGER trg_decyzja_organu_entity_id
AFTER INSERT ON decyzja_organu
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE decyzja_organu
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
PRAGMA foreign_keys = ON;

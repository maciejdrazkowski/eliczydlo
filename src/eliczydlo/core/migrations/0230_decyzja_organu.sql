-- Decyzje organu o rozłożeniu na raty albo odroczeniu płatności (art. 67a § 1 pkt 1 i 2
-- Ordynacji podatkowej) oraz umowy o ratach ze składek (art. 29 ust. 1 i 1a ustawy o SUS).
--
-- Raty są zapisane wprost z dokumentu: każda ma numer, termin i kwotę. Termin w `termin`
-- to dzień po przesunięciu na dzień roboczy (art. 12 § 5 Ordynacji), a `termin_podany` to
-- dzień wpisany z dokumentu, żeby odmowa i wydruk mogły pokazać oba.
--
-- Wpłaty rat idą do osobnej tabeli, a nie do `wplata`: rata ma inny termin i inną kwotę
-- niż zobowiązanie za okres, więc zapis w `wplata` zmieniłby stan zaliczek i VAT.

CREATE TABLE decyzja_organu (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    -- Zobowiązanie, którego dotyczy dokument. Klucze zamknięte, bo lista zaległości
    -- dopasowuje po nich pozycje (`uslugi.zaleglosci`).
    zobowiazanie TEXT NOT NULL CHECK (zobowiazanie IN (
        'vat', 'zaliczka-pit', 'skladka-zdrowotna', 'zus-dra', 'doplata-zeznania'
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

CREATE TABLE decyzja_organu_rata (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    decyzja_id INTEGER NOT NULL REFERENCES decyzja_organu (id) ON DELETE CASCADE,
    nr INTEGER NOT NULL CHECK (nr > 0),
    termin_podany TEXT NOT NULL CHECK (length(termin_podany) = 10),
    termin TEXT NOT NULL CHECK (length(termin) = 10),
    kwota TEXT NOT NULL CHECK (length(kwota) > 0),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (decyzja_id, nr)
);

CREATE TABLE decyzja_organu_wplata (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rata_id INTEGER NOT NULL REFERENCES decyzja_organu_rata (id) ON DELETE CASCADE,
    data_wplaty TEXT NOT NULL CHECK (length(data_wplaty) = 10),
    kwota TEXT NOT NULL CHECK (length(kwota) > 0),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX idx_decyzja_organu_rata_decyzja ON decyzja_organu_rata (decyzja_id);
CREATE INDEX idx_decyzja_organu_wplata_rata ON decyzja_organu_wplata (rata_id);

CREATE TRIGGER trg_decyzja_organu_entity_id
AFTER INSERT ON decyzja_organu
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE decyzja_organu
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER trg_decyzja_organu_rata_entity_id
AFTER INSERT ON decyzja_organu_rata
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE decyzja_organu_rata
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER trg_decyzja_organu_wplata_entity_id
AFTER INSERT ON decyzja_organu_wplata
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE decyzja_organu_wplata
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Procedura OSS dla sprzedaży na odległość do konsumentów w innych państwach UE
-- (art. 130a-130d ustawy o VAT, art. 22a i 28k).
--
-- Pozycja faktury niesie rodzaj sprzedaży (`wsto`: towar wysłany do innego państwa
-- UE, art. 22a; `tbe`: usługa telekomunikacyjna, nadawcza albo elektroniczna, art. 28k;
-- `poza_oss`: sprzedaż konsumentowi z UE, która nie jest żadną z dwóch powyższych)
-- oraz stawkę VAT państwa nabywcy wraz ze źródłem. Kolumny są NULL dla pozycji
-- zapisanych przed tą migracją: program nie zgaduje ich rodzaju, więc taka pozycja
-- nie wchodzi do progu sprzedaży ani do deklaracji VIU-DO.
ALTER TABLE pozycja_faktury_sprzedazy ADD COLUMN oss_rodzaj TEXT
    CHECK (oss_rodzaj IS NULL OR oss_rodzaj IN ('wsto', 'tbe', 'poza_oss'));

-- Stawka w procentach, jak na stronie krajowego urzędu, np. '19' albo '20.5'.
ALTER TABLE pozycja_faktury_sprzedazy ADD COLUMN oss_stawka_panstwa TEXT
    CHECK (oss_stawka_panstwa IS NULL OR oss_stawka_panstwa <> '');

-- Skąd wzięto stawkę (dziennik urzędowy, strona urzędu skarbowego państwa nabywcy).
ALTER TABLE pozycja_faktury_sprzedazy ADD COLUMN oss_zrodlo_stawki TEXT
    CHECK (oss_zrodlo_stawki IS NULL OR oss_zrodlo_stawki <> '');

-- Rejestracja w procedurze unijnej (art. 130b ust. 1 i 5). Jedna, bo podatnik ma
-- jedno państwo identyfikacji; dla podatnika z siedzibą w kraju zawsze PL.
CREATE TABLE IF NOT EXISTS oss_rejestracja (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    data_rejestracji TEXT NOT NULL CHECK (date(data_rejestracji) IS data_rejestracji),
    panstwo_identyfikacji TEXT NOT NULL DEFAULT 'PL' CHECK (panstwo_identyfikacji = 'PL'),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_oss_rejestracja_entity_id
AFTER INSERT ON oss_rejestracja
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE oss_rejestracja
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Kurs EUR wg EBC, opublikowany w dniu, który przelicza się kwoty VIU-DO (art. 130c
-- ust. 7 ustawy o VAT): ostatni dzień kwartału, a jeżeli wtedy nie publikowano, dzień
-- następny. `kurs_pln` to złote za jedno euro.
CREATE TABLE IF NOT EXISTS oss_kurs_ebc (
    dzien TEXT PRIMARY KEY CHECK (date(dzien) IS dzien),
    kurs_pln TEXT NOT NULL CHECK (CAST(kurs_pln AS REAL) > 0),
    zrodlo TEXT NOT NULL CHECK (length(zrodlo) > 0),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_oss_kurs_ebc_entity_id
AFTER INSERT ON oss_kurs_ebc
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE oss_kurs_ebc
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Procedura importu IOSS (art. 138a-138h ustawy o VAT): sprzedaż na odległość towarów
-- importowanych w przesyłkach o wartości do 150 euro. Idzie w tej samej bazie i na tych
-- samych kolumnach co OSS (migracja 0245): stawka państwa i źródło są w `oss_stawka_panstwa`
-- i `oss_zrodlo_stawki`.
--
-- Rodzaj `ioss` to przesyłka bez wyrobu akcyzowego. Rodzaj `ioss_akcyza` istnieje po to,
-- żeby wyrób akcyzowy był odmową jawną: wyklucza go art. 138a pkt 2, a program nie zgaduje,
-- czy towar jest akcyzowy.
--
-- CHECK na `oss_rodzaj` nie da się poszerzyć przez ALTER TABLE, więc `pozycja_faktury_sprzedazy`
-- jest przebudowywana (wzorzec jak w 0067). Nic nie wskazuje kluczem obcym na tę tabelę,
-- a `v_zlozenie` jej nie czyta, więc przebudowa nie zostawia wiszących wskazań. Kolumny
-- i wyzwalacz są odtworzone wprost z migracji 0004, 0011, 0016, 0041 i 0245.

DROP TRIGGER IF EXISTS trg_pozycja_faktury_sprzedazy_entity_id;

CREATE TABLE pozycja_faktury_sprzedazy_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    faktura_id INTEGER NOT NULL REFERENCES faktura_sprzedazy (id),
    lp INTEGER NOT NULL,
    nazwa TEXT NOT NULL,
    ilosc TEXT NOT NULL,
    jm TEXT NOT NULL,
    cena_netto TEXT NOT NULL,
    wartosc_netto TEXT NOT NULL,
    stawka_vat TEXT NOT NULL,            -- '23'/'8'/'5'/'0'/'zw'/'np'
    kwota_vat TEXT NOT NULL,
    wartosc_brutto TEXT NOT NULL,
    zalacznik_15 INTEGER NOT NULL DEFAULT 0 CHECK (zalacznik_15 IN (0, 1)),
    entity_id TEXT NOT NULL DEFAULT '',
    stan_przed INTEGER NOT NULL DEFAULT 0 CHECK (stan_przed IN (0, 1)),
    oss_rodzaj TEXT
        CHECK (oss_rodzaj IS NULL OR oss_rodzaj IN ('wsto', 'tbe', 'poza_oss', 'ioss', 'ioss_akcyza')),
    oss_stawka_panstwa TEXT
        CHECK (oss_stawka_panstwa IS NULL OR oss_stawka_panstwa <> ''),
    oss_zrodlo_stawki TEXT
        CHECK (oss_zrodlo_stawki IS NULL OR oss_zrodlo_stawki <> ''),
    UNIQUE (faktura_id, lp)
);

INSERT INTO pozycja_faktury_sprzedazy_nowa (
    id, faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto, stawka_vat, kwota_vat,
    wartosc_brutto, zalacznik_15, entity_id, stan_przed, oss_rodzaj, oss_stawka_panstwa,
    oss_zrodlo_stawki
)
SELECT
    id, faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto, stawka_vat, kwota_vat,
    wartosc_brutto, zalacznik_15, entity_id, stan_przed, oss_rodzaj, oss_stawka_panstwa,
    oss_zrodlo_stawki
FROM pozycja_faktury_sprzedazy;

DROP TABLE pozycja_faktury_sprzedazy;
ALTER TABLE pozycja_faktury_sprzedazy_nowa RENAME TO pozycja_faktury_sprzedazy;

CREATE TRIGGER IF NOT EXISTS trg_pozycja_faktury_sprzedazy_entity_id
AFTER INSERT ON pozycja_faktury_sprzedazy
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE pozycja_faktury_sprzedazy
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Zgłoszenie do procedury importu (art. 138e ust. 1 i 6 ustawy o VAT): jedno na podmiot, jak
-- rejestracja OSS. Numer IM ma postać IM + 3 cyfry + 6 cyfr + znak kontrolny (12 znaków, wg
-- zlecenia; ustawa podaje tylko kształt numeru, nie jego postać). Sumy kontrolnej program nie zna.
-- `posrednik_numer_im` jest wypełniony tylko wtedy, gdy podatnika reprezentuje pośrednik
-- (art. 138b ust. 1 pkt 2); format numeru pośrednika ustawa wprost nie podaje, więc sprawdza się
-- tylko, czy nie jest pusty.
CREATE TABLE IF NOT EXISTS ioss_rejestracja (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    numer_im TEXT NOT NULL
        CHECK (numer_im GLOB 'IM[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9A-Z]'),
    data_zgloszenia TEXT NOT NULL CHECK (date(data_zgloszenia) IS data_zgloszenia),
    posrednik_numer_im TEXT
        CHECK (posrednik_numer_im IS NULL OR length(trim(posrednik_numer_im)) > 0),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_ioss_rejestracja_entity_id
AFTER INSERT ON ioss_rejestracja
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE ioss_rejestracja
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Zestawienie miesięczne sprzedaży IOSS. Program nie wystawia faktury IOSS (odmowa w `oss.sprzedaz`),
-- więc sprzedaż wpisuje się tu z miesiąca: państwo konsumpcji, stawka tego państwa, netto w walucie
-- wpisu i kurs złotego do euro (tylko dla PLN; ten sam kurs dla całego miesiąca, art. 138g ust. 7
-- ustawy o VAT). Wpis nie niesie numeru faktury ani dnia sprzedaży, więc nie jest ewidencją z art. 138h.
-- Kwoty są tekstem liczby dziesiętnej, jak w pozostałych tabelach OSS.
CREATE TABLE IF NOT EXISTS ioss_zestawienie (
    id INTEGER PRIMARY KEY,
    rok INTEGER NOT NULL CHECK (rok BETWEEN 2000 AND 2999),
    miesiac INTEGER NOT NULL CHECK (miesiac BETWEEN 1 AND 12),
    kraj TEXT NOT NULL CHECK (length(kraj) = 2 AND kraj = upper(kraj) AND kraj <> 'PL'),
    stawka_panstwa TEXT NOT NULL
        CHECK (CAST(stawka_panstwa AS REAL) > 0 AND CAST(stawka_panstwa AS REAL) <= 100),
    netto TEXT NOT NULL CHECK (CAST(netto AS REAL) > 0),
    waluta TEXT NOT NULL CHECK (waluta IN ('EUR', 'PLN')),
    kurs_pln TEXT CHECK (
        (waluta = 'PLN' AND kurs_pln IS NOT NULL AND CAST(kurs_pln AS REAL) > 0)
        OR (waluta = 'EUR' AND kurs_pln IS NULL)
    ),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_ioss_zestawienie_entity_id
AFTER INSERT ON ioss_zestawienie
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE ioss_zestawienie
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Potwierdzenie, że w miesiącu nie było sprzedaży IOSS. Bez wpisu zestawienia i bez tego potwierdzenia
-- program nie składa deklaracji zerowej: brak wpisu to brak wiedzy, a nie zero.
CREATE TABLE IF NOT EXISTS ioss_brak_sprzedazy (
    rok INTEGER NOT NULL CHECK (rok BETWEEN 2000 AND 2999),
    miesiac INTEGER NOT NULL CHECK (miesiac BETWEEN 1 AND 12),
    potwierdzono TEXT NOT NULL CHECK (date(potwierdzono) IS potwierdzono),
    entity_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (rok, miesiac)
);

CREATE TRIGGER IF NOT EXISTS trg_ioss_brak_sprzedazy_entity_id
AFTER INSERT ON ioss_brak_sprzedazy
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE ioss_brak_sprzedazy
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

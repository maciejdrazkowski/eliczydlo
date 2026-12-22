-- Migracja 0476: nabycie z UE z kilkoma stawkami w jednym dokumencie i korekta nabycia.
--
-- Klucz unikalny obejmuje stawkę: faktura dostawcy z dwiema stawkami (np. 23 % i 5 %) ma dwa wiersze
-- o tym samym dowodzie, a JPK łączy je w jeden wiersz dokumentu (`rejestr_vat.nabycie.zgrupuj_dokumenty`).
-- `koryguje_id` wskazuje pierwotne nabycie, gdy wiersz jest korektą (kwoty ujemne, ten sam okres).
-- Klucz z 0356 jest indeksem częściowym na wiersze nieskreślone i taki zostaje, tylko ze stawką: wycofany
-- dokument można wpisać od nowa.
--
-- Migracja stoi po 0356 i 0452, które przebudowują i rozszerzają tę tabelę: przebudowa o niższym numerze
-- zgubiłaby ich kolumny. Tabela idzie przez kopię z pełną listą kolumn po 0452 (także `srodek_trwaly` z 0321, `wycofane_*` z 0356
-- i `udzial_pojazdu` z 0452). Dane przepisane bez zmian, licznik id przeniesiony, żeby id usuniętego wpisu
-- nie wróciło do użycia.
--
-- Nowa tabela pod tymczasową nazwą, kopia, DROP, RENAME, z wyłączonymi kluczami obcymi, bo
-- `rejestr_vat_srodek_nabycia` (0472) wskazuje na tę tabelę. Zmiana nazwy starej tabeli przepisałaby ten klucz na nazwę,
-- której po DROP nie ma.

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE rejestr_vat_nabycie_towarow_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    okres TEXT NOT NULL,                          -- 'YYYY-MM', wg obowiązku podatkowego
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('WNT', 'IMP')),
    kod_kraju_tin TEXT,                           -- WNT: prefiks numeru VAT UE dostawcy; IMP: NULL
    nr_kontrahenta TEXT NOT NULL,                 -- WNT: numer VAT UE dostawcy bez kodu kraju; IMP: 'BRAK'
    nazwa_kontrahenta TEXT NOT NULL,
    dowod TEXT NOT NULL,                          -- WNT: numer faktury dostawcy; IMP: numer zgłoszenia celnego
    data_wystawienia TEXT NOT NULL,               -- WNT: wystawienie faktury; IMP: dzień dopuszczenia
    data_obowiazku TEXT NOT NULL,
    waluta TEXT NOT NULL,
    kwota_waluty TEXT NOT NULL,                   -- przy korekcie ujemna
    kurs TEXT,                                    -- NULL dla PLN
    tabela_nbp TEXT,                              -- NULL dla PLN
    netto_pln TEXT NOT NULL,                      -- podstawa w złotych: K_23 albo K_25, K_42; przy korekcie ujemna
    stawka_vat TEXT NOT NULL CHECK (stawka_vat IN ('23', '8', '5')),
    podatek_pln TEXT NOT NULL,                    -- K_24 albo K_26, K_43; przy korekcie ujemna
    entity_id TEXT NOT NULL DEFAULT '',
    prawo_do_odliczenia TEXT
        CHECK (prawo_do_odliczenia IN ('pelne', 'czesciowe', 'brak')),
    proporcja_odliczenia TEXT
        CHECK (proporcja_odliczenia IS NULL OR prawo_do_odliczenia = 'czesciowe'),
    vat_do_odliczenia_pln TEXT,
    srodek_trwaly INTEGER
        CHECK (srodek_trwaly IS NULL OR srodek_trwaly IN (0, 1)),
    wycofane_dnia TEXT,
    wycofane_uzasadnienie TEXT,
    udzial_pojazdu TEXT
        CHECK (udzial_pojazdu IS NULL OR udzial_pojazdu = 'nieznany'
               OR (CAST(udzial_pojazdu AS REAL) > 0 AND CAST(udzial_pojazdu AS REAL) <= 1)),
    koryguje_id INTEGER REFERENCES rejestr_vat_nabycie_towarow (id),
    CHECK ((rodzaj = 'WNT' AND kod_kraju_tin IS NOT NULL)
        OR (rodzaj = 'IMP' AND kod_kraju_tin IS NULL)),
    CHECK ((wycofane_dnia IS NULL) = (wycofane_uzasadnienie IS NULL))
);

INSERT INTO rejestr_vat_nabycie_towarow_nowa (
    id, okres, rodzaj, kod_kraju_tin, nr_kontrahenta, nazwa_kontrahenta, dowod,
    data_wystawienia, data_obowiazku, waluta, kwota_waluty, kurs, tabela_nbp,
    netto_pln, stawka_vat, podatek_pln, entity_id,
    prawo_do_odliczenia, proporcja_odliczenia, vat_do_odliczenia_pln, srodek_trwaly,
    wycofane_dnia, wycofane_uzasadnienie, udzial_pojazdu
)
    SELECT
    id, okres, rodzaj, kod_kraju_tin, nr_kontrahenta, nazwa_kontrahenta, dowod,
    data_wystawienia, data_obowiazku, waluta, kwota_waluty, kurs, tabela_nbp,
    netto_pln, stawka_vat, podatek_pln, entity_id,
    prawo_do_odliczenia, proporcja_odliczenia, vat_do_odliczenia_pln, srodek_trwaly,
    wycofane_dnia, wycofane_uzasadnienie, udzial_pojazdu
      FROM rejestr_vat_nabycie_towarow;

DELETE FROM sqlite_sequence WHERE name = 'rejestr_vat_nabycie_towarow_nowa';
INSERT INTO sqlite_sequence (name, seq)
    SELECT 'rejestr_vat_nabycie_towarow_nowa', seq FROM sqlite_sequence
     WHERE name = 'rejestr_vat_nabycie_towarow';

DROP TABLE rejestr_vat_nabycie_towarow;
ALTER TABLE rejestr_vat_nabycie_towarow_nowa RENAME TO rejestr_vat_nabycie_towarow;

CREATE INDEX idx_rejestr_vat_nabycie_towarow_okres ON rejestr_vat_nabycie_towarow (okres);

CREATE UNIQUE INDEX uq_rejestr_vat_nabycie_towarow_aktywny
    ON rejestr_vat_nabycie_towarow (rodzaj, nr_kontrahenta, dowod, stawka_vat) WHERE wycofane_dnia IS NULL;

CREATE TRIGGER trg_rejestr_vat_nabycie_towarow_entity_id
AFTER INSERT ON rejestr_vat_nabycie_towarow
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_nabycie_towarow
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Podstawa składki chorobowej dobrowolnej po limicie 250 % przeciętnego wynagrodzenia (art. 20 ust. 3 u.s.u.s.),
-- od której program policzył składkę tej pozycji. Limit jest na osobę i miesiąc, więc przyciętej podstawy nie
-- da się odtworzyć z `podstawa_spoeczna` pozycji: zależy od innych pozycji osoby w tym miesiącu. Bez tej kolumny
-- raport RCA wpisywał pełną podstawę, choć składkę liczono od przyciętej. NULL to pozycja sprzed tej kolumny:
-- nie wiadomo, jak ją przycięto, więc RCA bierze ją tylko wtedy, gdy limit nie jest przekroczony.
ALTER TABLE pozycja_listy_plac ADD COLUMN podstawa_chorobowa TEXT
    CHECK (podstawa_chorobowa IS NULL OR (podstawa_chorobowa <> '' AND podstawa_chorobowa NOT GLOB '*[^0-9.]*'));

-- Kontrola przed zatwierdzeniem, jak w 0417: dane środka wskazujące na nieistniejące nabycie zatrzymują migrację.
CREATE TEMP TABLE _kontrola_0476 (
    ok INTEGER NOT NULL
        CONSTRAINT klucz_obcy_wskazuje_nieistniejacy_wiersz_uruchom_PRAGMA_foreign_key_check
        CHECK (ok = 1)
);

INSERT INTO _kontrola_0476 (ok)
SELECT 0 WHERE EXISTS (SELECT 1 FROM pragma_foreign_key_check('rejestr_vat_srodek_nabycia') WHERE "parent" = 'rejestr_vat_nabycie_towarow');

DROP TABLE _kontrola_0476;

COMMIT;

PRAGMA foreign_keys = ON;

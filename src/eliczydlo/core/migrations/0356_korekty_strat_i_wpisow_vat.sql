-- Straty z lat ubiegłych: czy przed programem użyto już odliczenia jednorazowego (art. 9 ust. 3 pkt 2).
-- 1 = tak (jednorazowe wykorzystane, w programie wolno tylko do udziału z pkt 1), 0 = nie.
-- NULL = wiersz zapisany przed tą migracją, odpowiedzi nie ma. Program nie zgaduje: odliczenie
-- jednorazowe takiej straty odmawia, dopóki strata nie zostanie wpisana ponownie z odpowiedzią.

ALTER TABLE strata_z_lat ADD COLUMN jednorazowe_przed_programem INTEGER
    CHECK (jednorazowe_przed_programem IS NULL OR jednorazowe_przed_programem IN (0, 1));

-- Strata, przed którą nic nie odliczono (kwota 0), nie ma jednorazowego odliczenia do wykazania:
-- odpowiedź wynika z danych, więc dostaje 0 zamiast NULL. Porównanie liczbowe, bo kwota to TEXT
-- (zapis '0', '0.00' i inne warianty liczby zerowej są równoważne).
UPDATE strata_z_lat SET jednorazowe_przed_programem = 0
 WHERE CAST(odliczono_przed_programem AS REAL) = 0;

-- Wycofanie wpisu nabycia i dowodu wywozu z uzasadnieniem (uwaga C226#14). Wpis po złożeniu VAT-UE
-- albo JPK nie znika: zostaje z datą i uzasadnieniem, a korektę składa się osobno. Stare UNIQUE z
-- 0167 (rodzaj, nr kontrahenta, dowód) i 0168 (faktura) blokowałyby ponowny wpis tego samego dokumentu
-- po wycofaniu, więc zamiast nich są częściowe indeksy na wiersze nieskreślone. SQLite nie zdejmuje
-- UNIQUE z CREATE TABLE, więc tabele idą przez kopię (dane przepisane bez zmian, licznik id
-- przeniesiony, żeby id usuniętego wpisu nie wróciło do użycia).

ALTER TABLE rejestr_vat_nabycie_towarow RENAME TO rejestr_vat_nabycie_towarow_przed_0356;

CREATE TABLE rejestr_vat_nabycie_towarow (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    okres TEXT NOT NULL,
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('WNT', 'IMP')),
    kod_kraju_tin TEXT,
    nr_kontrahenta TEXT NOT NULL,
    nazwa_kontrahenta TEXT NOT NULL,
    dowod TEXT NOT NULL,
    data_wystawienia TEXT NOT NULL,
    data_obowiazku TEXT NOT NULL,
    waluta TEXT NOT NULL,
    kwota_waluty TEXT NOT NULL,
    kurs TEXT,
    tabela_nbp TEXT,
    netto_pln TEXT NOT NULL,
    stawka_vat TEXT NOT NULL CHECK (stawka_vat IN ('23', '8', '5')),
    podatek_pln TEXT NOT NULL,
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
    CHECK ((rodzaj = 'WNT' AND kod_kraju_tin IS NOT NULL)
        OR (rodzaj = 'IMP' AND kod_kraju_tin IS NULL)),
    CHECK ((wycofane_dnia IS NULL) = (wycofane_uzasadnienie IS NULL))
);

INSERT INTO rejestr_vat_nabycie_towarow (
    id, okres, rodzaj, kod_kraju_tin, nr_kontrahenta, nazwa_kontrahenta, dowod,
    data_wystawienia, data_obowiazku, waluta, kwota_waluty, kurs, tabela_nbp,
    netto_pln, stawka_vat, podatek_pln, entity_id,
    prawo_do_odliczenia, proporcja_odliczenia, vat_do_odliczenia_pln, srodek_trwaly
)
    SELECT
    id, okres, rodzaj, kod_kraju_tin, nr_kontrahenta, nazwa_kontrahenta, dowod,
    data_wystawienia, data_obowiazku, waluta, kwota_waluty, kurs, tabela_nbp,
    netto_pln, stawka_vat, podatek_pln, entity_id,
    prawo_do_odliczenia, proporcja_odliczenia, vat_do_odliczenia_pln, srodek_trwaly
      FROM rejestr_vat_nabycie_towarow_przed_0356;

DELETE FROM sqlite_sequence WHERE name = 'rejestr_vat_nabycie_towarow';
INSERT INTO sqlite_sequence (name, seq)
    SELECT 'rejestr_vat_nabycie_towarow', seq FROM sqlite_sequence
     WHERE name = 'rejestr_vat_nabycie_towarow_przed_0356';

DROP TABLE rejestr_vat_nabycie_towarow_przed_0356;

CREATE INDEX idx_rejestr_vat_nabycie_towarow_okres ON rejestr_vat_nabycie_towarow (okres);

CREATE UNIQUE INDEX uq_rejestr_vat_nabycie_towarow_aktywny
    ON rejestr_vat_nabycie_towarow (rodzaj, nr_kontrahenta, dowod) WHERE wycofane_dnia IS NULL;

CREATE TRIGGER trg_rejestr_vat_nabycie_towarow_entity_id
AFTER INSERT ON rejestr_vat_nabycie_towarow
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_nabycie_towarow
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE dowod_wdt_eksportu RENAME TO dowod_wdt_eksportu_przed_0356;

CREATE TABLE dowod_wdt_eksportu (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    faktura_sprzedazy_id INTEGER NOT NULL REFERENCES faktura_sprzedazy (id),
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('WDT', 'EKS')),
    data_otrzymania TEXT NOT NULL,
    dokument TEXT NOT NULL,
    entity_id TEXT NOT NULL DEFAULT '',
    wycofane_dnia TEXT,
    wycofane_uzasadnienie TEXT,
    CHECK ((wycofane_dnia IS NULL) = (wycofane_uzasadnienie IS NULL))
);

INSERT INTO dowod_wdt_eksportu (id, faktura_sprzedazy_id, rodzaj, data_otrzymania, dokument, entity_id)
    SELECT id, faktura_sprzedazy_id, rodzaj, data_otrzymania, dokument, entity_id
      FROM dowod_wdt_eksportu_przed_0356;

DELETE FROM sqlite_sequence WHERE name = 'dowod_wdt_eksportu';
INSERT INTO sqlite_sequence (name, seq)
    SELECT 'dowod_wdt_eksportu', seq FROM sqlite_sequence
     WHERE name = 'dowod_wdt_eksportu_przed_0356';

DROP TABLE dowod_wdt_eksportu_przed_0356;

CREATE UNIQUE INDEX uq_dowod_wdt_eksportu_faktura_aktywny
    ON dowod_wdt_eksportu (faktura_sprzedazy_id) WHERE wycofane_dnia IS NULL;

CREATE TRIGGER trg_dowod_wdt_eksportu_entity_id
AFTER INSERT ON dowod_wdt_eksportu
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE dowod_wdt_eksportu
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

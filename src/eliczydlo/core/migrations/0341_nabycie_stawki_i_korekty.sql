-- Migracja 0341: nabycie z UE z kilkoma stawkami w jednym dokumencie i korekta nabycia.
--
-- Klucz unikalny obejmuje stawkę: faktura dostawcy z dwiema stawkami (np. 23 % i 5 %) ma dwa wiersze
-- o tym samym dowodzie, a JPK łączy je w jeden wiersz dokumentu (`rejestr_vat.nabycie.zgrupuj_dokumenty`).
-- `koryguje_id` wskazuje pierwotne nabycie, gdy wiersz jest korektą (kwoty ujemne, ten sam okres).
-- SQLite nie zmienia UNIQUE ani CHECK, więc tabela idzie przez kopię: te same kolumny i dane,
-- nowy klucz i nowa kolumna. Nic poza tą tabelą nie wskazuje na jej wiersze.

BEGIN;

ALTER TABLE rejestr_vat_nabycie_towarow RENAME TO rejestr_vat_nabycie_towarow_przed_0341;

CREATE TABLE rejestr_vat_nabycie_towarow (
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
    koryguje_id INTEGER REFERENCES rejestr_vat_nabycie_towarow (id),
    CHECK ((rodzaj = 'WNT' AND kod_kraju_tin IS NOT NULL)
        OR (rodzaj = 'IMP' AND kod_kraju_tin IS NULL)),
    UNIQUE (rodzaj, nr_kontrahenta, dowod, stawka_vat)
);

INSERT INTO rejestr_vat_nabycie_towarow (
    id, okres, rodzaj, kod_kraju_tin, nr_kontrahenta, nazwa_kontrahenta, dowod,
    data_wystawienia, data_obowiazku, waluta, kwota_waluty, kurs, tabela_nbp,
    netto_pln, stawka_vat, podatek_pln, entity_id,
    prawo_do_odliczenia, proporcja_odliczenia, vat_do_odliczenia_pln
)
    SELECT id, okres, rodzaj, kod_kraju_tin, nr_kontrahenta, nazwa_kontrahenta, dowod,
           data_wystawienia, data_obowiazku, waluta, kwota_waluty, kurs, tabela_nbp,
           netto_pln, stawka_vat, podatek_pln, entity_id,
           prawo_do_odliczenia, proporcja_odliczenia, vat_do_odliczenia_pln
      FROM rejestr_vat_nabycie_towarow_przed_0341;

DROP TABLE rejestr_vat_nabycie_towarow_przed_0341;

CREATE INDEX idx_rejestr_vat_nabycie_towarow_okres ON rejestr_vat_nabycie_towarow (okres);

CREATE TRIGGER trg_rejestr_vat_nabycie_towarow_entity_id
AFTER INSERT ON rejestr_vat_nabycie_towarow
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_nabycie_towarow
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Cena pozycji wywozu z ręcznie wpisaną stawką krajową: netto albo brutto (art. 29a ust. 1 i 6 pkt 1 ustawy o VAT).
-- Stare wiersze z 0285 powstały bez tego pytania (program zakładał netto), więc wracają do potwierdzenia:
-- dostawa nie wchodzi do JPK, dopóki stawka nie zostanie wpisana ponownie z ceną.
ALTER TABLE stawka_krajowa_pozycji ADD COLUMN cena_brutto INTEGER NOT NULL DEFAULT 0 CHECK (cena_brutto IN (0, 1));

UPDATE stawka_krajowa_pozycji SET do_potwierdzenia = 1;

-- Należność określona w umowie (art. 30 ust. 1 pkt 5a ustawy o PIT): od niej zależy, czy pozycja idzie
-- ryczałtem 12 %, a nie od kwoty pozycji. Dotyczy zlecenia, dzieła i powołania (art. 13 pkt 2 i 5–9).
ALTER TABLE umowa_placowa ADD COLUMN kwota_naleznosci TEXT
    CHECK (kwota_naleznosci IS NULL
           OR rodzaj IN ('umowa_zlecenia', 'umowa_o_dzielo', 'powolanie'));

-- Zwolnienie z FP i FGŚP (art. 263 ustawy o rynku pracy i art. 9a ustawy o ochronie roszczeń pracowniczych,
-- art. 262 ust. 1 i art. 9b ust. 1, art. 262 ust. 2 i art. 9c): tylko umowa o pracę. Rodzaj i data idą razem;
-- tę parę pilnuje kartoteka (ALTER nie może sprawdzać kolumny dopisywanej w następnym kroku).
ALTER TABLE umowa_placowa ADD COLUMN zwolnienie_fp TEXT
    CHECK (zwolnienie_fp IS NULL
           OR (rodzaj = 'umowa_o_prace'
               AND zwolnienie_fp IN ('powrot_z_urlopu', 'bezrobotny_50', 'bezrobotny_do_30')));
ALTER TABLE umowa_placowa ADD COLUMN zwolnienie_fp_data TEXT
    CHECK (zwolnienie_fp_data IS NULL OR date(zwolnienie_fp_data) IS zwolnienie_fp_data);

COMMIT;

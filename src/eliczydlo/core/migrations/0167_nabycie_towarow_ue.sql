-- Migracja 0167: nabycie towarów z UE (WNT) i import towarów rozliczany w deklaracji (art. 33a).
--
-- Wiersz powstaje bez faktury zakupu: faktura dostawcy z innego państwa UE nie jest w KSeF,
-- a zgłoszenie celne importu nie jest fakturą. Jeden wiersz niesie obie strony rejestru VAT:
-- sprzedażową (K_23/K_24 dla WNT, K_25/K_26 dla importu) i zakupową (K_42/K_43, prawo do
-- odliczenia pełne), więc kwoty po obu stronach nie mogą się rozjechać.
-- Kwoty w złotych są TEXT (Decimal) jak w pozostałych tabelach rejestru.
--
-- Informacja VAT-UE zapisuje pozycje z grupą WNT (Grupa2), a CHECK w tabeli
-- `vat_ue_informacja_pozycja` (0078) zna tylko WDT i USL. SQLite nie zmienia CHECK,
-- więc tabela idzie przez kopię: ten sam zestaw kolumn, te same klucze, dane
-- przepisane bez zmian. Nic poza tą tabelą nie wskazuje na pozycje informacji.

BEGIN;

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
    kwota_waluty TEXT NOT NULL,
    kurs TEXT,                                    -- NULL dla PLN
    tabela_nbp TEXT,                              -- NULL dla PLN
    netto_pln TEXT NOT NULL,                      -- podstawa w złotych: K_23 albo K_25, K_42
    stawka_vat TEXT NOT NULL CHECK (stawka_vat IN ('23', '8', '5')),
    podatek_pln TEXT NOT NULL,                    -- K_24 albo K_26, K_43
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK ((rodzaj = 'WNT' AND kod_kraju_tin IS NOT NULL)
        OR (rodzaj = 'IMP' AND kod_kraju_tin IS NULL)),
    UNIQUE (rodzaj, nr_kontrahenta, dowod)
);

CREATE INDEX idx_rejestr_vat_nabycie_towarow_okres ON rejestr_vat_nabycie_towarow (okres);

CREATE TRIGGER trg_rejestr_vat_nabycie_towarow_entity_id
AFTER INSERT ON rejestr_vat_nabycie_towarow
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_nabycie_towarow
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE vat_ue_informacja_pozycja RENAME TO vat_ue_informacja_pozycja_przed_0167;

CREATE TABLE vat_ue_informacja_pozycja (
    informacja_id INTEGER NOT NULL REFERENCES vat_ue_informacja (id),
    grupa TEXT NOT NULL CHECK (grupa IN ('WDT', 'WNT', 'USL')),
    kraj TEXT NOT NULL CHECK (length(kraj) = 2),
    nr_vat TEXT NOT NULL CHECK (length(nr_vat) BETWEEN 1 AND 12),
    flaga INTEGER NOT NULL CHECK (flaga IN (0, 1, 2)),
    kwota INTEGER NOT NULL CHECK (kwota >= 0),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK ((grupa = 'WDT' AND flaga IN (1, 2)) OR (grupa = 'WNT' AND flaga = 1)
        OR (grupa = 'USL' AND flaga = 0)),
    PRIMARY KEY (informacja_id, grupa, kraj, nr_vat, flaga)
);

INSERT INTO vat_ue_informacja_pozycja
    SELECT informacja_id, grupa, kraj, nr_vat, flaga, kwota, entity_id
      FROM vat_ue_informacja_pozycja_przed_0167;

DROP TABLE vat_ue_informacja_pozycja_przed_0167;

CREATE TRIGGER trg_vat_ue_informacja_pozycja_entity_id
AFTER INSERT ON vat_ue_informacja_pozycja
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE vat_ue_informacja_pozycja
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

-- Migracja 0243: przemieszczenia własnych towarów między państwami UE (art. 11 ust. 1,
-- art. 13 ust. 3 i 4 ustawy o VAT) i magazyn typu call-off stock wysłany z Polski
-- (art. 13h–13l ustawy o VAT).
--
-- Przemieszczenie nie ma faktury, więc jest dokumentem wewnętrznym jak w migracji 0169:
-- dostaje numer WEW/RRRR/NNNN (wspólna numeracja z `rejestr_vat_wewnetrzny`), a `jpk` czyta
-- je jako wiersze SprzedazWiersz/ZakupWiersz z TypDokumentu WEW. Rodzaje:
--   * `wdt`: WDT z art. 13 ust. 3, K_21, VAT-UE grupa 1;
--   * `wnt`: WNT z art. 11 ust. 1, K_23/K_24 i K_42/K_43, VAT-UE grupa 2;
--   * `wylaczenie`: przemieszczenie bez podatku z art. 13 ust. 4 (pkt 6–8), tylko ewidencja
--     z art. 109 ust. 9, 9a, 10 i 10a; bez kwot i bez VAT-UE.
-- Wiersz `call_off_id` wskazuje przemieszczenie, które zastąpiło WDT z magazynu call-off
-- po upływie 12 miesięcy (art. 13l ust. 1).
--
-- Magazyn call-off wysłany z Polski ma własną tabelę: to ewidencja z art. 109 ust. 11c,
-- termin 12 miesięcy od wprowadzenia do magazynu (art. 13i) i wpis do VAT-UE grupy 4.
-- Kwoty w TEXT jak w pozostałych tabelach rejestru (Decimal bez gubienia groszy).

BEGIN;

CREATE TABLE rejestr_vat_call_off (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nazwa_nabywcy TEXT NOT NULL,                  -- kto przejmie towar z magazynu (art. 13h ust. 2 pkt 3)
    nr_vat_nabywcy TEXT NOT NULL,                 -- numer VAT UE nabywcy z prefiksem kraju
    kraj TEXT NOT NULL CHECK (length(kraj) = 2),  -- kraj magazynu (prefiks numeru nabywcy)
    nr_vat_wlasny TEXT NOT NULL,                  -- numer VAT UE podatnika w tym państwie (art. 13l)
    data_wysylki TEXT NOT NULL,                   -- 'YYYY-MM-DD': wysyłka z Polski, okres ewidencji
    data_wprowadzenia TEXT NOT NULL,              -- 'YYYY-MM-DD': start 12 miesięcy (art. 13i)
    termin_przejecia TEXT NOT NULL,               -- ostatni dzień 12 miesięcy od wprowadzenia
    wartosc TEXT NOT NULL,                        -- Decimal: cena nabycia albo koszt wytworzenia
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK (data_wysylki <= data_wprowadzenia),
    CHECK (data_wprowadzenia < termin_przejecia)
);

CREATE TRIGGER trg_rejestr_vat_call_off_entity_id
AFTER INSERT ON rejestr_vat_call_off
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_call_off
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Zdarzenia wysyłki przed konwersją: przejęcie (art. 13i, częściowe, wartość w `wartosc`) i powrót
-- towaru (art. 13l ust. 2, zamyka pozostałą wartość). Ustanie warunków (art. 13k) i rozliczenie po
-- terminie (art. 13l ust. 1) to przemieszczenie WDT z `call_off_id`, nie zdarzenie.
CREATE TABLE rejestr_vat_call_off_zdarzenie (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    call_off_id INTEGER NOT NULL REFERENCES rejestr_vat_call_off (id),
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('przejecie', 'powrot')),
    data TEXT NOT NULL,                           -- 'YYYY-MM-DD' dzień zdarzenia w terminie 12 miesięcy
    wartosc TEXT NOT NULL,                        -- Decimal: część wartości wysyłki (powrot: pozostała wartość)
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER trg_rejestr_vat_call_off_zdarzenie_entity_id
AFTER INSERT ON rejestr_vat_call_off_zdarzenie
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_call_off_zdarzenie
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TABLE rejestr_vat_przemieszczenie (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    okres TEXT NOT NULL,                          -- 'YYYY-MM': wdt/wnt, 15. dzień nast. miesiąca (art. 20); wylaczenie, miesiąc ruchu
    dowod_sprzedazy TEXT NOT NULL UNIQUE,         -- 'WEW/RRRR/NNNN', wspólna numeracja z rejestr_vat_wewnetrzny
    data_przemieszczenia TEXT NOT NULL,           -- 'YYYY-MM-DD'
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('wdt', 'wnt', 'wylaczenie')),
    podstawa TEXT NOT NULL,                       -- 'art. 13 ust. 3', 'art. 11 ust. 1', 'art. 13 ust. 4 pkt 6' …
    kraj TEXT NOT NULL CHECK (length(kraj) = 2),  -- kraj przeznaczenia (WDT) albo wysyłki (WNT)
    nr_vat_ue TEXT,                               -- numer VAT UE podatnika w tym państwie (wdt, wnt)
    wartosc TEXT NOT NULL,                        -- Decimal: cena nabycia albo koszt wytworzenia (art. 29a ust. 3)
    stawka TEXT CHECK (stawka IN ('23', '8', '5') OR stawka IS NULL),  -- tylko wnt
    prawo_do_odliczenia TEXT
        CHECK (prawo_do_odliczenia IN ('pelne', 'brak') OR prawo_do_odliczenia IS NULL),  -- tylko wnt
    data_powrotu TEXT,                            -- wylaczenie: powrót towaru z naprawy albo użycia
    powod_braku_vat TEXT,                         -- wylaczenie: dlaczego przemieszczenie nie jest WDT
    call_off_id INTEGER REFERENCES rejestr_vat_call_off (id),  -- wdt z art. 13l po upływie terminu
    k_21 TEXT,
    k_23 TEXT,
    k_24 TEXT,
    k_42 TEXT,
    k_43 TEXT,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK (
        (rodzaj = 'wdt' AND nr_vat_ue IS NOT NULL AND k_21 IS NOT NULL
            AND k_23 IS NULL AND k_24 IS NULL AND k_42 IS NULL AND k_43 IS NULL
            AND stawka IS NULL AND prawo_do_odliczenia IS NULL AND powod_braku_vat IS NULL)
        OR (rodzaj = 'wnt' AND nr_vat_ue IS NOT NULL AND k_21 IS NULL
            AND k_23 IS NOT NULL AND k_24 IS NOT NULL AND stawka IS NOT NULL
            AND prawo_do_odliczenia = 'pelne' AND k_42 IS NOT NULL AND k_43 IS NOT NULL
            AND powod_braku_vat IS NULL AND call_off_id IS NULL)
        OR (rodzaj = 'wnt' AND nr_vat_ue IS NOT NULL AND k_21 IS NULL
            AND k_23 IS NOT NULL AND k_24 IS NOT NULL AND stawka IS NOT NULL
            AND prawo_do_odliczenia = 'brak' AND k_42 IS NULL AND k_43 IS NULL
            AND powod_braku_vat IS NULL AND call_off_id IS NULL)
        OR (rodzaj = 'wylaczenie' AND k_21 IS NULL AND k_23 IS NULL AND k_24 IS NULL
            AND k_42 IS NULL AND k_43 IS NULL AND stawka IS NULL
            AND prawo_do_odliczenia IS NULL AND nr_vat_ue IS NULL
            AND powod_braku_vat IS NOT NULL AND call_off_id IS NULL)
    )
);

CREATE INDEX idx_rejestr_vat_przemieszczenie_okres ON rejestr_vat_przemieszczenie (okres);

CREATE TRIGGER trg_rejestr_vat_przemieszczenie_entity_id
AFTER INSERT ON rejestr_vat_przemieszczenie
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_przemieszczenie
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Informacja VAT-UE niesie też grupę 4 (wysyłka do magazynu call-off, schema VAT-UE(5) v2-0E,
-- Grupa4). CHECK w `vat_ue_informacja_pozycja` (0078, 0167) zna tylko WDT, WNT i USL, a SQLite
-- nie zmienia CHECK, więc tabela idzie przez kopię jak w 0167. Dane i klucze zostają bez zmian.
-- Pozycja grupy 4 nie ma kwoty w schemie; w tabeli niesie wartość 1 jako znacznik obecności.

ALTER TABLE vat_ue_informacja_pozycja RENAME TO vat_ue_informacja_pozycja_przed_0243;

CREATE TABLE vat_ue_informacja_pozycja (
    informacja_id INTEGER NOT NULL REFERENCES vat_ue_informacja (id),
    grupa TEXT NOT NULL CHECK (grupa IN ('WDT', 'WNT', 'USL', 'CO')),
    kraj TEXT NOT NULL CHECK (length(kraj) = 2),
    nr_vat TEXT NOT NULL CHECK (length(nr_vat) BETWEEN 1 AND 12),
    flaga INTEGER NOT NULL CHECK (flaga IN (0, 1, 2)),
    kwota INTEGER NOT NULL CHECK (kwota >= 0),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK ((grupa = 'WDT' AND flaga IN (1, 2)) OR (grupa = 'WNT' AND flaga = 1)
        OR (grupa = 'USL' AND flaga = 0) OR (grupa = 'CO' AND flaga = 1)),
    PRIMARY KEY (informacja_id, grupa, kraj, nr_vat, flaga)
);

INSERT INTO vat_ue_informacja_pozycja
    SELECT informacja_id, grupa, kraj, nr_vat, flaga, kwota, entity_id
      FROM vat_ue_informacja_pozycja_przed_0243;

DROP TABLE vat_ue_informacja_pozycja_przed_0243;

CREATE TRIGGER trg_vat_ue_informacja_pozycja_entity_id
AFTER INSERT ON vat_ue_informacja_pozycja
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE vat_ue_informacja_pozycja
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

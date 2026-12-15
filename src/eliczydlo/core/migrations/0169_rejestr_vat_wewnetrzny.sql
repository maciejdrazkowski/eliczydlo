-- Migracja 0169: dokument wewnętrzny w rejestrze VAT sprzedaży dla nieodpłatnego
-- przekazania towaru, użycia towaru i nieodpłatnego świadczenia usług
-- (art. 7 ust. 2, art. 8 ust. 2 ustawy o VAT).
--
-- Dokument nie ma faktury, więc nie ma wiersza `rejestr_vat_sprzedaz` (UNIQUE na
-- `faktura_sprzedazy_id`) ani numeru KSeF. Wzór jak w `rejestr_vat_import_uslug`
-- (migracja 0050): osobna tabela, którą `jpk` czyta jako wiersze SprzedazWiersz
-- z TypDokumentu WEW i BFK.
--
-- Każdy dokument dostaje numer i wiersz, także gdy VAT nie powstaje (prezent
-- w wyłączeniu, brak prawa do odliczenia). Wtedy wszystkie kolumny K_15..K_20
-- są NULL, a `powod_braku_vat` mówi dlaczego. Do JPK idą tylko wiersze z kwotami.
--
-- Kolumny K_15..K_20 wypełnia jedna para wg stawki, tak jak w rejestrze sprzedaży:
-- 23 % to K_19 i K_20, 8 % to K_17 i K_18, 5 % to K_15 i K_16.

BEGIN;

CREATE TABLE rejestr_vat_wewnetrzny (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    okres TEXT NOT NULL,                          -- 'YYYY-MM', wg daty zdarzenia (obowiązek podatkowy)
    dowod_sprzedazy TEXT NOT NULL UNIQUE,         -- 'WEW/RRRR/NNNN', numer dokumentu programu
    data_zdarzenia TEXT NOT NULL,                 -- 'YYYY-MM-DD': przekazanie, użycie albo świadczenie
    rodzaj TEXT NOT NULL
        CHECK (rodzaj IN ('przekazanie', 'prezent', 'uzycie', 'usluga')),
    nazwa_odbiorcy TEXT NOT NULL,                 -- kto dostał nieodpłatnie (osoba albo podmiot)
    wartosc TEXT NOT NULL,                        -- Decimal bez VAT: cena nabycia albo koszt świadczenia
    ilosc INTEGER CHECK (ilosc IS NULL OR ilosc >= 1),  -- tylko prezent
    stawka TEXT NOT NULL CHECK (stawka IN ('23', '8', '5')),
    prawo_do_odliczenia TEXT
        CHECK (prawo_do_odliczenia IN ('pelne', 'brak') OR prawo_do_odliczenia IS NULL),
    ewidencja INTEGER CHECK (ewidencja IS NULL OR ewidencja IN (0, 1)),  -- tylko prezent
    k_15 TEXT,
    k_16 TEXT,
    k_17 TEXT,
    k_18 TEXT,
    k_19 TEXT,
    k_20 TEXT,
    powod_braku_vat TEXT,                         -- NULL, gdy VAT powstaje
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK (
        (stawka = '23' AND k_19 IS NOT NULL AND k_20 IS NOT NULL
            AND k_15 IS NULL AND k_16 IS NULL AND k_17 IS NULL AND k_18 IS NULL)
        OR (stawka = '8' AND k_17 IS NOT NULL AND k_18 IS NOT NULL
            AND k_15 IS NULL AND k_16 IS NULL AND k_19 IS NULL AND k_20 IS NULL)
        OR (stawka = '5' AND k_15 IS NOT NULL AND k_16 IS NOT NULL
            AND k_17 IS NULL AND k_18 IS NULL AND k_19 IS NULL AND k_20 IS NULL)
        OR (k_15 IS NULL AND k_16 IS NULL AND k_17 IS NULL AND k_18 IS NULL
            AND k_19 IS NULL AND k_20 IS NULL AND powod_braku_vat IS NOT NULL)
    )
);

CREATE INDEX idx_rejestr_vat_wewnetrzny_okres ON rejestr_vat_wewnetrzny (okres);

CREATE TRIGGER trg_rejestr_vat_wewnetrzny_entity_id
AFTER INSERT ON rejestr_vat_wewnetrzny
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_wewnetrzny
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

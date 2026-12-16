-- Migracja 0140: raport dobowy z kasy rejestrującej (oznaczenie RO) w rejestrze VAT
-- sprzedaży. Sprzedaż zaewidencjonowana kasą nie ma faktury, więc nie ma wiersza
-- `rejestr_vat_sprzedaz` (UNIQUE na `faktura_sprzedazy_id`). Wzór jak w migracji 0169
-- (dokument wewnętrzny): osobna tabela, którą `jpk` czyta jako wiersze SprzedazWiersz
-- z TypDokumentu RO i BFK.
--
-- Raport wpisuje człowiek z sumy brutto z raportu kasy i stawki VAT. Program liczy
-- netto i podatek. Kolumny K_15..K_20 wypełnia jedna para wg stawki, tak jak w
-- rejestrze sprzedaży: 23 % to K_19 i K_20, 8 % to K_17 i K_18, 5 % to K_15 i K_16.

BEGIN;

CREATE TABLE rejestr_vat_raport_kasy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    okres TEXT NOT NULL,                          -- 'YYYY-MM', wg daty raportu (obowiązek podatkowy)
    dowod_sprzedazy TEXT NOT NULL UNIQUE,         -- 'RO/RRRR/NNNN', numer raportu nadany przez program
    data_raportu TEXT NOT NULL,                   -- 'YYYY-MM-DD': dzień, którego dotyczy raport kasy
    stawka TEXT NOT NULL CHECK (stawka IN ('23', '8', '5')),
    brutto TEXT NOT NULL,                         -- kwota z raportu kasy, z VAT
    netto TEXT NOT NULL,                          -- brutto podzielone przez (1 + stawka), zaokrąglone do grosza
    podatek TEXT NOT NULL,                        -- brutto minus netto
    k_15 TEXT,
    k_16 TEXT,
    k_17 TEXT,
    k_18 TEXT,
    k_19 TEXT,
    k_20 TEXT,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK (
        (stawka = '23' AND k_19 IS NOT NULL AND k_20 IS NOT NULL
            AND k_15 IS NULL AND k_16 IS NULL AND k_17 IS NULL AND k_18 IS NULL)
        OR (stawka = '8' AND k_17 IS NOT NULL AND k_18 IS NOT NULL
            AND k_15 IS NULL AND k_16 IS NULL AND k_19 IS NULL AND k_20 IS NULL)
        OR (stawka = '5' AND k_15 IS NOT NULL AND k_16 IS NOT NULL
            AND k_17 IS NULL AND k_18 IS NULL AND k_19 IS NULL AND k_20 IS NULL)
    )
);

CREATE INDEX idx_rejestr_vat_raport_kasy_okres ON rejestr_vat_raport_kasy (okres);

CREATE TRIGGER trg_rejestr_vat_raport_kasy_entity_id
AFTER INSERT ON rejestr_vat_raport_kasy
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_raport_kasy
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

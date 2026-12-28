-- Migracja 0494: raport kasy (RO) ze stawką 0 % i zwolnioną (zw).
--
-- Raport kasy przyjmował tylko 23, 8 i 5 %, także w CHECK bazy, więc sprzedaży zwolnionej z kasy nie dało się wpisać.
-- W JPK_V7M(3) zwolniona to K_10, a 0 % to K_13, więc tabela dostaje te dwie kolumny. Stawka `zw` niesie tylko K_10,
-- a `0` tylko K_13; podatku nie ma ani w jednej, bo netto równa się brutto.
--
-- SQLite nie zmienia CHECK w istniejącej tabeli, więc tabelę przebudowuje się: wiersze idą z tymi samymi `id`, datami,
-- kwotami i `utworzono_ts`, a licznik AUTOINCREMENT przechodzi na nową tabelę przed `DROP` (wzór 0047), żeby id
-- usuniętego ostatnio raportu nie wróciło do obiegu. Indeksy i wyzwalacz odtwarza się tekstem z 0140 i 0352.

BEGIN;

CREATE TABLE rejestr_vat_raport_kasy_nowy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    okres TEXT NOT NULL,                          -- 'YYYY-MM', wg daty raportu (obowiązek podatkowy)
    dowod_sprzedazy TEXT NOT NULL UNIQUE,         -- 'RO/RRRR/NNNN', numer raportu nadany przez program
    data_raportu TEXT NOT NULL,                   -- 'YYYY-MM-DD': dzień, którego dotyczy raport kasy
    stawka TEXT NOT NULL CHECK (stawka IN ('23', '8', '5', '0', 'zw')),
    brutto TEXT NOT NULL,                         -- kwota z raportu kasy, z VAT
    netto TEXT NOT NULL,                          -- brutto podzielone przez (1 + stawka), zaokrąglone do grosza
    podatek TEXT NOT NULL,                        -- brutto minus netto
    k_10 TEXT,
    k_13 TEXT,
    k_15 TEXT,
    k_16 TEXT,
    k_17 TEXT,
    k_18 TEXT,
    k_19 TEXT,
    k_20 TEXT,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    koryguje_dowod TEXT
        CHECK (koryguje_dowod IS NULL OR length(trim(koryguje_dowod)) > 0),
    CHECK (
        (stawka = '23' AND k_19 IS NOT NULL AND k_20 IS NOT NULL
            AND k_10 IS NULL AND k_13 IS NULL
            AND k_15 IS NULL AND k_16 IS NULL AND k_17 IS NULL AND k_18 IS NULL)
        OR (stawka = '8' AND k_17 IS NOT NULL AND k_18 IS NOT NULL
            AND k_10 IS NULL AND k_13 IS NULL
            AND k_15 IS NULL AND k_16 IS NULL AND k_19 IS NULL AND k_20 IS NULL)
        OR (stawka = '5' AND k_15 IS NOT NULL AND k_16 IS NOT NULL
            AND k_10 IS NULL AND k_13 IS NULL
            AND k_17 IS NULL AND k_18 IS NULL AND k_19 IS NULL AND k_20 IS NULL)
        OR (stawka = '0' AND k_13 IS NOT NULL
            AND k_10 IS NULL AND k_15 IS NULL AND k_16 IS NULL AND k_17 IS NULL AND k_18 IS NULL
            AND k_19 IS NULL AND k_20 IS NULL)
        OR (stawka = 'zw' AND k_10 IS NOT NULL
            AND k_13 IS NULL AND k_15 IS NULL AND k_16 IS NULL AND k_17 IS NULL AND k_18 IS NULL
            AND k_19 IS NULL AND k_20 IS NULL)
    )
);

INSERT INTO rejestr_vat_raport_kasy_nowy (
    id, okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, podatek,
    k_15, k_16, k_17, k_18, k_19, k_20, utworzono_ts, entity_id, koryguje_dowod
)
SELECT
    id, okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, podatek,
    k_15, k_16, k_17, k_18, k_19, k_20, utworzono_ts, entity_id, koryguje_dowod
FROM rejestr_vat_raport_kasy
ORDER BY id;

-- Licznik AUTOINCREMENT starej tabeli przechodzi na nową przed `DROP TABLE`, bo `DROP` kasuje jej wpis w
-- `sqlite_sequence`. Gdyby usunięto raport o najwyższym `id`, nowa tabela po samym INSERT miałaby licznik niższy.
UPDATE sqlite_sequence
   SET seq = max(seq, coalesce((SELECT seq FROM sqlite_sequence WHERE name = 'rejestr_vat_raport_kasy'), 0))
 WHERE name = 'rejestr_vat_raport_kasy_nowy';

INSERT INTO sqlite_sequence (name, seq)
SELECT 'rejestr_vat_raport_kasy_nowy', seq
  FROM sqlite_sequence
 WHERE name = 'rejestr_vat_raport_kasy'
   AND NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name = 'rejestr_vat_raport_kasy_nowy');

DROP TABLE rejestr_vat_raport_kasy;

ALTER TABLE rejestr_vat_raport_kasy_nowy RENAME TO rejestr_vat_raport_kasy;

CREATE INDEX idx_rejestr_vat_raport_kasy_okres ON rejestr_vat_raport_kasy (okres);

CREATE UNIQUE INDEX idx_rejestr_vat_raport_kasy_storno
    ON rejestr_vat_raport_kasy (koryguje_dowod)
    WHERE koryguje_dowod IS NOT NULL;

-- Wyzwalacz tworzy się po kopiowaniu, żeby wiersze z pustym `entity_id` nie dostały NIP-u podmiotu przy przenosinach.
CREATE TRIGGER trg_rejestr_vat_raport_kasy_entity_id
AFTER INSERT ON rejestr_vat_raport_kasy
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_raport_kasy
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

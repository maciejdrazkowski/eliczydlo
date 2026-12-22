-- Migracja 0305: korekta zeznania PIT-36 (skala) i zobowiązanie złożonego zeznania.
--
-- 1. `uzasadnienie_korekty` dostaje rodzaj PIT-36. SQLite nie zmienia CHECK kolumny, więc tabelę
--    przebudowuje się; wiersze i ich id zostają.
-- 2. `zeznanie_pit_plik` zapisuje przy każdym wygenerowaniu zeznania PIT-36L albo PIT-36 skrót pliku
--    i podatek należny z tego pliku. Nadpłata z korekty (art. 81 § 2b Ordynacji podatkowej) to
--    zobowiązanie złożonego zeznania pomniejszone o zobowiązanie z korekty. Złożony plik program
--    poznaje po `zlozenie.sha256_pliku`, tak jak JPK po `jpk_v7m_wysylka` (migracja 0294).

BEGIN;

CREATE TABLE uzasadnienie_korekty_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('PIT-36L', 'PIT-36', 'JPK_V7M', 'JPK_V7K')),
    okres TEXT NOT NULL,
    nadplata TEXT NOT NULL,
    uzasadnienie TEXT NOT NULL CHECK (length(trim(uzasadnienie)) > 0),
    zapisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

INSERT INTO uzasadnienie_korekty_nowa (id, rodzaj, okres, nadplata, uzasadnienie, zapisano_ts, entity_id)
SELECT id, rodzaj, okres, nadplata, uzasadnienie, zapisano_ts, entity_id FROM uzasadnienie_korekty;

DROP TRIGGER IF EXISTS trg_uzasadnienie_korekty_entity_id;
DROP TABLE uzasadnienie_korekty;
ALTER TABLE uzasadnienie_korekty_nowa RENAME TO uzasadnienie_korekty;

CREATE TRIGGER IF NOT EXISTS trg_uzasadnienie_korekty_entity_id
AFTER INSERT ON uzasadnienie_korekty
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE uzasadnienie_korekty
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TABLE IF NOT EXISTS zeznanie_pit_plik (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('PIT-36L', 'PIT-36')),
    rok INTEGER NOT NULL,
    cel_zlozenia INTEGER NOT NULL CHECK (cel_zlozenia IN (1, 2)),
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64 AND sha256 NOT GLOB '*[^0-9a-f]*'),
    zobowiazanie TEXT NOT NULL,

    wygenerowano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    UNIQUE (rodzaj, rok, sha256)
);

CREATE TRIGGER IF NOT EXISTS trg_zeznanie_pit_plik_entity_id
AFTER INSERT ON zeznanie_pit_plik
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zeznanie_pit_plik
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- 3. Rodzaj pozycji z załącznika nr 15 na sprzedaży: towar (1), usługa (0) albo nie podano (NULL).
--    Bramka kwartalnego JPK_V7K liczy próg z art. 99 ust. 3a pkt 2 ustawy o VAT tylko z dostaw
--    towarów z tego załącznika. Wiersze sprzed tej migracji zostają NULL: bramka ich nie zgaduje,
--    tylko traktuje je zachowawczo (jako możliwe towary).
ALTER TABLE pozycja_faktury_sprzedazy
    ADD COLUMN towar_zal15 INTEGER CHECK (towar_zal15 IS NULL OR towar_zal15 IN (0, 1));

-- 4. Rodzaj pozycji z załącznika nr 15 w kartotece: ten sam znacznik co na pozycji faktury. Definicja
--    przechodzi tą drogą do szablonu, planu i faktury; brak wartości (NULL) to „nie podano”, a nie domyślny towar.
ALTER TABLE pozycja_kartoteki
    ADD COLUMN towar_zal15 INTEGER CHECK (towar_zal15 IS NULL OR towar_zal15 IN (0, 1));

COMMIT;

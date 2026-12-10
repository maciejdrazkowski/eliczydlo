-- Migracja 0098: zasiłki macierzyński (311 urlop macierzyński, 319 urlop rodzicielski, 327 urlop
-- ojcowski) i opiekuńczy (312) w `nieobecnosc_zus_rsa`, obok chorobowego 313 i wypadkowego 314.
-- Kody z załącznika nr 24 do rozporządzenia z 9.04.2026 (Dz.U. 2026 poz. 518, część XI).
--
-- 1. Kody: SQLite nie zmienia CHECK przez ALTER, więc tabela jest przebudowywana (ta sama
--    procedura co w migracjach 0029, 0084 i 0095). Kolumny z 0091 i 0096 zostają bez zmian.
-- 2. `rodzaj_opieki` (312, art. 32 ust. 1 ustawy zasiłkowej, Dz.U. 2026 poz. 854): od niego zależy
--    limit dni z art. 33. NULL dla pozostałych kodów.
-- 3. `wariant_wniosku` (311 i 319, art. 31 ust. 1-3): `standard` (100 % za 311, 70 % za 319)
--    albo `art_30a` (81,5 % za oba, wniosek z art. 30a). NULL dla pozostałych kodów.
--
-- Wiersze sprzed migracji dostają NULL w obu kolumnach; były tylko zasiłkami 313/314, więc
-- żadna reguła z nich nie korzysta.

BEGIN;

CREATE TABLE nieobecnosc_zus_rsa_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    umowa_placowa_id INTEGER NOT NULL REFERENCES umowa_placowa (id),

    -- Miesiąc należności, tak jak w `lista_plac.miesiac_naleznosci` (RRRR-MM).
    miesiac_naleznosci TEXT NOT NULL CHECK (miesiac_naleznosci GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),

    -- Kod świadczenia/przerwy z RSA III.B p2 (załącznik nr 24, Dz.U. 2026 poz. 518, część XI):
    -- 311 i 319 i 327 macierzyński, 312 opiekuńczy, 313 chorobowy, 314 wypadkowy.
    kod_swiadczenia TEXT NOT NULL CHECK (kod_swiadczenia IN ('311', '312', '313', '314', '319', '327')),

    okres_od TEXT NOT NULL CHECK (date(okres_od) IS okres_od),
    okres_do TEXT NOT NULL CHECK (date(okres_do) IS okres_do),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    -- Dni zasiłkowe (III.B p5) i kwota (III.B p6), z migracji 0091.
    liczba_dni INTEGER CHECK (liczba_dni IS NULL OR liczba_dni BETWEEN 1 AND 30),
    kwota TEXT CHECK (kwota IS NULL OR kwota GLOB '[0-9]*'),

    -- Przełącznik wynagrodzenia płatnika (DRA V.02), z migracji 0096.
    pobiera_wynagrodzenie INTEGER NOT NULL DEFAULT 0 CHECK (pobiera_wynagrodzenie IN (0, 1)),

    -- Rodzaj opieki (312): art. 32 ust. 1 pkt 1, 2, 2a-2b, 3 ustawy zasiłkowej.
    rodzaj_opieki TEXT CHECK (
        rodzaj_opieki IS NULL OR rodzaj_opieki IN (
            'dziecko_do_8', 'chore_dziecko_do_14', 'dziecko_niepelnosprawne', 'inny_czlonek'
        )
    ),

    -- Wariant wysokości (311 i 319): art. 31 ust. 1-3 ustawy zasiłkowej.
    wariant_wniosku TEXT CHECK (wariant_wniosku IS NULL OR wariant_wniosku IN ('standard', 'art_30a')),

    CHECK (okres_do >= okres_od)
);

INSERT INTO nieobecnosc_zus_rsa_nowa (
    id, umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do,
    utworzono_ts, entity_id, liczba_dni, kwota, pobiera_wynagrodzenie
)
SELECT
    id, umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do,
    utworzono_ts, entity_id, liczba_dni, kwota, pobiera_wynagrodzenie
FROM nieobecnosc_zus_rsa;

DROP TABLE nieobecnosc_zus_rsa;

ALTER TABLE nieobecnosc_zus_rsa_nowa RENAME TO nieobecnosc_zus_rsa;

CREATE INDEX IF NOT EXISTS idx_nieobecnosc_zus_rsa_umowa
    ON nieobecnosc_zus_rsa (umowa_placowa_id, miesiac_naleznosci);

CREATE TRIGGER IF NOT EXISTS trg_nieobecnosc_zus_rsa_entity_id
AFTER INSERT ON nieobecnosc_zus_rsa
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE nieobecnosc_zus_rsa
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

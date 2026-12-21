-- Migracja 0275: poprawki z recenzji, paczka H02 (core). Każda część ma własny komentarz
-- o powodzie; wszystkie zmiany idą w jednej transakcji.

BEGIN;

-- 1. `liczba_dni` w `nieobecnosc_zus_rsa` przyjmuje 1 do 31. Zasiłek z ubezpieczenia chorobowego
--    (311, 312, 313, 319, 327) liczy się za każdy dzień niezdolności, także wolny od pracy
--    (art. 11 ust. 4 ustawy zasiłkowej), więc pełny miesiąc ma 31 dni. Poprzedni CHECK (1 do 30)
--    odrzucał taki wiersz surowym IntegrityError. SQLite nie zmienia CHECK przez ALTER, więc tabela
--    jest przebudowywana (ta sama procedura co w 0101). Wiersze sprzed migracji przechodzą bez zmian.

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

    -- Dni zasiłkowe (III.B p5) i kwota (III.B p6), z migracji 0091; do 31 dni z tej migracji.
    liczba_dni INTEGER CHECK (liczba_dni IS NULL OR liczba_dni BETWEEN 1 AND 31),
    kwota TEXT CHECK (kwota IS NULL OR kwota GLOB '[0-9]*'),

    -- Przełącznik wynagrodzenia płatnika (DRA V.02), z migracji 0096.
    pobiera_wynagrodzenie INTEGER NOT NULL DEFAULT 0 CHECK (pobiera_wynagrodzenie IN (0, 1)),

    -- Rodzaj opieki (312): art. 32 ust. 1 pkt 1, 2, 2a, 2b, 3 ustawy zasiłkowej.
    rodzaj_opieki TEXT CHECK (
        rodzaj_opieki IS NULL OR rodzaj_opieki IN (
            'dziecko_do_8', 'chore_dziecko_do_14', 'dziecko_niepelnosprawne_2a', 'dziecko_niepelnosprawne_2b',
            'inny_czlonek'
        )
    ),

    -- Wariant wysokości (311 i 319): art. 31 ust. 1-3 ustawy zasiłkowej.
    wariant_wniosku TEXT CHECK (wariant_wniosku IS NULL OR wariant_wniosku IN ('standard', 'art_30a')),

    -- Wyjątek z art. 34 zdanie drugie (312), z migracji 0100.
    dziecko_do_2_lat INTEGER CHECK (dziecko_do_2_lat IS NULL OR dziecko_do_2_lat IN (0, 1)),

    -- Data złożenia wniosku z art. 30a (wariant `art_30a`), z migracji 0100.
    wniosek_30a_data TEXT CHECK (wniosek_30a_data IS NULL OR date(wniosek_30a_data) IS wniosek_30a_data),

    -- Data porodu do terminu wniosku z art. 30a ust. 1 (wariant `art_30a`).
    data_porodu TEXT CHECK (data_porodu IS NULL OR date(data_porodu) IS data_porodu),

    -- Odpowiedź o zasiłek dla bezrobotnych (art. 17c ust. 6), z migracji 0102.
    pobiera_zasilek_dla_bezrobotnych INTEGER
        CHECK (pobiera_zasilek_dla_bezrobotnych IS NULL OR pobiera_zasilek_dla_bezrobotnych IN (0, 1)),

    -- Kwota zasiłku dla bezrobotnych po zaliczce na PIT, z migracji 0103.
    kwota_zasilku_bezrobotnego TEXT
        CHECK (kwota_zasilku_bezrobotnego IS NULL OR pobiera_zasilek_dla_bezrobotnych IS 1),

    -- Przyczyna z art. 11 ust. 2 przy zasiłku chorobowym (313), z migracji 0151.
    przyczyna_100 TEXT CHECK (
        przyczyna_100 IS NULL OR przyczyna_100 IN ('brak', 'ciaza', 'dawca', 'wypadek_w_drodze')
    ),

    -- Pola art. 31 ust. 3f-4a dla zasiłku macierzyńskiego, z migracji 0236.
    dni_czesci_drugiego_rodzica INTEGER
        CHECK (dni_czesci_drugiego_rodzica IS NULL OR dni_czesci_drugiego_rodzica >= 0),
    wymiar_pracy TEXT
        CHECK (wymiar_pracy IS NULL OR (wymiar_pracy <> '' AND CAST(wymiar_pracy AS REAL) >= 0)),
    nie_wykorzystano_urlopu_rodzicielskiego INTEGER
        CHECK (nie_wykorzystano_urlopu_rodzicielskiego IS NULL OR nie_wykorzystano_urlopu_rodzicielskiego IN (0, 1)),
    wyrownanie_do_100 INTEGER
        CHECK (wyrownanie_do_100 IS NULL OR wyrownanie_do_100 IN (0, 1)),

    CHECK (okres_do >= okres_od)
);

INSERT INTO nieobecnosc_zus_rsa_nowa (
    id, umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do,
    utworzono_ts, entity_id, liczba_dni, kwota, pobiera_wynagrodzenie, rodzaj_opieki,
    wariant_wniosku, dziecko_do_2_lat, wniosek_30a_data, data_porodu,
    pobiera_zasilek_dla_bezrobotnych, kwota_zasilku_bezrobotnego, przyczyna_100,
    dni_czesci_drugiego_rodzica, wymiar_pracy, nie_wykorzystano_urlopu_rodzicielskiego, wyrownanie_do_100
)
SELECT
    id, umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do,
    utworzono_ts, entity_id, liczba_dni, kwota, pobiera_wynagrodzenie, rodzaj_opieki,
    wariant_wniosku, dziecko_do_2_lat, wniosek_30a_data, data_porodu,
    pobiera_zasilek_dla_bezrobotnych, kwota_zasilku_bezrobotnego, przyczyna_100,
    dni_czesci_drugiego_rodzica, wymiar_pracy, nie_wykorzystano_urlopu_rodzicielskiego, wyrownanie_do_100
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

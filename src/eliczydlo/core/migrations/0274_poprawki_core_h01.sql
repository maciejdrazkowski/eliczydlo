-- Migracja 0274: poprawki z recenzji modułu core (paczka H01).
--
-- 1. `nieobecnosc_zus_rsa.liczba_dni` przyjmuje do 31 dni. Miesiąc kalendarzowy ma najwyżej 31 dni,
--    a zasiłek za pełny miesiąc (311, 312, 313, 319, 327) liczony jest na tyle dni. Dotychczasowy
--    CHECK (1-30) odrzucał taki zasiłek wyjątkiem sqlite3.IntegrityError. SQLite nie zmienia CHECK
--    przez ALTER, więc tabela jest przebudowywana (ta sama procedura co w migracjach 0095-0101).
--    Kolumny z migracji 0091-0101 i 0236 zostają bez zmian.
--
-- 2. Faktura VAT RR (`faktura_rr`) dostaje klasę lub jakość produktu, obowiązkowy element z art. 116
--    ust. 2 pkt 6 ustawy o VAT. Wiersze sprzed migracji mają NULL: program nie zgaduje klasy.

BEGIN;

CREATE TABLE nieobecnosc_zus_rsa_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    umowa_placowa_id INTEGER NOT NULL REFERENCES umowa_placowa (id),

    miesiac_naleznosci TEXT NOT NULL CHECK (miesiac_naleznosci GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),

    kod_swiadczenia TEXT NOT NULL CHECK (kod_swiadczenia IN ('311', '312', '313', '314', '319', '327')),

    okres_od TEXT NOT NULL CHECK (date(okres_od) IS okres_od),
    okres_do TEXT NOT NULL CHECK (date(okres_do) IS okres_do),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    -- Dni zasiłkowe (III.B p5): najwyżej 31, bo tyle dni ma najdłuższy miesiąc kalendarzowy.
    liczba_dni INTEGER CHECK (liczba_dni IS NULL OR liczba_dni BETWEEN 1 AND 31),
    kwota TEXT CHECK (kwota IS NULL OR kwota GLOB '[0-9]*'),

    pobiera_wynagrodzenie INTEGER NOT NULL DEFAULT 0 CHECK (pobiera_wynagrodzenie IN (0, 1)),

    rodzaj_opieki TEXT CHECK (
        rodzaj_opieki IS NULL OR rodzaj_opieki IN (
            'dziecko_do_8', 'chore_dziecko_do_14', 'dziecko_niepelnosprawne_2a', 'dziecko_niepelnosprawne_2b',
            'inny_czlonek'
        )
    ),

    wariant_wniosku TEXT CHECK (wariant_wniosku IS NULL OR wariant_wniosku IN ('standard', 'art_30a')),

    dziecko_do_2_lat INTEGER CHECK (dziecko_do_2_lat IS NULL OR dziecko_do_2_lat IN (0, 1)),

    wniosek_30a_data TEXT CHECK (wniosek_30a_data IS NULL OR date(wniosek_30a_data) IS wniosek_30a_data),

    data_porodu TEXT CHECK (data_porodu IS NULL OR date(data_porodu) IS data_porodu),

    pobiera_zasilek_dla_bezrobotnych INTEGER CHECK (
        pobiera_zasilek_dla_bezrobotnych IS NULL OR pobiera_zasilek_dla_bezrobotnych IN (0, 1)
    ),
    kwota_zasilku_bezrobotnego TEXT CHECK (
        kwota_zasilku_bezrobotnego IS NULL OR pobiera_zasilek_dla_bezrobotnych IS 1
    ),

    przyczyna_100 TEXT CHECK (
        przyczyna_100 IS NULL OR przyczyna_100 IN ('brak', 'ciaza', 'dawca', 'wypadek_w_drodze')
    ),

    dni_czesci_drugiego_rodzica INTEGER CHECK (
        dni_czesci_drugiego_rodzica IS NULL OR dni_czesci_drugiego_rodzica >= 0
    ),
    wymiar_pracy TEXT CHECK (wymiar_pracy IS NULL OR (wymiar_pracy <> '' AND CAST(wymiar_pracy AS REAL) >= 0)),
    nie_wykorzystano_urlopu_rodzicielskiego INTEGER CHECK (
        nie_wykorzystano_urlopu_rodzicielskiego IS NULL OR nie_wykorzystano_urlopu_rodzicielskiego IN (0, 1)
    ),
    wyrownanie_do_100 INTEGER CHECK (wyrownanie_do_100 IS NULL OR wyrownanie_do_100 IN (0, 1)),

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

ALTER TABLE faktura_rr ADD COLUMN klasa_jakosc TEXT
    CHECK (klasa_jakosc IS NULL OR length(trim(klasa_jakosc)) > 0);

COMMIT;

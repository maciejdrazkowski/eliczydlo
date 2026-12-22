-- Migracja 0267: poprawki ekwiwalentu za urlop i zasiłków na listach płac (F25).
--
-- 1. `ekwiwalent_urlopu_listy.suma_wynagrodzen` (suma 12 miesięcy) zmienia się w `podstawa_miesieczna`
--    (miesięczna podstawa z § 15-17 rozporządzenia urlopowego). Dawna suma dzielona przez współczynnik
--    dawała wynik 12 razy za wysoki. Wiersze sprzed migracji dostają NULL: nie wiadomo, czy suma była
--    liczona zgodnie z nową podstawą, więc program nie przelicza ich sam. Płatnik wpisuje je ponownie,
--    dopóki lista jest robocza. Kwota już zapisana na liście zatwierdzonej zostaje bez zmian.
-- 2. `nieobecnosc_zus_rsa.liczba_dni` do 31 dni (art. 11 ust. 4 ustawy zasiłkowej, przez art. 7 ustawy
--    wypadkowej dla kodu 314). Dotychczasowe CHECK 1-30 blokował też 31 dni dla 311, 312, 313, 319 i 327.
-- 3. `podstawa_wymiaru` w `nieobecnosc_zus_rsa` i `nieobecnosc_listy_plac`: podstawa przyjęta przy
--    powstaniu niezdolności (art. 36 ust. 1, art. 43). Kolejna nieobecność w tym samym łańcuchu dziedziczy
--    ją, zamiast liczyć nową z listy bieżącego miesiąca.
-- 4. `wyrownanie_macierzynskiego` w `nieobecnosc_zus_rsa`: jednorazowe wyrównanie do 100 % (art. 31 ust. 4),
--    osobno od kwoty miesięcznej.
--
-- SQLite nie zmienia CHECK przez ALTER, więc tabele są przebudowywane (ta sama procedura co w 0101).
-- Kolumny `nieobecnosc_zus_rsa` i ich CHECK-i zebrane z migracji 0090, 0091, 0095, 0096, 0098, 0100,
-- 0101, 0102, 0103, 0151 i 0236.

BEGIN;

CREATE TABLE ekwiwalent_urlopu_listy_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    lista_plac_id INTEGER NOT NULL REFERENCES lista_plac (id),
    umowa_placowa_id INTEGER NOT NULL REFERENCES umowa_placowa (id),

    -- Liczba dni niewykorzystanego urlopu (1–999).
    dni INTEGER NOT NULL CHECK (dni BETWEEN 1 AND 999),

    -- Miesięczna podstawa z § 15-17 rozporządzenia urlopowego, tekst dziesiętny. NULL: wpis sprzed 0267,
    -- liczony od sumy 12 miesięcy, do ponownego wpisu.
    podstawa_miesieczna TEXT CHECK (
        podstawa_miesieczna IS NULL OR (
            podstawa_miesieczna GLOB '[0-9]*.[0-9][0-9]'
            AND podstawa_miesieczna NOT GLOB '*[^0-9.]*'
            AND podstawa_miesieczna NOT GLOB '*.*.*'
        )
    ),

    -- Współczynnik z § 19 ust. 2-3 dla roku listy i wymiaru etatu, dziesięć miejsc po przecinku. Kwota jest
    -- policzona z tej samej wartości, więc wiersz odtwarza się z własnych kolumn.
    wspolczynnik TEXT NOT NULL CHECK (
        wspolczynnik GLOB '[0-9]*.[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]'
        AND wspolczynnik NOT GLOB '*[^0-9.]*'
        AND wspolczynnik NOT GLOB '*.*.*'
        AND CAST(wspolczynnik AS REAL) > 0
    ),

    kwota TEXT NOT NULL CHECK (
        kwota GLOB '[0-9]*.[0-9][0-9]'
        AND kwota NOT GLOB '*[^0-9.]*'
        AND kwota NOT GLOB '*.*.*'
    ),

    utworzono TEXT NOT NULL DEFAULT (datetime('now')),
    entity_id TEXT NOT NULL DEFAULT '',

    UNIQUE (lista_plac_id, umowa_placowa_id)
);

INSERT INTO ekwiwalent_urlopu_listy_nowa (
    id, lista_plac_id, umowa_placowa_id, dni, podstawa_miesieczna, wspolczynnik, kwota, utworzono, entity_id
)
SELECT
    id, lista_plac_id, umowa_placowa_id, dni, NULL, wspolczynnik, kwota, utworzono, entity_id
FROM ekwiwalent_urlopu_listy;

DROP TABLE ekwiwalent_urlopu_listy;

ALTER TABLE ekwiwalent_urlopu_listy_nowa RENAME TO ekwiwalent_urlopu_listy;

CREATE TRIGGER IF NOT EXISTS trg_ekwiwalent_urlopu_listy_entity_id
AFTER INSERT ON ekwiwalent_urlopu_listy
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE ekwiwalent_urlopu_listy
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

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

    -- Dni zasiłkowe (III.B p5) i kwota (III.B p6). Miesiąc kalendarzowy ma do 31 dni (art. 11 ust. 4).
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

    -- Zasiłek bezrobotny po zaliczce (art. 17c ust. 6), migracje 0102 i 0103.
    pobiera_zasilek_dla_bezrobotnych INTEGER CHECK (
        pobiera_zasilek_dla_bezrobotnych IS NULL OR pobiera_zasilek_dla_bezrobotnych IN (0, 1)
    ),
    kwota_zasilku_bezrobotnego TEXT CHECK (
        kwota_zasilku_bezrobotnego IS NULL OR pobiera_zasilek_dla_bezrobotnych IS 1
    ),

    -- Przyczyna z art. 11 ust. 2 (313), migracja 0151.
    przyczyna_100 TEXT CHECK (przyczyna_100 IS NULL OR przyczyna_100 IN ('brak', 'ciaza', 'dawca', 'wypadek_w_drodze')),

    -- Pola art. 31 ust. 3f-4a, migracja 0236.
    dni_czesci_drugiego_rodzica INTEGER CHECK (dni_czesci_drugiego_rodzica IS NULL OR dni_czesci_drugiego_rodzica >= 0),
    wymiar_pracy TEXT CHECK (wymiar_pracy IS NULL OR (wymiar_pracy <> '' AND CAST(wymiar_pracy AS REAL) >= 0)),
    nie_wykorzystano_urlopu_rodzicielskiego INTEGER CHECK (
        nie_wykorzystano_urlopu_rodzicielskiego IS NULL OR nie_wykorzystano_urlopu_rodzicielskiego IN (0, 1)
    ),
    wyrownanie_do_100 INTEGER CHECK (wyrownanie_do_100 IS NULL OR wyrownanie_do_100 IN (0, 1)),

    -- Podstawa wymiaru przyjęta przy powstaniu niezdolności (art. 36 ust. 1 i art. 43), tekst dziesiętny.
    podstawa_wymiaru TEXT CHECK (
        podstawa_wymiaru IS NULL OR podstawa_wymiaru GLOB '[0-9]*.[0-9][0-9]'
    ),

    -- Jednorazowe wyrównanie do 100 % (art. 31 ust. 4), tekst dziesiętny. Osobno od kwoty miesięcznej.
    wyrownanie_macierzynskiego TEXT CHECK (
        wyrownanie_macierzynskiego IS NULL OR wyrownanie_macierzynskiego GLOB '[0-9]*.[0-9][0-9]'
    ),

    CHECK (okres_do >= okres_od)
);

INSERT INTO nieobecnosc_zus_rsa_nowa (
    id, umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do,
    utworzono_ts, entity_id, liczba_dni, kwota, pobiera_wynagrodzenie, rodzaj_opieki,
    wariant_wniosku, dziecko_do_2_lat, wniosek_30a_data, data_porodu,
    pobiera_zasilek_dla_bezrobotnych, kwota_zasilku_bezrobotnego, przyczyna_100,
    dni_czesci_drugiego_rodzica, wymiar_pracy, nie_wykorzystano_urlopu_rodzicielskiego, wyrownanie_do_100,
    podstawa_wymiaru, wyrownanie_macierzynskiego
)
SELECT
    id, umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do,
    utworzono_ts, entity_id, liczba_dni, kwota, pobiera_wynagrodzenie, rodzaj_opieki,
    wariant_wniosku, dziecko_do_2_lat, wniosek_30a_data, data_porodu,
    pobiera_zasilek_dla_bezrobotnych, kwota_zasilku_bezrobotnego, przyczyna_100,
    dni_czesci_drugiego_rodzica, wymiar_pracy, nie_wykorzystano_urlopu_rodzicielskiego, wyrownanie_do_100,
    NULL, NULL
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

-- Wiersze sprzed 0267 nie mają zapisanej podstawy: łańcuch od nich program odmawia, zamiast zgadywać.
ALTER TABLE nieobecnosc_listy_plac ADD COLUMN podstawa_wymiaru TEXT
    CHECK (podstawa_wymiaru IS NULL OR podstawa_wymiaru GLOB '[0-9]*.[0-9][0-9]');

-- Część zwolnienia z pkt 148 i 152–154, która przypada na zasiłek macierzyński (nie na wynagrodzenie). Wchodzi do
-- `zwolniony_art21` i `zwolniony_152_154` (limit roczny), a PIT-11 wykazuje ją w P_113 i P_117, nie w P_110 i P_115.
-- NULL oznacza, że wpis sprzed tej migracji nie ma podziału, który wynika z jego kwot (patrz UPDATE niżej). Program
-- tego nie zgaduje, a PIT-11 wymienia takie pozycje i odmawia.
ALTER TABLE pozycja_listy_plac ADD COLUMN zwolniony_zasilek_148 TEXT
    CHECK (zwolniony_zasilek_148 IS NULL OR zwolniony_zasilek_148 GLOB '[0-9]*');
ALTER TABLE pozycja_listy_plac ADD COLUMN zwolniony_zasilek_152_154 TEXT
    CHECK (zwolniony_zasilek_152_154 IS NULL OR zwolniony_zasilek_152_154 GLOB '[0-9]*');

-- Podział wynika z kwot wpisu, bo program liczy zwolnienie w tej kolejności (place/obliczenia.py, `zwolniony_z_zasilku`):
-- najpierw wynagrodzenie, potem PPK, reszta limitu na zasiłek macierzyński. W groszach:
--   pkt 148 zasiłkowy   = max(0, zwolniony_art21 - (brutto + PPK))
--   pkt 152-154 zasiłk. = max(0, zwolniony_152_154 - max(0, brutto + PPK - zwolniony_art21))
-- Podział przyjmuje się, gdy jego suma mieści się w kwotach zasiłku macierzyńskiego z kwotą na liście tej umowy za
-- ten miesiąc (311, 319, 327). Zero wychodzi z kwot, gdy zwolnienie mieści się w wynagrodzeniu i PPK. Gdy suma
-- przekracza zasiłek albo zasiłku z kwotą brak, wiersz zostaje NULL.
WITH wyliczenie AS (
    SELECT p.id AS pozycja_id,
           CAST(ROUND(CAST(p.zwolniony_art21 AS REAL) * 100) AS INTEGER) AS zw148,
           CAST(ROUND(CAST(p.zwolniony_152_154 AS REAL) * 100) AS INTEGER) AS zw152,
           CAST(ROUND(CAST(p.brutto AS REAL) * 100) AS INTEGER)
             + CAST(ROUND(CAST(p.ppk_przychod AS REAL) * 100) AS INTEGER) AS przychod,
           (SELECT COALESCE(SUM(CAST(ROUND(CAST(z.kwota AS REAL) * 100) AS INTEGER)), 0)
              FROM nieobecnosc_zus_rsa AS z
             WHERE z.umowa_placowa_id = p.umowa_placowa_id
               AND z.miesiac_naleznosci = l.miesiac_naleznosci
               AND z.kod_swiadczenia IN ('311', '319', '327')
               AND z.kwota IS NOT NULL) AS macierzynski
      FROM pozycja_listy_plac AS p
      JOIN lista_plac AS l ON l.id = p.lista_plac_id
),
podzial AS (
    SELECT pozycja_id,
           MAX(0, zw148 - przychod) AS z148,
           MAX(0, zw152 - MAX(0, przychod - zw148)) AS z152,
           macierzynski
      FROM wyliczenie
)
UPDATE pozycja_listy_plac
   SET zwolniony_zasilek_148 = (
           SELECT printf('%d.%02d', z148 / 100, z148 % 100) FROM podzial WHERE pozycja_id = pozycja_listy_plac.id),
       zwolniony_zasilek_152_154 = (
           SELECT printf('%d.%02d', z152 / 100, z152 % 100) FROM podzial WHERE pozycja_id = pozycja_listy_plac.id)
 WHERE id IN (SELECT pozycja_id FROM podzial WHERE z148 + z152 <= macierzynski);

COMMIT;

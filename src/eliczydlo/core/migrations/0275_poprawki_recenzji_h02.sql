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

-- 2. `faktura_import.nabywca_nip` może być pusty. Parser FA(3) zwraca brak NIP-u dla nabywcy bez
--    identyfikatora (BrakID, KodUE z NrVatUE, NrID), a program sam wystawia takie faktury. Poprzedni
--    NOT NULL odrzucał całą partię importu. Strażą duplikatów jest indeks po (numer, nabywca_nip
--    z pustym napisem zamiast NULL), bo SQLite w UNIQUE traktuje dwa NULL jako różne wartości.
--    Tabela jest przebudowywana, bo NOT NULL nie da się zdjąć przez ALTER.

CREATE TABLE faktura_import_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    numer TEXT NOT NULL,
    nabywca_nip TEXT,
    rok INTEGER NOT NULL,
    data_wystawienia TEXT NOT NULL,
    data_sprzedazy TEXT,
    sprzedawca_nip TEXT NOT NULL,
    nabywca_nazwa TEXT NOT NULL,
    nabywca_adres TEXT,
    netto TEXT NOT NULL,
    vat TEXT NOT NULL,
    brutto TEXT NOT NULL,
    waluta TEXT NOT NULL DEFAULT 'PLN',
    termin_platnosci TEXT,
    sciezka_xml TEXT NOT NULL,
    plik_sha256 TEXT NOT NULL,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

INSERT INTO faktura_import_nowa (
    id, numer, nabywca_nip, rok, data_wystawienia, data_sprzedazy, sprzedawca_nip,
    nabywca_nazwa, nabywca_adres, netto, vat, brutto, waluta, termin_platnosci,
    sciezka_xml, plik_sha256, utworzono_ts, entity_id
)
SELECT
    id, numer, nabywca_nip, rok, data_wystawienia, data_sprzedazy, sprzedawca_nip,
    nabywca_nazwa, nabywca_adres, netto, vat, brutto, waluta, termin_platnosci,
    sciezka_xml, plik_sha256, utworzono_ts, entity_id
    FROM faktura_import;

DROP TABLE faktura_import;

ALTER TABLE faktura_import_nowa RENAME TO faktura_import;

CREATE UNIQUE INDEX ux_faktura_import_numer_nabywca
    ON faktura_import (numer, COALESCE(nabywca_nip, ''));

CREATE INDEX idx_faktura_import_rok ON faktura_import (rok);

CREATE TRIGGER trg_faktura_import_entity_id
AFTER INSERT ON faktura_import
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE faktura_import
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
    END;

-- 3. To samo dziecko w zeznaniu PIT-36 nie może wystąpić dwa razy w roku: P_48 liczy wiersze, więc
--    powtórka podwajała ulgę. Indeks unikalny nie jest tu rozwiązaniem: wiersze powtórzone sprzed
--    migracji wywróciłyby otwarcie bazy, a każdy klient wtedy nie startuje. Dlatego:
--    - wpisy identyczne co do wszystkich danych scala się do jednego (zostaje najniższy id), ślad
--      idzie do `dziennik_zdarzen`;
--    - wpisy różniące się zostają, a `podatki.pit36_ulgi.ulga_na_dzieci` odmawia przy zeznaniu,
--      podając numery wpisów do usunięcia.

CREATE TEMP TABLE powtorki_dziecka_0275 AS
SELECT id,
       MIN(id) OVER (
           PARTITION BY rok, imie, nazwisko, data_urodzenia, pesel, miesiace, odlicza
       ) AS zostaje
  FROM zeznanie_pit36_dziecko;

INSERT INTO dziennik_zdarzen (operacja, encja, encja_id, dane_przed, dane_po, source)
SELECT 'zeznanie_pit36.dziecko.scalenie_powtorki', 'zeznanie_pit36_dziecko', zostaje,
       json_object('usuniete_id', json_group_array(id)),
       json_object('zachowany_id', zostaje),
       'migracja-0275'
  FROM powtorki_dziecka_0275
 WHERE id <> zostaje
 GROUP BY zostaje;

DELETE FROM zeznanie_pit36_dziecko
 WHERE id IN (SELECT id FROM powtorki_dziecka_0275 WHERE id <> zostaje);

DROP TABLE powtorki_dziecka_0275;

-- 4. Małżonek w zeznaniu PIT-36 może mieć PESEL zamiast NIP-u (XSD: wybór NIP albo PESEL). Kolumna
--    `malzonek_nip` staje się `malzonek_identyfikator`, a rodzaj zapisuje się obok. Rodzaj wynika z długości
--    numeru, bo stary zapis przyjmował PESEL wpisany w pole NIP: 10 cyfr to NIP, 11 cyfr to PESEL. Numer o innej
--    długości zostaje bez rodzaju, a `podatki.pit36_dane.wczytaj` odmawia zamiast zgadywać.

ALTER TABLE zeznanie_pit36_dane RENAME COLUMN malzonek_nip TO malzonek_identyfikator;

ALTER TABLE zeznanie_pit36_dane ADD COLUMN malzonek_rodzaj_identyfikatora TEXT
    CHECK (malzonek_rodzaj_identyfikatora IS NULL OR malzonek_rodzaj_identyfikatora IN ('nip', 'pesel'));

UPDATE zeznanie_pit36_dane
   SET malzonek_rodzaj_identyfikatora = CASE length(malzonek_identyfikator)
           WHEN 10 THEN 'nip'
           WHEN 11 THEN 'pesel'
       END
 WHERE malzonek_identyfikator IS NOT NULL;

-- 5. Dokument WEW nie da się poprawić: błędny wpis zostawał w rejestrze i w JPK na stałe. `anulowany_powod`
--    wypełnia się przy anulowaniu. Wiersz zostaje z numerem (numer się nie zwalnia), a JPK i suma prezentów
--    w ewidencji go pomijają. Poprawny dokument wystawia się od nowa. Wiersze sprzed migracji mają NULL.

ALTER TABLE rejestr_vat_wewnetrzny ADD COLUMN anulowany_powod TEXT
    CHECK (anulowany_powod IS NULL OR length(trim(anulowany_powod)) > 0);

COMMIT;

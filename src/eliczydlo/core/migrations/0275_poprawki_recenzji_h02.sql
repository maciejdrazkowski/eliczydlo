-- Migracja 0275: poprawki z recenzji, paczka H02 (core). Każda część ma własny komentarz
-- o powodzie; wszystkie zmiany idą w jednej transakcji.

BEGIN;

-- 1. To samo dziecko w zeznaniu PIT-36 nie może wystąpić dwa razy w roku: P_48 liczy wiersze, więc
--    powtórka podwajała ulgę. Indeks unikalny nie jest tu rozwiązaniem: wiersze powtórzone sprzed
--    migracji wywróciłyby otwarcie bazy, a każdy klient wtedy nie startuje. Dlatego:
--    - wpisy identyczne co do wszystkich danych scala się do jednego (zostaje najniższy id), ślad
--      idzie do `dziennik_zdarzen`;
--    - wpisy różniące się zostają, a `podatki.pit36_ulgi.ulga_na_dzieci` odmawia przy zeznaniu,
--      podając numery wpisów do usunięcia.

CREATE TEMP TABLE powtorki_dziecka_0275 AS
SELECT id,
       MIN(id) OVER (
           PARTITION BY rok, imie, nazwisko, data_urodzenia, pesel, miesiace, odlicza,
                        samotnie_wychowuje, ma_orzeczenie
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

-- 2. Małżonek w zeznaniu PIT-36 może mieć PESEL zamiast NIP-u (XSD: wybór NIP albo PESEL). Kolumna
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

-- 3. Dokument WEW nie da się poprawić: błędny wpis zostawał w rejestrze i w JPK na stałe. `anulowany_powod`
--    wypełnia się przy anulowaniu. Wiersz zostaje z numerem (numer się nie zwalnia), a JPK i suma prezentów
--    w ewidencji go pomijają. Poprawny dokument wystawia się od nowa. Wiersze sprzed migracji mają NULL.

ALTER TABLE rejestr_vat_wewnetrzny ADD COLUMN anulowany_powod TEXT
    CHECK (anulowany_powod IS NULL OR length(trim(anulowany_powod)) > 0);

COMMIT;

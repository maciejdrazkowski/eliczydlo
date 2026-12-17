-- Podstawa z etatu zleceniobiorcy w zbiegu żyje w kartotece podstaw (0221), tak jak
-- podstawa osoby prowadzącej działalność. Pozycja listy płac miała własną kopię tej
-- samej danej, więc dwa źródła mogły się rozjechać. Kopia znika.
--
-- Wartości z pozycji przechodzą do kartoteki jako okna jednego miesiąca, dla tej samej
-- osoby (`umowa_placowa.ubezpieczony_id`) i miesiąca listy. Miesiąc, który kartoteka
-- już pokrywa, zostaje jak jest: kartoteka jest źródłem. Miesiąc z kilkoma różnymi
-- kwotami z pozycji nie dostaje okna, bo nie wiadomo, która była właściwa.
-- Pozycje już zapisane nie zmieniają się: składki są w nich policzone i zapisane.

WITH zbieg AS (
    SELECT u.ubezpieczony_id AS ubezpieczony_id,
           l.miesiac_naleznosci AS miesiac,
           p.podstawa_etatu AS kwota
      FROM pozycja_listy_plac AS p
      JOIN lista_plac AS l ON l.id = p.lista_plac_id
      JOIN umowa_placowa AS u ON u.id = p.umowa_placowa_id
     WHERE p.podstawa_etatu IS NOT NULL
),
jednoznaczne AS (
    SELECT ubezpieczony_id, miesiac, MIN(kwota) AS kwota
      FROM zbieg
     GROUP BY ubezpieczony_id, miesiac
    HAVING COUNT(DISTINCT kwota) = 1
)
INSERT INTO podstawa_etatu (ubezpieczony_id, miesiac_od, miesiac_do, kwota)
SELECT j.ubezpieczony_id, j.miesiac, j.miesiac, j.kwota
  FROM jednoznaczne AS j
 WHERE NOT EXISTS (
    SELECT 1
      FROM podstawa_etatu AS e
     WHERE e.ubezpieczony_id = j.ubezpieczony_id
       AND j.miesiac >= e.miesiac_od
       AND j.miesiac <= COALESCE(e.miesiac_do, '9999-12')
 )
 ORDER BY j.ubezpieczony_id, j.miesiac;

ALTER TABLE pozycja_listy_plac DROP COLUMN podstawa_etatu;

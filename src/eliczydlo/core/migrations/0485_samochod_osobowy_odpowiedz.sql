-- Migracja 0485: odpowiedź, czy składnik KŚT 745 jest samochodem osobowym (art. 23 ust. 1 pkt 4 ustawy o PIT).
--
-- Kolumna `samochod_osobowy`: NULL = nie zapytano, 0 = nieosobowy, 1 = osobowy. Osobna kolumna, a nie CHECK na
-- `kategoria_samochodu`: NULL w kategorii znaczył „nieosobowy”, więc stary samochód elektryczny ponad limitem szedł
-- do kosztów w całości bez pytania. Ta kolumna tego nie zgaduje.
--
-- Wypełnienie wstecz tylko z tego, co wynika na pewno:
--   * kategoria wpisana albo KŚT 741 (samochód osobowy z samego symbolu): 1;
--   * KŚT 745 bez kategorii: NULL. Klucz `kategoria_samochodu` w dzienniku przyjęcia istnieje od wcześniejszej wersji,
--     kiedy pytania o samochód osobowy jeszcze nie było, więc wartość null w nim znaczy także „nie zapytano”. Odpowiedź
--     „nieosobowy” dopisuje się dopiero przy uzupełnieniu, a z dziennika tego nie wyczytać.

ALTER TABLE srodek_trwaly ADD COLUMN samochod_osobowy INTEGER
    CHECK (samochod_osobowy IS NULL OR samochod_osobowy IN (0, 1));

UPDATE srodek_trwaly
   SET samochod_osobowy = 1
 WHERE kategoria_samochodu IS NOT NULL
    OR substr(trim(kst), 1, 3) = '741';

-- Migracja 0485: odpowiedź, czy składnik KŚT 745 jest samochodem osobowym (art. 23 ust. 1 pkt 4 ustawy o PIT).
--
-- Kolumna `samochod_osobowy`: NULL = nie zapytano, 0 = nieosobowy, 1 = osobowy. Osobna kolumna, a nie CHECK na
-- `kategoria_samochodu`: NULL w kategorii znaczył „nieosobowy”, więc stary samochód elektryczny ponad limitem szedł
-- do kosztów w całości bez pytania. Ta kolumna tego nie zgaduje.
--
-- Wypełnienie wstecz tylko z tego, co wynika na pewno:
--   * kategoria wpisana albo KŚT 741 (samochód osobowy z samego symbolu): 1;
--   * KŚT 745 bez kategorii, a przyjęcie zapisało w dzienniku klucz `kategoria_samochodu` (z wartością null):
--     to odpowiedź „nieosobowy”, bo tak przyjęcie zapisywało tę odpowiedź;
--   * KŚT 745 bez kategorii i bez tego klucza w dzienniku: NULL, czyli nie zapytano.
-- Dziennik sprzed tego przyjęcia nie ma klucza `kategoria_samochodu`, więc takiego wiersza nie zgadujemy.

ALTER TABLE srodek_trwaly ADD COLUMN samochod_osobowy INTEGER
    CHECK (samochod_osobowy IS NULL OR samochod_osobowy IN (0, 1));

UPDATE srodek_trwaly
   SET samochod_osobowy = 1
 WHERE kategoria_samochodu IS NOT NULL
    OR substr(trim(kst), 1, 3) = '741';

UPDATE srodek_trwaly
   SET samochod_osobowy = 0
 WHERE substr(trim(kst), 1, 3) = '745'
   AND kategoria_samochodu IS NULL
   AND EXISTS (
       SELECT 1 FROM dziennik_zdarzen d
        WHERE d.operacja = 'przyjecie_srodka_trwalego'
          AND d.encja = 'srodek_trwaly'
          AND d.encja_id = srodek_trwaly.id
          AND json_type(d.dane_po, '$.kategoria_samochodu') = 'null'
   );

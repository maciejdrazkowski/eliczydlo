-- Ryczałt 12 % zlecenia i dzieła (art. 30 ust. 1 pkt 5a ustawy o PIT) zapisany przy pozycji w chwili policzenia
-- listy. Dotąd każdy odczyt sprawdzał go w bieżącej kartotece, więc umowa o pracę dopisana później przenosiła
-- pobrany podatek z PIT-8AR do PIT-4R.
ALTER TABLE pozycja_listy_plac ADD COLUMN ryczalt_zlecenia INTEGER NOT NULL DEFAULT 0
    CHECK (ryczalt_zlecenia IN (0, 1));

-- Pozycje sprzed tej migracji dostają wartość z tego samego warunku, którym program je czytał: zaliczka rezydenta,
-- zlecenie albo dzieło, należność dodatnia i nie większa niż 200 zł, bez umowy o pracę tej osoby obowiązującej
-- w miesiącu należności. Próg z art. 30 ust. 1 pkt 5a (obowiązuje od 2022 r.) jest tu wpisany, bo migracja nie
-- czyta rejestru reguł. Późniejsza zmiana progu dotyczy już tylko nowo liczonych pozycji.
UPDATE pozycja_listy_plac SET ryczalt_zlecenia = 1
WHERE podstawa_zaliczki = 'rezydent'
  AND CAST(brutto AS REAL) > 0
  AND CAST(brutto AS REAL) <= 200
  AND umowa_placowa_id IN (
      SELECT id FROM umowa_placowa WHERE rodzaj IN ('umowa_zlecenia', 'umowa_o_dzielo')
  )
  AND NOT EXISTS (
      SELECT 1
      FROM lista_plac AS l
      JOIN umowa_placowa AS o ON o.ubezpieczony_id = (
          SELECT u.ubezpieczony_id FROM umowa_placowa AS u WHERE u.id = pozycja_listy_plac.umowa_placowa_id
      )
      WHERE l.id = pozycja_listy_plac.lista_plac_id
        AND o.rodzaj = 'umowa_o_prace'
        AND o.obowiazuje_od <= date(l.miesiac_naleznosci || '-01', '+1 month', '-1 day')
        AND (o.obowiazuje_do IS NULL OR o.obowiazuje_do >= l.miesiac_naleznosci || '-01')
  );

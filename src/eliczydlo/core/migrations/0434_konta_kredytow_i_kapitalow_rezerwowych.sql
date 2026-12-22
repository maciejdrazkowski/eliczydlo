-- Konta 138 „Kredyty i pożyczki krótkoterminowe” i 802 „Pozostałe kapitały rezerwowe”.
--
-- Wzorcowy plan kont (`ksiegi/plan_kont_wzorcowy.csv`) dostał je po tym, jak księgi spółek
-- zostały już zasiane. Zasiew wpisuje plan tylko na pustej bazie (`zasiej_plan_kont`), więc
-- istniejąca księga ich nie dostała: kredyt krótkoterminowy szedł na 139 i bilans pokazywał
-- go w zobowiązaniach długoterminowych, a rezerwowy kapitał nie miał gdzie wejść.
--
-- Migracja dopisuje oba konta do planów, które już istnieją, wzorem 0092, i nie zmienia
-- żadnego innego wiersza. Konto, które już jest w planie (dodane ręcznie albo z nowego
-- zasiewu), zostaje bez zmian: pomijamy je po numerze, bo `konto.numer` jest unikalny.
-- Pusty plan (świeża księga, przed zasiewem) zostaje bez zmian, bo zasiew wpisze konta z pliku.
INSERT INTO konto (numer, nazwa, zespol, rodzaj, typ_salda, numer_nadrzedny, znacznik_jpk_kr, obowiazuje_od)
SELECT '138', 'Kredyty i pożyczki krótkoterminowe', 1, 'bilansowe', 'Ma', NULL, NULL, m.od
  FROM (SELECT MIN(obowiazuje_od) AS od FROM konto) AS m
 WHERE m.od IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM konto WHERE numer = '138');

INSERT INTO konto (numer, nazwa, zespol, rodzaj, typ_salda, numer_nadrzedny, znacznik_jpk_kr, obowiazuje_od)
SELECT '802', 'Pozostałe kapitały rezerwowe', 8, 'bilansowe', 'Ma', NULL, NULL, m.od
  FROM (SELECT MIN(obowiazuje_od) AS od FROM konto) AS m
 WHERE m.od IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM konto WHERE numer = '802');

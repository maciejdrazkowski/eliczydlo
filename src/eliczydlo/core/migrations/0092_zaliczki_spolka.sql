-- Konto zaliczek otrzymanych od odbiorców (201) dla spółki.
--
-- Zaliczka to zobowiązanie wobec odbiorcy do czasu dostawy, nie przychód: przychód
-- to wzrost kapitału własnego (art. 3 ust. 1 pkt 30 ustawy o rachunkowości).
-- Plan wzorcowy dostaje to konto w `ksiegi/plan_kont_wzorcowy.csv`. Ta migracja
-- dopisuje je tylko do planów, które już istnieją, i nie zmienia żadnego innego
-- wiersza. Pusty plan (świeża księga, przed zasiewem) zostaje bez zmian, bo
-- zasiew wpisze konto z pliku.
INSERT INTO konto (numer, nazwa, zespol, rodzaj, typ_salda, numer_nadrzedny, znacznik_jpk_kr, obowiazuje_od)
SELECT '201', 'Zaliczki otrzymane od odbiorców', 2, 'bilansowe', 'Ma', NULL, NULL, m.od
  FROM (SELECT MIN(obowiazuje_od) AS od FROM konto) AS m
 WHERE m.od IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM konto WHERE numer = '201');

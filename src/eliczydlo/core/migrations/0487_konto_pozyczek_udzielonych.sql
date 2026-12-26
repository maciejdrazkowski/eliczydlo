-- Konto 250 „Pożyczki udzielone krótkoterminowe”.
--
-- Plan wzorcowy miał dla pożyczek udzielonych tylko 030 (długoterminowe aktywa finansowe). Pożyczka ze spłatą
-- w ciągu 12 miesięcy szła więc na konto rozrachunków (należności, B.II) albo na konto wskazane jak 100, a wtedy
-- bilans pokazywał ją w środkach pieniężnych (B.III.A.1). Zał. nr 5 do ustawy o rachunkowości ma dla niej B.III.A.
--
-- Migracja dopisuje konto do planów, które już istnieją, wzorem 0434, i nie zmienia żadnego innego wiersza.
-- Konto 250 dodane wcześniej przez jednostkę zostaje bez zmian. Pusty plan zostaje pusty: konto wpisze zasiew.
INSERT INTO konto (numer, nazwa, zespol, rodzaj, typ_salda, numer_nadrzedny, znacznik_jpk_kr, obowiazuje_od)
SELECT '250', 'Pożyczki udzielone krótkoterminowe', 2, 'bilansowe', 'Wn', NULL, NULL, m.od
  FROM (SELECT MIN(obowiazuje_od) AS od FROM konto) AS m
 WHERE m.od IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM konto WHERE numer = '250');

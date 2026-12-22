-- Konta 821 i 246 dla pozycji sprawozdania, których plan nie miał:
--   821 „Odpisy z zysku netto w ciągu roku obrotowego” (pasywa A.VII, wielkość ujemna),
--   246 „Należne wpłaty na kapitał (fundusz) podstawowy” (aktywa C).
-- Zaliczka na dywidendę w ciągu roku nie może iść na 820: 820 jest w A.V razem z wynikiem
-- roku poprzedniego. Należnej wpłaty nie da się odróżnić od innego salda Wn na 245 (rozrachunki
-- ze wspólnikami), więc ma własne konto. Plan wzorcowy dostaje te konta w
-- `ksiegi/plan_kont_wzorcowy.csv`; ta migracja dopisuje je tylko do planów, które już istnieją,
-- jak 0092, i nie zmienia żadnego innego wiersza. Pusty plan zostaje bez zmian, bo zasiew wpisze konta z pliku.
INSERT INTO konto (numer, nazwa, zespol, rodzaj, typ_salda, numer_nadrzedny, znacznik_jpk_kr, obowiazuje_od)
SELECT '821', 'Odpisy z zysku netto w ciągu roku obrotowego', 8, 'bilansowe', 'dwustronne', NULL, NULL, m.od
  FROM (SELECT MIN(obowiazuje_od) AS od FROM konto) AS m
 WHERE m.od IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM konto WHERE numer = '821');

INSERT INTO konto (numer, nazwa, zespol, rodzaj, typ_salda, numer_nadrzedny, znacznik_jpk_kr, obowiazuje_od)
SELECT '246', 'Należne wpłaty na kapitał (fundusz) podstawowy', 2, 'bilansowe', 'Wn', NULL, NULL, m.od
  FROM (SELECT MIN(obowiazuje_od) AS od FROM konto) AS m
 WHERE m.od IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM konto WHERE numer = '246');

-- Konto własne, które jednostka zakłada pod numerem wzorcowym (np. 246 „Pożyczki dla pracowników”), wskazane
-- jako to samo konto wzorcowe („jak 246”). `sprawozdanie_jak` nie przyjmuje własnego numeru (CHECK z migracji
-- 0295), więc wskazanie niesie ten znacznik: konto idzie do swojej pozycji po numerze. 0 to brak znacznika.
ALTER TABLE konto ADD COLUMN sprawozdanie_wzorcowe INTEGER NOT NULL DEFAULT 0
    CHECK (sprawozdanie_wzorcowe IN (0, 1));

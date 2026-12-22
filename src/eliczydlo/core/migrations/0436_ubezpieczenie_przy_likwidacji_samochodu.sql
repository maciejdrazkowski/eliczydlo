-- Migracja 0436: odpowiedź o ubezpieczeniu dobrowolnym przy likwidacji samochodu, art. 23 ust. 1 pkt 48 ustawy
-- o PIT (art. 16 ust. 1 pkt 50 ustawy o CIT).
--
-- Strata z utraty lub likwidacji samochodu nie jest kosztem, jeśli samochód nie był objęty ubezpieczeniem
-- dobrowolnym. Odpowiedź dotyczy chwili zbycia, więc zapisuje się przy składniku, obok danych zbycia.
-- NULL: zbycie bez tego pytania (nie samochód, nie likwidacja) albo zbycie sprzed tej migracji. Odpowiedzi
-- za te zbycia program nie zgaduje, a zaksięgowany koszt się nie zmienia. Istniejące wiersze zostają bez zmian.

ALTER TABLE srodek_trwaly ADD COLUMN ubezpieczony_przy_zbyciu INTEGER
    CHECK (ubezpieczony_przy_zbyciu IS NULL OR ubezpieczony_przy_zbyciu IN (0, 1));

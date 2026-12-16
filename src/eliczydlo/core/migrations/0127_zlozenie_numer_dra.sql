-- Numer deklaracji ZUS DRA z pliku KEDU (I.p2.p1, zakres EWD 2.27): 01 to deklaracja pierwotna,
-- 02 i kolejne to korekty (art. 47 ust. 3 ustawy o systemie ubezpieczeń społecznych). Rejestr
-- trzyma numer złożonego pliku, żeby kolejna korekta dostała numer o jeden wyższy.
--
-- NULL zostaje przy wpisach bez pliku (wpis ręczny bez numeru) i przy wszystkich innych
-- kanałach niż ZUS DRA; numer taki liczy się jako deklaracja pierwotna.
ALTER TABLE zlozenie
    ADD COLUMN numer_dokumentu INTEGER
    CHECK (numer_dokumentu IS NULL OR numer_dokumentu BETWEEN 1 AND 99);

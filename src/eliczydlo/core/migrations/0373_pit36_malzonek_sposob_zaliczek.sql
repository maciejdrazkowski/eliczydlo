-- Sposób wpłacania zaliczek małżonka we wspólnym rozliczeniu PIT-36 (art. 44 ust. 3g i 6b ustawy o PIT).
-- Wybór idzie do pozycji wzoru: 'kwartalne' to P_53 (małżonek wybrał kwartalny), 'uproszczone' to P_55
-- (małżonek wybrał uproszczony), 'miesieczne' nie ma pozycji. Te same nazwy co w profilu podatnika
-- (migracja 0137), bo `podatki.zaliczki_sposob` zna tylko te trzy.
-- NULL to brak wpisu: wspólne rozliczenie wtedy odmawia, a program nie zgaduje formy zaliczek małżonka.
-- Brak NOT NULL i DEFAULT jest celowy, tak jak w 0137. Istniejące wiersze dostają NULL i żadnej wartości nie dostają.
ALTER TABLE zeznanie_pit36_dane ADD COLUMN malzonek_sposob_zaliczek TEXT
    CHECK (malzonek_sposob_zaliczek IS NULL OR malzonek_sposob_zaliczek IN ('miesieczne', 'kwartalne', 'uproszczone'));

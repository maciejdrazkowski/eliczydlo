-- Decyzja o zakupie sprzed utraty zwolnienia ma dwa wyniki: „związany ze sprzedażą” (VAT wchodzi do P_48
-- miesiąca utraty) i „nie odliczam” (VAT zostaje poza P_48). Dotychczasowe wiersze powstały tylko przy decyzji
-- pozytywnej, więc DEFAULT 1 zachowuje ich znaczenie bez zmiany danych. Data decyzji jest w obu przypadkach.
ALTER TABLE zakup_zwiazany_ze_sprzedaza ADD COLUMN zwiazany INTEGER NOT NULL DEFAULT 1 CHECK (zwiazany IN (0,1));

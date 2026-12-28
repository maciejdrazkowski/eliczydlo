-- Odpisy amortyzacyjne z lat sprzed prowadzenia KPiR w programie. `odpisy_przed_programem` to ich suma, a
-- `odpisy_przed_programem_do` to ostatni miesiąc (RRRR-MM), który ta suma obejmuje. Oba pola są ustawiane razem albo
-- wcale (NULL, NULL): to sprawdza kod przy zapisie. Raty do tego miesiąca nie wchodzą do planu, a zbycie składnika
-- bez tych pól, gdy zostały raty z lat bez remanentu, odmawia.
ALTER TABLE srodek_trwaly ADD COLUMN odpisy_przed_programem TEXT;
ALTER TABLE srodek_trwaly ADD COLUMN odpisy_przed_programem_do TEXT;

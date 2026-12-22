-- Kwota należności określona w umowie zlecenia albo dzieła (art. 30 ust. 1 pkt 5a ustawy o PIT) albo odpowiedź,
-- że w umowie nie jest określona. Oba puste to brak odpowiedzi: wiersze sprzed tej migracji. Ryczałt 12 % nie
-- wybiera wtedy stawki za program; lista odmawia z komunikatem, co uzupełnić.
ALTER TABLE umowa_placowa ADD COLUMN naleznosc_umowy TEXT CHECK (naleznosc_umowy IS NULL OR CAST(naleznosc_umowy AS REAL) > 0);
ALTER TABLE umowa_placowa ADD COLUMN naleznosc_nieokreslona INTEGER NOT NULL DEFAULT 0 CHECK (naleznosc_nieokreslona IN (0, 1));

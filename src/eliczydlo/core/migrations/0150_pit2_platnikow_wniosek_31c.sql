-- Migracja 0150: oświadczenie PIT-2 dla wielu płatników i wniosek o niepobieranie zaliczek.
--
-- POWÓD:
-- - art. 31b ust. 2–3 ustawy o PIT: podatnik może złożyć oświadczenie najwyżej trzem płatnikom,
--   a pomniejszenie u płatnika to 1/12 (jeden płatnik), 1/24 (dwóch) albo 1/36 (trzech)
--   kwoty zmniejszającej. Kolumna `pit2` mówi, czy oświadczenie jest, a ta kolumna, ilu
--   płatników obejmuje.
-- - art. 31c ust. 1–3: wniosek o niepobieranie zaliczek w roku, dopóki dochód u tego płatnika
--   nie przekroczy 30 000 zł; wtedy zaliczki liczy się bez pomniejszenia z art. 31b.
-- Stare umowy dostają 1 płatnika i brak wniosku, czyli dotychczasowe liczenie.

BEGIN;

ALTER TABLE umowa_placowa ADD COLUMN pit2_platnikow INTEGER NOT NULL DEFAULT 1
    CHECK (pit2_platnikow IN (1, 2, 3));

ALTER TABLE umowa_placowa ADD COLUMN wniosek_31c INTEGER NOT NULL DEFAULT 0
    CHECK (wniosek_31c IN (0, 1));

COMMIT;

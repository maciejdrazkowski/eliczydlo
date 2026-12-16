-- Migracja 0129: wpłaty PPK w pozycji listy płac.
--
-- `ppk_pracodawcy` to wpłata podstawowa finansowana przez podmiot zatrudniający (1,5 % podstawy
-- wymiaru E/R, art. 26 ust. 1 ustawy o PPK). Jest przychodem pracownika (art. 12 ust. 1 ustawy
-- o PIT: świadczenia pieniężne ponoszone za pracownika), więc wchodzi do podstawy zaliczki.
-- `ppk_uczestnika` to wpłata podstawowa uczestnika (2 %, art. 27 ust. 1), potrącana z wynagrodzenia
-- po opodatkowaniu (art. 27 ust. 9), więc nie zmienia podstawy zaliczki.
-- Stare wiersze dostają zero: sprzed tej migracji program nie liczył wpłat PPK.

BEGIN;

ALTER TABLE pozycja_listy_plac ADD COLUMN ppk_pracodawcy TEXT NOT NULL DEFAULT '0'
    CHECK (ppk_pracodawcy GLOB '[0-9]*');

ALTER TABLE pozycja_listy_plac ADD COLUMN ppk_uczestnika TEXT NOT NULL DEFAULT '0'
    CHECK (ppk_uczestnika GLOB '[0-9]*');

COMMIT;

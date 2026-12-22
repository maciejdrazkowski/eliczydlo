-- Stan zatwierdzonych list osoby, na którym policzono pozycję listy płac: id pozycji zatwierdzonych
-- list tej osoby z wypłatą albo należnością w latach listy, po przecinku, w chwili dodania pozycji.
-- Zatwierdzenie porównuje go z obecnym stanem i odmawia, gdy od tej chwili zatwierdzono inną listę tej
-- osoby, bo pozycja liczyła narastanie bez niej.
--
-- NULL to pozycja sprzed tej migracji: nie wiadomo, na jakim stanie ją liczono, więc takiej pozycji
-- zatwierdzenie nie przepuszcza. Pusty tekst znaczy, że osoba nie miała wtedy zatwierdzonych pozycji.

ALTER TABLE pozycja_listy_plac ADD COLUMN stan_zatwierdzonych TEXT;

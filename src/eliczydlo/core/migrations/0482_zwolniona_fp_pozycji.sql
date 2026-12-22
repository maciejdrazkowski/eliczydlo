-- Migracja 0482: znacznik zwolnienia z FP i FGŚP przy pozycji listy płac.
--
-- Składka FP osoby w miesiącu liczy się od sumy podstaw miesiąca, z której wyjęto podstawy pozycji zwolnionych z FP.
-- Bez tego znacznika podstawa zwolniona (np. za powrót z urlopu) podnosiła składkę następnej, niezwolnionej pozycji
-- tej osoby, więc wynik zależał od kolejności dodania pozycji. Znacznik zapisuje, czy zwolnienie (wiekowe albo czasowe)
-- działało przy liczeniu pozycji, a zatwierdzenie porównuje go z kartoteką przed zatwierdzeniem listy.
-- NULL to pozycja sprzed tej kolumny: jej podstawy nie wyjmuje się z sumy, a zatwierdzenie jej nie porównuje.

BEGIN;

ALTER TABLE pozycja_listy_plac ADD COLUMN zwolniona_fp INTEGER
    CHECK (zwolniona_fp IS NULL OR zwolniona_fp IN (0, 1));

COMMIT;

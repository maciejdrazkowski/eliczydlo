-- Migracja 0092: zasiłek wypłacony przez płatnika na pozycji listy płac (przychód z innych źródeł,
-- art. 20 ust. 2 i art. 32 ust. 1 ustawy o PIT, Dz.U. 2026 poz. 592, s. 32). Zasiłek wchodzi do
-- przychodu i zaliczki PIT, nie do podstawy składek społecznych (art. 18 ust. 2 u.s.u.s.) ani
-- zdrowotnej. Kolumna jest 0 dla pozycji sprzed migracji, bo tamte listy nie niosły zasiłku.
-- Kwota to tekst z liczbą dziesiętną, jak w całym programie.

BEGIN;

ALTER TABLE pozycja_listy_plac ADD COLUMN zasilek_platnika TEXT NOT NULL DEFAULT '0'
    CHECK (zasilek_platnika GLOB '[0-9]*');

COMMIT;

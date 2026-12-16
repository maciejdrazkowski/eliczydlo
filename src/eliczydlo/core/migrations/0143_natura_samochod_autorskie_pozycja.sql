-- Migracja 0143: świadczenie w naturze i KUP twórcy w pozycji listy płac.
--
-- POWÓD:
-- - natura (art. 12 ust. 1 ustawy o PIT, także samochód służbowy do celów prywatnych z art. 12
--   ust. 2a–2c) jest przychodem ze stosunku pracy: wchodzi do składek i zaliczki, a nie wychodzi
--   z kasy płatnika. Kwota trafia do pozycji, a netto wypłacane w gotówce jej nie obejmuje;
-- - `kup_autorski` to KUP 50% z części wynagrodzenia z praw autorskich (art. 22 ust. 9 pkt 3),
--   trzymany osobno, bo roczny limit z art. 22 ust. 9a liczy się z zatwierdzonych list.
-- Stare pozycje nie miały natury ani KUP twórcy, więc dostają zero. Kwoty są TEKSTEM z liczbą
-- dziesiętną, jak w całym programie.

BEGIN;

ALTER TABLE pozycja_listy_plac ADD COLUMN natura TEXT NOT NULL DEFAULT '0'
    CHECK (natura GLOB '[0-9]*');

ALTER TABLE pozycja_listy_plac ADD COLUMN kup_autorski TEXT NOT NULL DEFAULT '0'
    CHECK (kup_autorski GLOB '[0-9]*');

COMMIT;

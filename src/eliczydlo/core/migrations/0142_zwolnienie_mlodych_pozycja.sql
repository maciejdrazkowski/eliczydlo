-- Migracja 0142: przychód zwolniony z art. 21 ust. 1 pkt 148 w pozycji listy płac.
--
-- POWÓD: zwolnienie dla młodych (do ukończenia 26. roku życia) liczy się do
-- rocznego limitu 85 528 zł (art. 21 ust. 44). Żeby limit narastał z zatwierdzonych
-- list, każda pozycja musi trzymać kwotę, która została zwolniona. Stare pozycje
-- nie miały zwolnienia, więc dostają zero.

BEGIN;

ALTER TABLE pozycja_listy_plac ADD COLUMN zwolniony_art21 TEXT NOT NULL DEFAULT '0'
    CHECK (zwolniony_art21 GLOB '[0-9]*');

COMMIT;

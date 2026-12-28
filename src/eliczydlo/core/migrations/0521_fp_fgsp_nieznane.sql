-- Migracja 0521: pozycja listy płac liczona bez stawki FP, FS i FGŚP z ustawy budżetowej.
--
-- Brak stawki na rok nie zatrzymuje już liczenia pozycji. FP, FS i FGŚP zapisują się jako zero, a pozycja dostaje
-- znacznik `skladki_fp_fgsp_nieznane = 1`. Znacznik znika po `place lista przelicz-fp-fgsp`, które dopisuje składki
-- po ustanowieniu stawek. Pozycje sprzed tej migracji mają 0: ich składki liczono z ustawionymi stawkami.

BEGIN;

ALTER TABLE pozycja_listy_plac ADD COLUMN skladki_fp_fgsp_nieznane INTEGER NOT NULL DEFAULT 0
    CHECK (skladki_fp_fgsp_nieznane IN (0, 1));

COMMIT;

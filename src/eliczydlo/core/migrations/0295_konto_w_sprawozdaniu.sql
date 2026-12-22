-- Migracja 0295: pozycja sprawozdania dla konta dodanego przez jednostkę.
--
-- Mapowanie kont na pozycje bilansu i RZiS leży w pliku programu i obejmuje tylko konta z planu wzorcowego.
-- Konto założone przez jednostkę nie miało pozycji, więc sprawozdanie odmawiało, a jedyną radą była zmiana
-- pliku programu. `sprawozdanie_jak` to numer konta syntetycznego z planu wzorcowego, z którym to konto idzie
-- do tych samych pozycji. NULL znaczy, że jednostka jeszcze tego nie wskazała.

BEGIN;

ALTER TABLE konto ADD COLUMN sprawozdanie_jak TEXT
    CHECK (sprawozdanie_jak IS NULL OR (sprawozdanie_jak <> '' AND sprawozdanie_jak <> numer
                                        AND INSTR(numer, '.') = 0 AND INSTR(sprawozdanie_jak, '.') = 0));

COMMIT;

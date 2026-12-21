-- Migracja 0281: okres obowiązywania znacznika FEP i udziału wspólnika spółki cywilnej.
-- FEP: obowiązek składki powstaje z dniem rozpoczęcia pracy w szczególnych warunkach, a ustaje z dniem jej
-- zaprzestania (art. 35 ust. 2 ustawy o emeryturach pomostowych). Znacznik bez daty końca liczył składkę bezterminowo.
-- Udział wspólnika ma ważność w czasie (art. 8 ust. 1 ustawy o PIT): bez okresu nie da się go poprawić ani zakończyć.
-- Stare wiersze mają NULL, czyli nieznany okres. Program nie zgaduje go: odmawia liczenia zaliczek, dopóki okres
-- nie zostanie wpisany. Daty zapisane tekstem RRRR-MM-DD, zgodnie z resztą kartoteki.
-- Zgodność końca z początkiem (koniec nie wcześniej niż początek) sprawdza usługa przed zapisem.

BEGIN;

ALTER TABLE ubezpieczony_fep ADD COLUMN do_dnia TEXT
    CHECK (do_dnia IS NULL OR do_dnia GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]');

ALTER TABLE wspolnik_spolki ADD COLUMN obowiazuje_od TEXT
    CHECK (obowiazuje_od IS NULL OR obowiazuje_od GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]');

ALTER TABLE wspolnik_spolki ADD COLUMN obowiazuje_do TEXT
    CHECK (obowiazuje_do IS NULL OR obowiazuje_do GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]');

COMMIT;

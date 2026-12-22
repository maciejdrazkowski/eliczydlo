-- Migracja 0426: odpowiedzi na znaczniki JST i GV w szablonie faktury cyklicznej.
--
-- POWÓD. Szablon zakładany z odpowiedzią „tak” na JST albo GV niesie Podmiot3 (NIP i nazwę), bo plan
-- z szablonu ma wystawić fakturę z tym samym nabywcą, co formularz. Te kolumny nie mogły wejść do 0326:
-- ta migracja jest już zastosowana w bazach, więc zmiana w niej nie dotarłaby do nich.
-- Stare szablony dostają NULL, czyli brak odpowiedzi. Program nie zgaduje: wystawienie z takiego
-- szablonu odmawia do uzupełnienia.

BEGIN;

ALTER TABLE szablon_cykliczny ADD COLUMN jst INTEGER NULL CHECK (jst IN (0, 1));
ALTER TABLE szablon_cykliczny ADD COLUMN jst_nip TEXT NULL
    CHECK (jst_nip IS NULL OR (length(jst_nip) = 10 AND jst_nip NOT GLOB '*[^0-9]*'));
ALTER TABLE szablon_cykliczny ADD COLUMN jst_nazwa TEXT NULL
    CHECK (jst_nazwa IS NULL OR length(jst_nazwa) BETWEEN 1 AND 512);
ALTER TABLE szablon_cykliczny ADD COLUMN gv INTEGER NULL CHECK (gv IN (0, 1));
ALTER TABLE szablon_cykliczny ADD COLUMN gv_nip TEXT NULL
    CHECK (gv_nip IS NULL OR (length(gv_nip) = 10 AND gv_nip NOT GLOB '*[^0-9]*'));
ALTER TABLE szablon_cykliczny ADD COLUMN gv_nazwa TEXT NULL
    CHECK (gv_nazwa IS NULL OR length(gv_nazwa) BETWEEN 1 AND 512);

COMMIT;

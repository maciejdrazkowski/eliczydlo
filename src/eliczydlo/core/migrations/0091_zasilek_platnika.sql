-- Migracja 0091: zasiłek chorobowy wypłacany przez płatnika (płatnik ponad 20 ubezpieczonych
-- do chorobowego, art. 61 ust. 1 pkt 1 ustawy zasiłkowej). Płatnik wypłaca zasiłek, więc
-- ZUSRSA niesie dni (III.B p5) i kwotę (III.B p6), a DRA rozlicza kwotę ze składek
-- (art. 46 ust. 2 u.s.u.s.). Kolumny są puste dla zasiłku wypłacanego przez ZUS (migracja 0090).
--
-- Obie kolumny wypełnia się razem albo wcale: to pilnuje usługa `uslugi.place`, bo SQLite
-- nie pozwala na CHECK między kolumnami dodanymi przez ALTER TABLE.
-- Kwota to tekst z liczbą dziesiętną, jak w całym programie.

BEGIN;

ALTER TABLE nieobecnosc_zus_rsa ADD COLUMN liczba_dni INTEGER
    CHECK (liczba_dni IS NULL OR liczba_dni BETWEEN 1 AND 30);

ALTER TABLE nieobecnosc_zus_rsa ADD COLUMN kwota TEXT
    CHECK (kwota IS NULL OR kwota GLOB '[0-9]*');

COMMIT;

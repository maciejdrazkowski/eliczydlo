-- Znaczniki usług dla obowiązku VAT i przychodu PIT (C075#3, C075#4).
--
-- `usluga_art19a_5pkt4`: usługa z art. 19a ust. 5 pkt 4 (najem, dzierżawa, leasing, stała
-- obsługa prawna i biurowa, telekomunikacja, ochrona, dystrybucja). Obowiązek VAT powstaje
-- z wystawieniem faktury, a przy spóźnieniu z upływem terminu płatności (ust. 7).
-- `usluga_okresowa`: usługa rozliczana w okresach rozliczeniowych (art. 14 ust. 1e PIT);
-- dniem przychodu jest koniec okresu, czyli data sprzedaży na fakturze.

ALTER TABLE faktura_sprzedazy
    ADD COLUMN usluga_art19a_5pkt4 INTEGER NOT NULL DEFAULT 0
    CHECK (usluga_art19a_5pkt4 IN (0, 1));

ALTER TABLE faktura_sprzedazy
    ADD COLUMN usluga_okresowa INTEGER NOT NULL DEFAULT 0
    CHECK (usluga_okresowa IN (0, 1));

-- Szablon cykliczny niesie te same znaczniki, żeby plan (i faktura z planu) nie traciły ich po drodze.
ALTER TABLE szablon_cykliczny
    ADD COLUMN usluga_art19a_5pkt4 INTEGER NOT NULL DEFAULT 0
    CHECK (usluga_art19a_5pkt4 IN (0, 1));

ALTER TABLE szablon_cykliczny
    ADD COLUMN usluga_okresowa INTEGER NOT NULL DEFAULT 0
    CHECK (usluga_okresowa IN (0, 1));

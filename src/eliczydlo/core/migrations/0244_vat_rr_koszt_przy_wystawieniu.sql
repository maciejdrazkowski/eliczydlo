-- Migracja 0244: faktura VAT RR wchodzi do KPiR w dniu wystawienia (art. 22 ust. 6b ustawy o PIT).
--
-- Koszt netto idzie do KPiR przy wystawieniu, zanim wiadomo, czy zwrot zwiększy podatek naliczony,
-- więc wiersz `faktura_zakupu` powstaje wtedy, a nie przy zapłacie. Tabela `faktura_rr` z migracji
-- 0238 ma CHECK, który wiąże `faktura_zakupu_id` z datą zapłaty, więc ten wiersz trzyma osobna
-- kolumna. Przy zapłacie `faktura_zakupu_id` dostaje ten sam numer, jak dotąd.

ALTER TABLE faktura_rr ADD COLUMN faktura_zakupu_wystawienia_id INTEGER REFERENCES faktura_zakupu (id);

CREATE UNIQUE INDEX IF NOT EXISTS ux_faktura_rr_zakup_wystawienia
    ON faktura_rr (faktura_zakupu_wystawienia_id)
    WHERE faktura_zakupu_wystawienia_id IS NOT NULL;

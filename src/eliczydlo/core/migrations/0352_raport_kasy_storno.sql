-- Migracja 0352: storno raportu kasy (RO) z zamkniętego miesiąca.
--
-- Raport z zamkniętego miesiąca nie da się usunąć (jego rejestr VAT wszedł do rozliczenia), więc
-- błąd naprawia się storno: nowym wierszem z kwotami ze znakiem minus w otwartym miesiącu.
-- `koryguje_dowod` wskazuje raport, który storno równoważy; wiersz zwykłego raportu ma NULL.
-- Indeks unikalny pilnuje, że jeden raport ma co najwyżej jedno storno.

BEGIN;

ALTER TABLE rejestr_vat_raport_kasy ADD COLUMN koryguje_dowod TEXT
    CHECK (koryguje_dowod IS NULL OR length(trim(koryguje_dowod)) > 0);

CREATE UNIQUE INDEX idx_rejestr_vat_raport_kasy_storno
    ON rejestr_vat_raport_kasy (koryguje_dowod)
    WHERE koryguje_dowod IS NOT NULL;

COMMIT;

-- Migracja 0352: storno raportu kasy (RO) z zamkniętego miesiąca oraz udział pojazdu przy wierszu zakupu i nabycia.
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

-- Udział pojazdu przy wierszu zakupu i nabycia (art. 86a ust. 1 ustawy o VAT). Wybór „pojazd-50” liczy odliczenie
-- jako udział razy proporcja art. 90, a korekta roczna (art. 91 ust. 1) musi odjąć to samo, więc wiersz niesie
-- swój udział. NULL to udział 100 % (zwykły zakup, także z proporcją). Wiersz sprzed tej migracji z częściowym
-- prawem z importu usług, art. 17, WNT albo importu towarów nie ma zapisanego udziału. Nie da się go odtworzyć:
-- proporcja 0,5 może być udziałem pojazdu, a może zwykłą proporcją. Dostaje więc 'nieznany'; korekta roczna go
-- nie liczy i wskazuje przy korekcie. Ponowny wybór prawa zapisuje udział.
ALTER TABLE rejestr_vat_zakup ADD COLUMN udzial_pojazdu TEXT
    CHECK (udzial_pojazdu IS NULL OR udzial_pojazdu = 'nieznany'
           OR (CAST(udzial_pojazdu AS REAL) > 0 AND CAST(udzial_pojazdu AS REAL) <= 1));

ALTER TABLE rejestr_vat_nabycie_towarow ADD COLUMN udzial_pojazdu TEXT
    CHECK (udzial_pojazdu IS NULL OR udzial_pojazdu = 'nieznany'
           OR (CAST(udzial_pojazdu AS REAL) > 0 AND CAST(udzial_pojazdu AS REAL) <= 1));

UPDATE rejestr_vat_zakup SET udzial_pojazdu = 'nieznany'
 WHERE prawo_do_odliczenia = 'czesciowe'
   AND (faktura_zakupu_id IN (SELECT faktura_zakupu_id FROM rejestr_vat_import_uslug)
        OR faktura_zakupu_id IN (SELECT faktura_zakupu_id FROM rejestr_vat_dostawa_art17));

UPDATE rejestr_vat_nabycie_towarow SET udzial_pojazdu = 'nieznany'
 WHERE prawo_do_odliczenia = 'czesciowe';

COMMIT;

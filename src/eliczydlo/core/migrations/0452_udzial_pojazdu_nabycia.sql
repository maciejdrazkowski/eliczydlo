-- Migracja 0452: udział pojazdu przy nabyciu towarów (WNT, import towarów), tak jak przy zakupie w 0352.
--
-- Kolumna powstaje dopiero tutaj, bo 0356 przebudowuje `rejestr_vat_nabycie_towarow` ze stałą listą kolumn:
-- dodana wcześniej zginęłaby razem ze starą tabelą. NULL to udział 100 %. Wiersz z częściowym prawem sprzed tej
-- migracji nie ma zapisanego udziału (proporcja 0,5 może być udziałem pojazdu albo zwykłą proporcją), więc dostaje
-- 'nieznany': korekta roczna (art. 91 ust. 1 ustawy o VAT) go nie liczy, tylko wskazuje przy korekcie.

ALTER TABLE rejestr_vat_nabycie_towarow ADD COLUMN udzial_pojazdu TEXT
    CHECK (udzial_pojazdu IS NULL OR udzial_pojazdu = 'nieznany'
           OR (CAST(udzial_pojazdu AS REAL) > 0 AND CAST(udzial_pojazdu AS REAL) <= 1));

UPDATE rejestr_vat_nabycie_towarow SET udzial_pojazdu = 'nieznany'
 WHERE prawo_do_odliczenia = 'czesciowe';

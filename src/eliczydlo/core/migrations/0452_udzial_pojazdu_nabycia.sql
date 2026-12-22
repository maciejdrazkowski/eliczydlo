-- Migracja 0452: udział pojazdu przy wierszu zakupu i przy nabyciu towarów (WNT, import towarów), art. 86a ust. 1
-- ustawy o VAT.
--
-- Wybór „pojazd-50” liczy odliczenie jako udział razy proporcja art. 90, a korekta roczna (art. 91 ust. 1) musi
-- odjąć to samo, więc wiersz niesie swój udział. NULL to udział 100 % (zwykły zakup, także z proporcją). Nabycia
-- dostają kolumnę dopiero tutaj, bo 0356 przebudowuje `rejestr_vat_nabycie_towarow` ze stałą listą kolumn:
-- dodana wcześniej zginęłaby razem ze starą tabelą.
--
-- Wiersz z częściowym prawem sprzed tej migracji (nabycie, import usług, dostawa z art. 17) nie ma zapisanego
-- udziału (proporcja 0,5 może być udziałem pojazdu albo zwykłą proporcją), więc dostaje 'nieznany': korekta roczna
-- go nie liczy, tylko wskazuje przy korekcie. Ponowny wybór prawa zapisuje udział.

ALTER TABLE rejestr_vat_zakup ADD COLUMN udzial_pojazdu TEXT
    CHECK (udzial_pojazdu IS NULL OR udzial_pojazdu = 'nieznany'
           OR (CAST(udzial_pojazdu AS REAL) > 0 AND CAST(udzial_pojazdu AS REAL) <= 1));

UPDATE rejestr_vat_zakup SET udzial_pojazdu = 'nieznany'
 WHERE prawo_do_odliczenia = 'czesciowe'
   AND (faktura_zakupu_id IN (SELECT faktura_zakupu_id FROM rejestr_vat_import_uslug)
        OR faktura_zakupu_id IN (SELECT faktura_zakupu_id FROM rejestr_vat_dostawa_art17));

ALTER TABLE rejestr_vat_nabycie_towarow ADD COLUMN udzial_pojazdu TEXT
    CHECK (udzial_pojazdu IS NULL OR udzial_pojazdu = 'nieznany'
           OR (CAST(udzial_pojazdu AS REAL) > 0 AND CAST(udzial_pojazdu AS REAL) <= 1));

UPDATE rejestr_vat_nabycie_towarow SET udzial_pojazdu = 'nieznany'
 WHERE prawo_do_odliczenia = 'czesciowe';

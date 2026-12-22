-- Sumy dokumentu sprzedaży, które odtwarza się z XML, a nie liczy na nowo. Faktury wystawione przed tą migracją
-- (rozliczenie ROZ proporcją brutto zamówienia i sprzedaż OSS z P_13_8 bez podatku państwa w P_15) mają kwoty stawek
-- i P_15 zapisane w dokumencie, a bieżąca reguła dałaby dla nich inne liczby. Stąd `regula_sum = 1`: sumy idą z XML,
-- a `sprawdz_odtworzenie` takiego dokumentu nie porównuje z nową budową.
-- Nowe faktury mają 0 (sumy liczy bieżąca reguła, `sprawdz_odtworzenie` pilnuje bajtów). Zapis wiersza w
-- `numeracja.py` nie podaje tej kolumny, więc dostaje wartość domyślną.
ALTER TABLE faktura_sprzedazy ADD COLUMN regula_sum INTEGER NOT NULL DEFAULT 0 CHECK (regula_sum IN (0, 1));
UPDATE faktura_sprzedazy SET regula_sum = 1 WHERE sciezka_xml IS NOT NULL;

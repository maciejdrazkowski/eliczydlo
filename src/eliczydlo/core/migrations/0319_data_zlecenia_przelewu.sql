-- Data zlecenia przelewu za fakturę zakupu (art. 22p ust. 1 pkt 2 i ust. 4 pkt 1 ustawy o PIT, art. 117ba § 3 pkt 2 OP).
-- Rachunek w wykazie i status VAT dostawcy ocenia się na dzień zlecenia przelewu, a nie na dzień waluty.
-- Wyciąg MT940 tej daty nie niesie, więc wartość podaje człowiek przy zatwierdzeniu dopasowania albo
-- poleceniem `bank zlecenie` przy zapłacie już dopasowanej.
-- NULL znaczy „nie ustalono”: program nie zgaduje daty z daty waluty.
ALTER TABLE wyciag_pozycja ADD COLUMN data_zlecenia TEXT CHECK (data_zlecenia IS NULL OR date(data_zlecenia) = data_zlecenia);

-- Plik wysłany na bramkę w wierszu próby: ścieżka pliku i P_51 zapisane przy INSERT, zanim cokolwiek wyjdzie.
-- Ścieżka mówi, który plik poszedł do bramki. Nazwę UPO i kwotę dopytanie czyta z `sufiks_korekty` i
-- `p_51_do_zaplaty` (migracja 0331), wypełnianych w tym samym INSERT z tego samego pliku. Wiersze sprzed
-- migracji mają NULL.
ALTER TABLE proba_wysylki_jpk ADD COLUMN sciezka_xml_wysylki TEXT;
ALTER TABLE proba_wysylki_jpk ADD COLUMN p51_wysylki TEXT;
ALTER TABLE proba_wysylki_jpk_v7k ADD COLUMN sciezka_xml_wysylki TEXT;
ALTER TABLE proba_wysylki_jpk_v7k ADD COLUMN p51_wysylki TEXT;

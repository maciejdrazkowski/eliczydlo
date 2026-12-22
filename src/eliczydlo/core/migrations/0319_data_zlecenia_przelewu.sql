-- Data zlecenia przelewu za fakturę zakupu (art. 22p ust. 1 pkt 2 i ust. 4 pkt 1 ustawy o PIT, art. 117ba § 3 pkt 2 OP).
-- Rachunek w wykazie i status VAT dostawcy ocenia się na dzień zlecenia przelewu, a nie na dzień waluty.
-- Wyciąg MT940 tej daty nie niesie, więc wartość podaje człowiek przy zatwierdzeniu dopasowania albo
-- poleceniem `bank zlecenie` przy zapłacie już dopasowanej.
-- NULL znaczy „nie ustalono”: program nie zgaduje daty z daty waluty.
ALTER TABLE wyciag_pozycja ADD COLUMN data_zlecenia TEXT CHECK (data_zlecenia IS NULL OR date(data_zlecenia) = data_zlecenia);

-- Plik wysłany na bramkę w wierszu próby (uwaga 2.3 z recenzji W19): ścieżka pliku i P_51 zapisane przy INSERT,
-- zanim cokolwiek wyjdzie. Dopytanie o status czyta je stąd, a nie z bieżącej deklaracji, która mogła zostać
-- wygenerowana ponownie (np. korekta 2 po niewysłanej korekcie 1). Wiersze sprzed migracji mają NULL: dopytanie
-- zachowuje się wtedy jak dotąd. Skrót pliku w tej migracji nie jest zapisywany: liczy go dopytanie jak dotąd.
ALTER TABLE proba_wysylki_jpk ADD COLUMN sciezka_xml_wysylki TEXT;
ALTER TABLE proba_wysylki_jpk ADD COLUMN p51_wysylki TEXT;
ALTER TABLE proba_wysylki_jpk_v7k ADD COLUMN sciezka_xml_wysylki TEXT;
ALTER TABLE proba_wysylki_jpk_v7k ADD COLUMN p51_wysylki TEXT;

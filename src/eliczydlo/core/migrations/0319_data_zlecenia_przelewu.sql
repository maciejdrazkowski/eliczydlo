-- Data zlecenia przelewu za fakturę zakupu (art. 22p ust. 1 pkt 2 i ust. 4 pkt 1 ustawy o PIT, art. 117ba § 3 pkt 2 OP).
-- Rachunek w wykazie i status VAT dostawcy ocenia się na dzień zlecenia przelewu, a nie na dzień waluty.
-- Wyciąg MT940 tej daty nie niesie, więc wartość podaje człowiek przy zatwierdzeniu dopasowania albo
-- poleceniem `bank zlecenie` przy zapłacie już dopasowanej.
-- NULL znaczy „nie ustalono”: program nie zgaduje daty z daty waluty.
ALTER TABLE wyciag_pozycja ADD COLUMN data_zlecenia TEXT CHECK (data_zlecenia IS NULL OR date(data_zlecenia) = data_zlecenia);

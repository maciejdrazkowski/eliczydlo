-- Dzień zlecenia przelewu zapłaty za fakturę zakupu (art. 22p ust. 1 pkt 2, ust. 2 i ust. 4 pkt 1 ustawy o PIT).
-- Wykaz podatników (rachunek na dzień zlecenia), miesiąc korekty kosztów i termin ZAW-NR liczą się od dnia
-- zlecenia przelewu, a nie od daty waluty z wyciągu. Wyciąg tego dnia nie zawiera, więc kolumna jest podawana
-- przez człowieka. NULL znaczy „nieznany”: program nie wstawia dnia z daty waluty i nie orzeka o wyłączeniu.
ALTER TABLE wyciag_pozycja ADD COLUMN data_zlecenia TEXT;

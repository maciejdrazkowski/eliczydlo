-- Umorzenie składnika sprzed wejścia do ksiąg.
--
-- Składnik przyjęty przed pierwszym okresem obrotowym miał już odpisy, których księgi nie widzą. Plan bilansowy
-- odejmował tylko odpisy zaksięgowane w programie, więc zamortyzował się drugi raz ponad swoją wartość. Kolumna
-- niesie kwotę umorzenia na dzień przejęcia do ksiąg; NULL znaczy „nie wpisano”, a 0 to wpis użytkownika.
-- Program nie podstawia tu zera: brak wpisu przy składniku z takiej przeszłości to odmowa, nie wartość domyślna.
ALTER TABLE srodek_trwaly ADD COLUMN umorzenie_bilansowe_poczatkowe TEXT;

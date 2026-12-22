-- Dane pliku zapisane przy próbie wysyłki (C205#9, C205#2, C205#11). Po nich program rozpoznaje
-- ponowne wysłanie tego samego pliku na bramkę produkcyjną, zanim powstanie druga próba, a dopytanie
-- i zamknięcie czytają kwotę i nazwę UPO z wysłanego pliku, nie z bieżącej deklaracji.
--
-- `sha256_pliku`: skrót pliku tak, jak poszedł do bramki.
-- `p_51_do_zaplaty`: P_51 tego pliku (kwota, od której liczy się nadpłata korekty).
-- `sufiks_korekty`: `_korekta`, `_korekta2`, ... albo pusty napis dla złożenia pierwotnego; z niego
-- powstaje nazwa UPO wysyłki.
-- Próby sprzed tej migracji mają NULL we wszystkich trzech kolumnach. Nie zgaduje się ich wartości:
-- kwota korekty z takiej próby jest nieznana, a dopytanie o nią odmawia.

ALTER TABLE proba_wysylki_jpk ADD COLUMN sha256_pliku TEXT;
ALTER TABLE proba_wysylki_jpk ADD COLUMN p_51_do_zaplaty TEXT;
ALTER TABLE proba_wysylki_jpk ADD COLUMN sufiks_korekty TEXT;
ALTER TABLE proba_wysylki_jpk_v7k ADD COLUMN sha256_pliku TEXT;
ALTER TABLE proba_wysylki_jpk_v7k ADD COLUMN p_51_do_zaplaty TEXT;
ALTER TABLE proba_wysylki_jpk_v7k ADD COLUMN sufiks_korekty TEXT;

-- Początek liczenia składek preferencyjnych, gdy działalność zaczęła się przed składkami (art. 18a ust. 1 u.s.u.s.).
--
-- Okres 05 10 przed składkami preferencyjnymi tej samej działalności nie jest „poprzednią” działalnością, więc
-- 24 miesiące liczą się od rozpoczęcia działalności z config.toml [dzialalnosc] data_rozpoczecia, a nie od pierwszego
-- dnia okresu 05 70. Zapis ulgi zapisuje ten początek w `liczona_od`, więc późniejsza zmiana configu nie przestawia
-- historii. NULL znaczy: od `obowiazuje_od`. Tak jest przy ulgach zapisanych przed tą migracją i przy ulgach, które
-- nie mają wcześniejszego początku działalności (ulga na start liczy od swojego `obowiazuje_od` zawsze).
ALTER TABLE ulga_skladkowa ADD COLUMN liczona_od TEXT
    CHECK (liczona_od IS NULL OR (
        liczona_od GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]' AND liczona_od <= obowiazuje_od
    ));

-- Należność od uczestnika PPK po ustaniu umowy: zaliczkę od przychodu PPK z przekazania, którą płatnik wpłacił
-- z własnych środków (art. 32 ust. 1 i art. 38 ust. 1 ustawy o PIT). Pozycja z taką należnością ma netto 0
-- (nic nie idzie do wypłaty), a kwota należności stoi tu. Kolumna `netto` nie przyjmuje znaku minus (CHECK z 0074).
-- Zero: pozycja bez należności, czyli wszystkie sprzed tej migracji.
-- Osobny plik, bo 0339 jest już zastosowana w bazach bez tej kolumny i zmiana tamtej migracji do nich nie dotrze.
ALTER TABLE pozycja_listy_plac ADD COLUMN naleznosc_od_uczestnika TEXT NOT NULL DEFAULT '0'
    CHECK (naleznosc_od_uczestnika <> '' AND naleznosc_od_uczestnika NOT GLOB '*[^0-9.]*');

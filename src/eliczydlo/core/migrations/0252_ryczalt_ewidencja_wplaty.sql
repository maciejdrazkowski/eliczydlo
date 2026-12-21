-- Migracja 0252: ewidencja ryczałtu i rodzaj wpłaty ryczałtu.
--
-- Cecha najmu prywatnego (art. 6 ust. 1a ustawy o zryczałtowanym podatku
-- dochodowym). Punkt 4 art. 12 ust. 1 obejmuje zarówno najem prywatny, jak
-- i działalność (lit. b-g), a od tego zależą odliczenie składki zdrowotnej
-- (art. 11 ust. 1a), próg składki zdrowotnej (art. 81 ust. 2e i 2f ustawy o
-- świadczeniach) i odmowa PIT-28. Numer punktu tego nie rozstrzyga, więc
-- cecha jest osobną kolumną.
--
-- NULL znaczy „nieustalone” tylko dla wpisów punktu 4 sprzed tej migracji.
-- Migracja nie zgaduje ich cechy: program odmawia liczenia, dopóki
-- właściciel jej nie ustali (`ryczalt przychod najem-ustaw`). Dla pozostałych punktów
-- NULL znaczy „nie dotyczy”.
ALTER TABLE ryczalt_przychod ADD COLUMN najem_prywatny INTEGER
    CHECK (najem_prywatny IN (0, 1));

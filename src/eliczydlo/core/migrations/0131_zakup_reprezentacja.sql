-- Migracja 0131: zakup oznaczony jako reprezentacja (art. 23 ust. 1 pkt 23
-- ustawy o PIT).
--
-- POWÓD. Wydatki na reprezentację (gastronomia, żywność, napoje) nie są kosztem
-- uzyskania przychodów. Program musi to wiedzieć przed zaksięgowaniem zakupu,
-- bo po zaksięgowaniu wpis KPiR nie ma przeksięgowania.
--
-- ZMIANA. Jedna kolumna na `faktura_zakupu`, domyślnie 0. Istniejące faktury
-- zachowują dotychczasowe zachowanie; oznaczenie ustawia człowiek przez usługę
-- `uslugi.kpir.oznacz_zakup_jako_reprezentacje`, a księgowanie czyta flagę.

ALTER TABLE faktura_zakupu ADD COLUMN reprezentacja INTEGER NOT NULL DEFAULT 0
    CHECK (reprezentacja IN (0, 1));

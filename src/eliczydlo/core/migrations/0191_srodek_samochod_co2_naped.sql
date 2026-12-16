-- Migracja 0191: emisja CO2 i rodzaj napędu samochodu osobowego w ewidencji środków trwałych.
--
-- POWÓD. Limit odpisu z art. 16 ust. 1 pkt 4 ustawy o CIT zależy od kategorii samochodu:
-- lit. a (elektryczny albo wodorowy, 225 000 zł), lit. b (spalinowy poniżej 50 g CO2/km,
-- 150 000 zł) i lit. c (spalinowy od 50 g CO2/km, 100 000 zł). Samego rodzaju KŚT nie
-- wystarcza, a program nie zgaduje emisji ani napędu z dokumentu zakupu, więc oba
-- pola wpisuje człowiek przy składniku spółki.
--
-- Kolumny są puste dla wszystkich dotychczasowych składników (także dla samochodów,
-- które sprzed tej migracji są w ewidencji): odpis spółki od samochodu bez napędu
-- odmawia i wskazuje polecenie, którym pola się uzupełnia.

ALTER TABLE srodek_trwaly ADD COLUMN emisja_co2 INTEGER
    CHECK (emisja_co2 IS NULL OR emisja_co2 >= 0);

ALTER TABLE srodek_trwaly ADD COLUMN naped_samochodu TEXT
    CHECK (naped_samochodu IS NULL OR naped_samochodu IN ('spalinowy', 'elektryczny', 'wodorowy'));

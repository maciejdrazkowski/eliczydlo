-- Kwota odpisów sprzed prowadzenia KPiR w programie, która została zaliczona do kosztów (art. 22 ust. 1 i art. 23
-- ust. 1 pkt 4 ustawy o PIT). Dla samochodu osobowego wykaz składników (art. 24 ust. 3a) potrzebuje tej kwoty,
-- a program nie zna jej z ewidencji, bo lata przed programem nie były w KPiR. Pole ustawia się przy przyjęciu
-- i uzupełnieniu razem z `odpisy_przed_programem`; bez niego wykaz dla takiego samochodu nie powstaje.
ALTER TABLE srodek_trwaly ADD COLUMN odpisy_przed_programem_zaliczone TEXT;

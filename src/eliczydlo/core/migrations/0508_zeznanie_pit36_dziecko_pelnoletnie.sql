-- Odpowiedź człowieka, czy pełnoletnie dziecko spełnia art. 6 ust. 4c pkt 2 albo 3 ustawy o PIT (ulga z art. 27f ust. 6).
-- NULL to brak odpowiedzi (program nie zgaduje), 0 nie, 2 pkt 2, 3 pkt 3.
ALTER TABLE zeznanie_pit36_dziecko ADD COLUMN pelnoletnie_ust6 INTEGER NULL CHECK (pelnoletnie_ust6 IN (0, 2, 3));

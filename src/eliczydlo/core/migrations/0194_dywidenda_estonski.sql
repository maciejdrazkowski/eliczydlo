-- Dywidenda z zysku ryczałtowego (estoński CIT): pomniejszenie PIT o część ryczałtu od dochodów
-- spółek (PIT art. 30a ust. 19). Wiersz dywidendy wskazuje pozycję podziału zysku, z której
-- pochodzi, i udział wspólnika w zysku w punktach bazowych (10000 = 100 %). Kolumny są puste
-- albo zero dla spółek bez ryczałtu, więc zwykła dywidenda nie zmienia się.

BEGIN;

ALTER TABLE dywidenda ADD COLUMN podzial_id INTEGER REFERENCES estonski_podstawa (id);
ALTER TABLE dywidenda ADD COLUMN udzial_bps INTEGER
    CHECK (udzial_bps IS NULL OR udzial_bps BETWEEN 1 AND 10000);
ALTER TABLE dywidenda ADD COLUMN pomniejszenie_grosze INTEGER NOT NULL DEFAULT 0
    CHECK (pomniejszenie_grosze >= 0);

COMMIT;

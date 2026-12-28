-- Migracja 0509: rata decyzji zapłacona przez `decyzje_organu.zaplac` idzie od razu do rejestru wpłat. Kolumna
-- `wplata_id` wiąże ratę z tą wpłatą, żeby zaległość nie odejmowała jej drugi raz (raty ręczne zostają bez wiązania).
-- Po usunięciu wpłaty z rejestru wiązanie się zeruje, a rata zostaje w swojej tabeli.
ALTER TABLE decyzja_organu_wplata
    ADD COLUMN wplata_id INTEGER REFERENCES wplata (id) ON DELETE SET NULL;

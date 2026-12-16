-- Metoda wyceny w polityce rachunkowości (UoR art. 10 ust. 1): dokumentacja
-- przyjętych zasad ma opisywać metody wyceny aktywów i pasywów, a tabela
-- polityki tego nie niosła. Kolumna jest tekstem, bo metoda to opis jednostki
-- („cena nabycia albo koszt wytworzenia, z zasadą ostrożności” i tak dalej),
-- a nie wartość, którą program mógłby policzyć albo sprawdzić.
--
-- Kolumna zostaje NULL dla polityk sprzed tej migracji i nie jest uzupełniana:
-- program nie wie, jaką metodę przyjęła jednostka. Dokumentacja pokazuje wtedy
-- wprost, że wpisu brak, zamiast wstawić metodę domyślną.
--
-- ADD COLUMN zostawia istniejące wiersze polityki bez zmian.

BEGIN;

ALTER TABLE polityka_rachunkowosci ADD COLUMN metoda_wyceny TEXT
    CHECK (metoda_wyceny IS NULL OR TRIM(metoda_wyceny) <> '');

COMMIT;

-- Migracja 0524: flaga rachunku VAT w kartotece rachunków bankowych.
--
-- Rachunek VAT (art. 108b ustawy o VAT) program znał tylko z wniosku o przekazanie środków. Rachunku, którego
-- żaden wniosek nie wskazał, nie dało się odróżnić od bieżącego, więc jego wpłaty szły na 130. Flaga w kartotece
-- mówi wprost, który rachunek jest rachunkiem VAT, i wybiera konto środków dla ruchów z wyciągu (131 zamiast 130).
-- Domyślnie 0: istniejące rachunki zostają rachunkami bieżącymi, dopóki właściciel ich nie oznaczy.

BEGIN;

ALTER TABLE rachunek_bankowy ADD COLUMN rachunek_vat INTEGER NOT NULL DEFAULT 0 CHECK (rachunek_vat IN (0, 1));

COMMIT;
